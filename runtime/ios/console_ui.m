// "Console" button, shown in the menus only (main menu, pause), and its text
// field. The on-screen keyboard is off for the game itself (scene_ios.m), so
// the line is typed in a UIKit field above the keyboard, then sent to the
// game's own console as key events: history, completion and output stay there.
#include <TargetConditionals.h>
#if TARGET_OS_IPHONE
#import <UIKit/UIKit.h>
#include <SDL.h>
#include <SDL_syswm.h>
#include <stdio.h>
#include "console.h"
#include "console_ui.h"
#include "env_ios.h"
#include "lan_ui.h"

int rt_ios_game_ui_visible(void);    // game_state.c
int rt_ios_app_state(void);          // lifecycle_ios.m
int rt_ios_keyboard_attached(void);  // sdl_ios.m

// Read live, like the LAN switch: no relaunch needed after changing it.
static BOOL console_button_enabled(void) {
    id value = [NSUserDefaults.standardUserDefaults objectForKey:@"P2ConsoleButton"];
    return value ? [value boolValue] : rt_ios_env_flag("P2_CONSOLE_BUTTON", 0);
}

@interface P2ConsoleOverlay : UIView <UITextFieldDelegate>
@end
@implementation P2ConsoleOverlay {
    UIButton *open;
    UIView *bar;
    UITextField *field;
    NSTimer *timer;
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self = [super initWithFrame:frame])) return nil;
    self.autoresizingMask = UIViewAutoresizingFlexibleWidth | UIViewAutoresizingFlexibleHeight;

    // Same look as the LAN Co-op button, just below its place.
    UIButtonConfiguration *look = [UIButtonConfiguration plainButtonConfiguration];
    look.attributedTitle = [[NSAttributedString alloc] initWithString:@"Console" attributes:@{
        NSFontAttributeName: [UIFont systemFontOfSize:13 weight:UIFontWeightSemibold]}];
    look.baseForegroundColor = UIColor.whiteColor;
    look.contentInsets = NSDirectionalEdgeInsetsMake(6, 12, 6, 12);
    look.background.backgroundColor = [UIColor colorWithWhite:.08 alpha:.72];
    look.background.cornerRadius = 8;
    look.background.strokeColor = [UIColor colorWithWhite:1 alpha:.25];
    look.background.strokeWidth = 1;
    open = [UIButton buttonWithConfiguration:look primaryAction:nil];
    [open addTarget:self action:@selector(openConsole) forControlEvents:UIControlEventTouchUpInside];

    bar = [UIView new];
    bar.backgroundColor = [UIColor colorWithWhite:.08 alpha:.92];
    field = [UITextField new];
    field.delegate = self;
    field.textColor = UIColor.whiteColor;
    field.tintColor = UIColor.whiteColor;
    field.font = [UIFont monospacedSystemFontOfSize:15 weight:UIFontWeightRegular];
    field.keyboardAppearance = UIKeyboardAppearanceDark;
    field.keyboardType = UIKeyboardTypeASCIICapable;
    field.returnKeyType = UIReturnKeySend;
    field.autocorrectionType = UITextAutocorrectionTypeNo;
    field.autocapitalizationType = UITextAutocapitalizationTypeNone;
    field.spellCheckingType = UITextSpellCheckingTypeNo;
    field.smartQuotesType = UITextSmartQuotesTypeNo;
    field.smartDashesType = UITextSmartDashesTypeNo;
    field.accessibilityLabel = @"Console command";
    // The keyboard covers the latest output: one button hides only the keyboard,
    // the other also closes the console (the LAN Co-op button hides its own cross).
    UIButton *done = [self barButton:@"keyboard.chevron.compact.down" label:@"Hide keyboard" action:@selector(closeBar)];
    UIButton *quit = [self barButton:@"xmark" label:@"Close console" action:@selector(closeConsole)];

    for (UIView *v in @[open, bar]) { v.translatesAutoresizingMaskIntoConstraints = NO; v.hidden = YES; [self addSubview:v]; }
    for (UIView *v in @[field, done, quit]) { v.translatesAutoresizingMaskIntoConstraints = NO; [bar addSubview:v]; }
    [NSLayoutConstraint activateConstraints:@[
        [open.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-12],
        [open.topAnchor constraintEqualToAnchor:self.topAnchor constant:50],
        [open.heightAnchor constraintEqualToConstant:32],
        [bar.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
        [bar.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
        [bar.bottomAnchor constraintEqualToAnchor:self.keyboardLayoutGuide.topAnchor],
        [bar.heightAnchor constraintEqualToConstant:44],
        [field.leadingAnchor constraintEqualToAnchor:bar.safeAreaLayoutGuide.leadingAnchor constant:12],
        [field.trailingAnchor constraintEqualToAnchor:done.leadingAnchor constant:-8],
        [field.topAnchor constraintEqualToAnchor:bar.topAnchor],
        [field.bottomAnchor constraintEqualToAnchor:bar.bottomAnchor],
        [done.trailingAnchor constraintEqualToAnchor:quit.leadingAnchor],
        [quit.trailingAnchor constraintEqualToAnchor:bar.safeAreaLayoutGuide.trailingAnchor constant:-8],
        [quit.widthAnchor constraintEqualToConstant:44],
        [quit.topAnchor constraintEqualToAnchor:bar.topAnchor],
        [quit.bottomAnchor constraintEqualToAnchor:bar.bottomAnchor],
        [done.widthAnchor constraintEqualToConstant:44],
        [done.topAnchor constraintEqualToAnchor:bar.topAnchor],
        [done.bottomAnchor constraintEqualToAnchor:bar.bottomAnchor],
    ]];
    __weak P2ConsoleOverlay *weakSelf = self;
    timer = [NSTimer timerWithTimeInterval:.1 repeats:YES block:^(NSTimer *t) { (void)t; [weakSelf update]; }];
    [NSRunLoop.mainRunLoop addTimer:timer forMode:NSRunLoopCommonModes];
    return self;
}
- (UIButton *)barButton:(NSString *)symbol label:(NSString *)label action:(SEL)action {
    UIButton *b = [UIButton buttonWithType:UIButtonTypeSystem];
    [b setImage:[UIImage systemImageNamed:symbol] forState:UIControlStateNormal];
    b.tintColor = UIColor.whiteColor;
    b.accessibilityLabel = label;
    [b addTarget:self action:action forControlEvents:UIControlEventTouchUpInside];
    return b;
}
- (void)update {
    BOOL menu = console_button_enabled() && rt_ios_game_ui_visible() && !rt_ios_app_state() && !rt_ios_lan_panel_open();
    if (!menu && !bar.hidden) [self closeBar];   // back in game, or app left
    open.hidden = !menu || !bar.hidden;
}
- (void)openConsole {
    // con_enable: the engine ignores the console while it is off, its default.
    rt_console_queue_command("con_enable", "1");
    if (!rt_console_queue_command("showconsole", NULL)) return;
    if (rt_ios_keyboard_attached()) return;   // hardware keys go straight to the console
    bar.hidden = NO;
    open.hidden = YES;
    [field becomeFirstResponder];
}
- (void)closeBar {
    [field resignFirstResponder];
    field.text = @"";
    bar.hidden = YES;
}
- (void)closeConsole {
    [self closeBar];
    rt_console_queue_command("toggleconsole", NULL);
}
- (BOOL)textFieldShouldReturn:(UITextField *)textField {
    if (textField.text.length) rt_ios_type_line(textField.text.UTF8String);
    textField.text = @"";
    return NO;
}
// Everything outside the button and the bar belongs to the game.
- (UIView *)hitTest:(CGPoint)point withEvent:(UIEvent *)event {
    UIView *hit = [super hitTest:point withEvent:event];
    return hit == self ? nil : hit;
}
@end

static P2ConsoleOverlay *overlay;

void rt_ios_console_ui_bring_to_front(void) {
    if (overlay) [overlay.superview bringSubviewToFront:overlay];
}
void rt_ios_console_ui_attach(SDL_Window *window) {
    if (overlay || !window) return;
    SDL_SysWMinfo info;
    SDL_VERSION(&info.version);
    if (!SDL_GetWindowWMInfo(window, &info) || info.subsystem != SDL_SYSWM_UIKIT || !info.info.uikit.window) {
        fprintf(stderr, "[ios] console button: UIKit window unavailable (%s)\n", SDL_GetError());
        return;
    }
    UIWindow *host = info.info.uikit.window;
    overlay = [[P2ConsoleOverlay alloc] initWithFrame:host.bounds];
    [host addSubview:overlay];
}
#endif
