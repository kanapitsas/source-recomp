import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import port_roots

GAME = {'lib_dirs': ['bin'], 'program': 'prog'}


def llvm_objdump():
    try:
        out = subprocess.run(['objdump', '--version'], capture_output=True, text=True).stdout
    except OSError:
        return False
    return 'LLVM' in out


def write_elf(path, code, init_slots=0):
    """Minimal i386 ET_DYN: one R+X load from offset 0 (vaddr = file offset)
    holding .text at 0x100, and the dynamic section elfprep.Elf reads."""
    text = 0x100
    dynsym = (text + len(code) + 3) & ~3
    dynstr = dynsym + 16
    dynamic = (dynstr + 1 + 3) & ~3
    dyn = struct.pack('<iIiIiI', 5, dynstr, 27, init_slots * 4, 0, 0)
    names = b'\0.text\0.dynsym\0.dynstr\0.dynamic\0.shstrtab\0'
    shstr = dynamic + len(dyn)
    shoff = (shstr + len(names) + 3) & ~3
    data = bytearray(shoff + 6 * 40)
    data[:16] = b'\x7fELF\x01\x01\x01' + bytes(9)
    struct.pack_into('<HHIIIIIHHHHHH', data, 16, 3, 3, 1, 0, 0x34, shoff, 0, 52, 32, 2, 40, 6, 5)
    struct.pack_into('<8I', data, 0x34, 1, 0, 0, 0, shoff, shoff, 5, 0x1000)
    struct.pack_into('<8I', data, 0x54, 2, dynamic, dynamic, dynamic, len(dyn), len(dyn), 6, 4)
    data[text:text + len(code)] = code
    data[dynamic:dynamic + len(dyn)] = dyn
    data[shstr:shstr + len(names)] = names
    sections = [(0,) * 10,
                (1, 1, 6, text, text, len(code), 0, 0, 16, 0),
                (7, 11, 2, dynsym, dynsym, 16, 3, 1, 4, 16),
                (15, 3, 2, dynstr, dynstr, 1, 0, 0, 1, 0),
                (23, 6, 3, dynamic, dynamic, len(dyn), 3, 0, 4, 8),
                (32, 3, 0, 0, shstr, len(names), 0, 0, 1, 0)]
    for i, section in enumerate(sections):
        struct.pack_into('<10I', data, shoff + i * 40, *section)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(data))


FILLER = bytes.fromhex('5589e55dc3')            # push ebp; mov ebp, esp; pop ebp; ret
TAIL = bytes.fromhex('90') * 30 + b'\xc3'       # the same 31 bytes after both stubs
STUB = bytes.fromhex('8b4104c3')                # mov eax, [ecx+4]; ret


def function(constant):
    # push ebp; mov ebp, esp; mov eax, constant; add eax, 5; pop ebp; ret
    return bytes.fromhex('5589e5b8') + struct.pack('<I', constant) + bytes.fromhex('83c0055dc3')


def release(shift, constant, gone=False):
    """Code of one release and {label: address} of its functions."""
    code, where = bytearray(FILLER * shift), {}
    for label, body in (('first', function(constant)),
                        ('before1', bytes.fromhex('31c0c3')), ('stub1', STUB), ('tail1', TAIL),
                        ('before2', bytes.fromhex('31dbc3')), ('stub2', STUB), ('tail2', TAIL),
                        ('doomed', bytes.fromhex('cc') * 4 if gone else bytes.fromhex('0fa2c3'))):
        where[label] = 0x100 + len(code)
        code += body
    return bytes(code), where


