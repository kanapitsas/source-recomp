#!/usr/bin/env python3
"""Port a game's indirect call roots (config/game-roots.json) from one release
of its Linux depot to another.

    port_roots.py OLD_DEPOT NEW_DEPOT [--game portal2] [--write]

Roots are `module:code:0xADDR` (a function address in the module's ELF
addresses) and `module:init:N` (an init_array slot). A module whose bytes did
not change keeps its roots. In a changed module each code root is looked up
by content: first the exact bytes of the function's start, then the sequence
of its first instructions with every number masked (PIC offsets, data
addresses and call targets move between releases), narrowed down by the
instructions around it when several small functions are identical; a root
is ported only when exactly one place matches. Init roots are kept when the module has the
same number of init_array slots. Whatever cannot be ported is listed, and
the file is only written with --write when everything was ported.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import games  # noqa: E402
from elfprep import Elf  # noqa: E402
import lift  # noqa: E402

BYTES = 32          # exact-byte key: the first BYTES bytes of the function
INSNS = 16          # masked key: the first INSNS instructions
NUMBER = re.compile(r'(?<![\w$])(?:0x[0-9a-f]+|\d+)\b')


def module_paths(depot, game):
    """{module name: path} of the depot's modules (the program included)."""
    paths = {p.name: p for d in game['lib_dirs'] for p in sorted((Path(depot) / d).glob('*.so'))}
    program = Path(depot) / game['program']
    if program.is_file():
        paths[program.name] = program
    return paths


def disassemble(path, objdump='objdump'):
    """[(address, bytes, masked text)] of every decoded instruction, in order."""
    out = subprocess.run([objdump, '-d', '-z', '--x86-asm-syntax=intel', '--print-imm-hex', '--no-show-raw-insn', str(path)],
                         check=True, capture_output=True, text=True).stdout
    raw = subprocess.run([objdump, '-d', '-z', '--x86-asm-syntax=intel', str(path)],
                         check=True, capture_output=True, text=True).stdout
    sizes = {}
    for line in raw.splitlines():
        m = re.match(r'^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2}\s)+)', line)
        if m:
            sizes[int(m[1], 16)] = len(m[2].split())
    result = []
    for line in out.splitlines():
        m = re.match(r'^\s*([0-9a-f]+):\s+(\S.*?)\s*$', line)
        if not m:
            continue
        text = re.sub(r'\s*<.*$', '', m[2]).split('#', 1)[0].strip()
        result.append((int(m[1], 16), sizes.get(int(m[1], 16), 0), NUMBER.sub('N', text)))
    return result


class Module:
    def __init__(self, path, objdump):
        self.path = path
        self.data = path.read_bytes()
        self.elf = Elf(path, 0, 0)
        self.insns = disassemble(path, objdump)
        self.index = {address: i for i, (address, _, _) in enumerate(self.insns)}

    @property
    def init_slots(self):
        return self.elf.dyn.get(27, 0) // 4   # DT_INIT_ARRAYSZ

    def head(self, address):
        offset = self.elf.v2o(address)
        if offset is None:
            raise ValueError(f'{address:#x} outside the loads of {self.path}')
        return self.data[offset:offset + BYTES]

    def masked(self, address):
        i = self.index.get(address)
        if i is None:
            return None
        return tuple(text for _, _, text in self.insns[i:i + INSNS])

    def window(self, address, before, after):
        """Masked instructions from `before` instructions before `address` to
        `after` after it: the neighbours tell identical small functions apart."""
        i = self.index[address]
        return tuple(text for _, _, text in self.insns[max(0, i - before):i + after])

    def masked_index(self):
        table = {}
        for i, (address, _, _) in enumerate(self.insns):
            key = tuple(text for _, _, text in self.insns[i:i + INSNS])
            table.setdefault(hash(key), []).append(address)
        return table


def same_neighbourhood(old, address, new, candidate, width):
    """Same masked instructions within `width` instructions around both. The
    window is cut only where the old code starts or ends, the same for every
    candidate: one with less context than that does not match."""
    i = old.index[address]
    before, after = min(width, i), min(width, len(old.insns) - i)
    j = new.index[candidate]
    if j < before or len(new.insns) - j < after:
        return False
    return new.window(candidate, before, after) == old.window(address, before, after)


def code_offsets(module):
    """(file offset, address, size) of the module's executable loads (p_flags PF_X)."""
    return [(load[1], load[2], load[4]) for load in module.elf.loads if load[6] & 1]


def find_bytes(module, needle):
    hits = []
    for offset, vaddr, filesz in code_offsets(module):
        segment = module.data[offset:offset + filesz]
        start = 0
        while (found := segment.find(needle, start)) >= 0:
            hits.append(vaddr + found)
            start = found + 1
            if len(hits) > 1:
                return hits
    return hits


