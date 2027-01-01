// Return to play after a menu or an inactive app (runtime/ios/lifecycle_ios.h).
#include "checks.h"
#include "../runtime/ios/lifecycle_ios.h"

// The pointer-lock message is logged on that transition. Logged on every poll
// of normal play, it flooded the game's own console (thousands of lines a minute).
RT_CHECK(ios_play_resumed_once) {
    assert(rt_ios_play_resumed(0, 0, 1, 0));    // menu closed
    assert(rt_ios_play_resumed(0, 0, 0, 1));    // app active again
    assert(rt_ios_play_resumed(0, 0, 0, 2));
    assert(!rt_ios_play_resumed(0, 0, 0, 0));   // still playing: nothing
    assert(!rt_ios_play_resumed(1, 0, 0, 0));   // menu opened
    assert(!rt_ios_play_resumed(1, 0, 1, 0));
    assert(!rt_ios_play_resumed(0, 1, 0, 0));   // app left
}
