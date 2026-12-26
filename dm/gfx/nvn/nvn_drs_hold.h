// One size for a game's dynamic resolution (DM_NVN_DRS_HOLD, the profile's drs_hold).
//
// A game that times its GPU work with counter reports lowers its render size when the time is long and raises it when it is short. On a phone the time swings with the clock and the
// scene, so the size steps up and down all the time: each step costs history in the upscaler, and time won elsewhere goes into a larger picture instead of more frames.
// With low the game's GPU clock runs fast, so every span between two reports reads several times too long and the game stays at its smallest size; with full it runs slowly and the game
// stays at its largest. Every GPU time the game can ask for goes through the same clock (counter reports, nvnDeviceGetCurrentTimestampInNanoseconds), so their order and the ratios
// between them stay as they were. The CPU's clock is not touched: the game's speed and its frame pacing do not change.
#pragma once
#include <stdint.h>
#include <string.h>

enum { DRS_GAME = 0, DRS_LOW = 1, DRS_FULL = 2 };
enum { DRS_LOW_MUL = 4, DRS_FULL_DIV = 8 };   // a frame of 8 ms reads 32, one of 100 ms reads 12.5
// The name of a mode, as in DM_NVN_DRS_HOLD and the profile's key; -1: none
static inline int drs_mode(const char *s) { return !s || !*s ? -1 : !strcmp(s, "game") || !strcmp(s, "none") ? DRS_GAME : !strcmp(s, "low") ? DRS_LOW : !strcmp(s, "full") ? DRS_FULL : -1; }
// ns on the clock that starts at base; a time before base stays
static inline uint64_t drs_ns(int mode, uint64_t base, uint64_t ns) {
    if (mode == DRS_GAME || ns <= base) return ns;
    return base + (mode == DRS_LOW ? (ns - base) * DRS_LOW_MUL : (ns - base) / DRS_FULL_DIV);
}