def override_hits(depot, game, overrides=None):
    """{(module, offset): [addresses whose bytes match the native replacement]}
    for each native replacement of lift.py whose module is in `depot`."""
    paths = module_paths(depot, game)
    found = {}
    for (name, offset), (_, _, prefix) in (overrides or lift.NATIVE_OVERRIDES).items():
        if name not in paths:
            continue
        data, elf = paths[name].read_bytes(), Elf(paths[name], 0, 0)
        hits = []
        for load in elf.loads:
            if load[6] & 1:   # PF_X
                text = data[load[1]:load[1] + load[4]].hex()
                hits += [load[2] + m.start() // 2 for m in re.finditer(f'(?={prefix})', text) if m.start() % 2 == 0]
        found[(name, offset)] = hits
    return found


def native_overrides(old_depot, new_depot, game, overrides=None):
    """[(module, offset, new matches)] for each native replacement that applied
    to the old release and no longer does: lift.py applies one when its bytes
    are at its offset, wherever else they also are."""
    old, new = override_hits(old_depot, game, overrides), override_hits(new_depot, game, overrides)
    return [(name, offset, new.get((name, offset), []))
            for (name, offset), hits in old.items()
            if offset in hits and offset not in new.get((name, offset), [])]


def port(old_depot, new_depot, roots, game, objdump='objdump'):
    """(new roots, [(root, reason)] not ported, {module: (kept, moved)})."""
    old_paths, new_paths = module_paths(old_depot, game), module_paths(new_depot, game)
    cache, tables = {}, {}

    def module(paths, name):
        key = paths[name]
        if key not in cache:
            cache[key] = Module(key, objdump)
        return cache[key]

    changed = {name for name in old_paths if name in new_paths
               and hashlib.sha256(old_paths[name].read_bytes()).digest()
               != hashlib.sha256(new_paths[name].read_bytes()).digest()}
    result, failed, stats = [], [], {}
    for root in roots:
        name, kind, value = root.split(':', 2)
        if name not in old_paths or name not in new_paths:
            failed.append((root, 'module missing from a depot'))
            continue
        if name not in changed:
            result.append(root)
            continue
        old, new = module(old_paths, name), module(new_paths, name)
        if kind == 'init':
            if old.init_slots == new.init_slots:
                result.append(root)
            else:
                failed.append((root, f'init_array has {old.init_slots} slots, now {new.init_slots}'))
            continue
        address = int(value, 0)
        hits = find_bytes(new, old.head(address))
        if len(hits) != 1:
            key = old.masked(address)
            if key is None:
                failed.append((root, 'no instruction there in the old release'))
                continue
            if new.path not in tables:
                tables[new.path] = new.masked_index()
            hits = [a for a in tables[new.path].get(hash(key), []) if new.masked(a) == key]
            # Identical small functions (stubs, thunks): keep the candidates whose
            # neighbourhood, wider and wider, matches the old one.
            for width in (16, 64, 256, 1024):
                if len(hits) <= 1:
                    break
                hits = [a for a in hits if same_neighbourhood(old, address, new, a, width)]
        if len(hits) != 1:
            failed.append((root, f'{len(hits)} matches'))
            continue
        result.append(f'{name}:code:{hits[0]:#x}')
        kept, moved = stats.get(name, (0, 0))
        stats[name] = (kept + (hits[0] == address), moved + (hits[0] != address))
    return result, failed, stats, sorted(changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path)
    games.add_argument(parser)
    parser.add_argument('--roots', type=Path, help="default: the game's roots file (tools/games.py)")
    parser.add_argument('--objdump', default='objdump')
    parser.add_argument('--write', action='store_true', help='rewrite the roots file when every root was ported')
    args = parser.parse_args()
    game = games.GAMES[games.selected(args.game)]
    path = args.roots or games.ROOT / game['roots']
    roots = json.loads(path.read_text())
    result, failed, stats, changed = port(args.old, args.new, roots, game, args.objdump)
    print(f'changed modules: {", ".join(changed) or "none"}')
    for name, (kept, moved) in sorted(stats.items()):
        print(f'  {name}: {kept} roots at the same address, {moved} moved')
    for root, reason in failed:
        print(f'not ported: {root}: {reason}')
    for name, offset, hits in native_overrides(args.old, args.new, game):
        where = ', '.join(f'{hit:#x}' for hit in hits) or 'nowhere'
        print(f'native replacement ({name!r}, {offset:#x}) in tools/lift.py NATIVE_OVERRIDES: '
              f'its code is now at {where}; update it by hand')
    if failed:
        sys.exit(f'{len(failed)} of {len(roots)} roots not ported: nothing written')
    if args.write:
        path.write_text(json.dumps(result, indent=2) + '\n')
        print(f'{path}: {len(result)} roots written')


if __name__ == '__main__':
    main()
