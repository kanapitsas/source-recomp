// "Console" button of the iOS menus (Settings > Console button): opens the
// game's developer console with a text field above the on-screen keyboard.
#pragma once
#include <SDL.h>

// Attach to the SDL window (sdl_ios.m, before the LAN overlay).
void rt_ios_console_ui_attach(SDL_Window *window);
// Keep it above the touch-controls view (called from its step).
void rt_ios_console_ui_bring_to_front(void);
// sdl_ios.m: type this line, then Enter, into the game's focused text field.
void rt_ios_type_line(const char *utf8);