@unittest.skipUnless(llvm_objdump(), "needs LLVM's objdump (--x86-asm-syntax)")
class PortRootsTests(unittest.TestCase):
    def depots(self, root, gone=False):
        old_code, old = release(0, 0x1111)
        new_code, new = release(7, 0x2222, gone)
        write_elf(root / 'old/bin/a.so', old_code, init_slots=3)
        write_elf(root / 'new/bin/a.so', new_code, init_slots=3)
        for side in ('old', 'new'):
            write_elf(root / side / 'bin/same.so', FILLER * 4)
        return old, new

    def test_moved_functions_are_found_by_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = self.depots(root)
            roots = [f'a.so:code:{old[label]:#x}' for label in ('first', 'stub1', 'stub2', 'doomed')]
            roots += ['a.so:init:2', 'same.so:code:0x105']
            result, failed, stats, changed = port_roots.port(root / 'old', root / 'new', roots, GAME)
            self.assertEqual(failed, [])
            self.assertEqual(changed, ['a.so'])
            # 'first' changed a constant: only the masked instructions match;
            # the stubs are told apart by the function before each of them.
            self.assertEqual(result, [f'a.so:code:{new[label]:#x}' for label in ('first', 'stub1', 'stub2', 'doomed')]
                             + ['a.so:init:2', 'same.so:code:0x105'])
            self.assertEqual(stats, {'a.so': (0, 4)})

    def test_a_function_that_disappeared_is_not_ported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = self.depots(root, gone=True)
            roots = [f'a.so:code:{old["first"]:#x}', f'a.so:code:{old["doomed"]:#x}']
            result, failed, _, _ = port_roots.port(root / 'old', root / 'new', roots, GAME)
            self.assertEqual(result, [f'a.so:code:{new["first"]:#x}'])
            self.assertEqual(failed, [(roots[1], '0 matches')])

    def test_moved_native_replacement_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = self.depots(root)
            prefix = '5589e5b8(.{8})83c005'
            overrides = {('a.so', old['first']): ('rt_x', 'X', prefix),
                         ('same.so', 0x100): ('rt_y', 'Y', '5589e55dc3'),       # matches 4 times: never applied
                         ('a.so', 0x4000): ('rt_z', 'Z', '0fa2c3')}            # not there: never applied
            self.assertEqual(port_roots.native_overrides(root / 'old', root / 'new', GAME, overrides),
                             [('a.so', old['first'], [new['first']])])
            self.assertEqual(port_roots.native_overrides(root / 'new', root / 'new', GAME, overrides), [])


    def test_a_duplicate_without_context_is_not_taken_for_the_moved_function(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_code, old = release(0, 0x1111)
            # The new release starts with a copy of the stub and its tail, and
            # the function before the real stub changed: no candidate has the
            # old neighbourhood, so the root is reported, not guessed.
            new_code = STUB + TAIL + release(0, 0x1111)[0].replace(bytes.fromhex('31c0c3'), bytes.fromhex('31c9c3'), 1)
            write_elf(root / 'old/bin/a.so', old_code)
            write_elf(root / 'new/bin/a.so', new_code)
            root_name = f'a.so:code:{old["stub1"]:#x}'
            result, failed, _, _ = port_roots.port(root / 'old', root / 'new', [root_name], GAME)
            self.assertEqual((result, failed), ([], [(root_name, '0 matches')]))

    def test_native_replacement_follows_the_lifter_on_duplicate_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            twice = STUB + FILLER + STUB
            write_elf(root / 'old/bin/a.so', twice)
            write_elf(root / 'new/bin/a.so', FILLER + twice)
            write_elf(root / 'old/bin/b.so', twice)
            write_elf(root / 'new/bin/b.so', twice + STUB)
            overrides = {('a.so', 0x100): ('rt_x', 'X', '8b4104c3'), ('b.so', 0x100): ('rt_y', 'Y', '8b4104c3')}
            # a.so: applied at 0x100 although its bytes were also elsewhere, and
            # moved; b.so: still at 0x100 (and elsewhere too), nothing to report.
            self.assertEqual(port_roots.native_overrides(root / 'old', root / 'new', GAME, overrides),
                             [('a.so', 0x100, [0x105, 0x10e])])


if __name__ == '__main__':
    unittest.main()
