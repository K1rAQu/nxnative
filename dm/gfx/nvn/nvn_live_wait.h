// When the player is told that the game waits for its shaders (nvn_live.inc live_watch): shaders are being translated and no new frame has come for a while. A game that hands over
// thousands of them at its start shows a black screen for minutes, which looks as if it had stopped (Elden Ring on a phone: 2 frames, then none for as long as the translation takes)
#pragma once
#include <stdint.h>

#define LIVE_WAIT_AFTER 2.0   // seconds without a frame before it is shown
#define LIVE_WAIT_REST 1.5    // seconds with nothing left to translate before it goes: a loading game often hands over the next stages at once
#define LIVE_WAIT_FRAMES 3    // frames that end it; one or two are not yet a running game

typedef struct { uint64_t frames; double still, busy; int shown; } live_wait;   // the count of frames at `still`, when it last moved; when something was last being translated
typedef enum { LIVE_WAIT_NONE, LIVE_WAIT_SHOW, LIVE_WAIT_HIDE } live_wait_do;

static inline void live_wait_begin(live_wait *w, double now, uint64_t frames) { w->frames = frames; w->still = w->busy = now; w->shown = 0; }
// Called a few times a second while something is being translated and until live_wait_over
static inline live_wait_do live_wait_step(live_wait *w, double now, uint64_t frames, unsigned long waiting) {
    if (waiting) w->busy = now;
    if (frames - w->frames >= (w->shown ? LIVE_WAIT_FRAMES : 1)) { w->frames = frames; w->still = now; }
    const int show = now - w->busy < LIVE_WAIT_REST && now - w->still >= LIVE_WAIT_AFTER, was = w->shown;
    w->shown = show;
    return show ? LIVE_WAIT_SHOW : was ? LIVE_WAIT_HIDE : LIVE_WAIT_NONE;
}
static inline int live_wait_over(const live_wait *w, double now) { return now - w->busy >= LIVE_WAIT_REST; }
