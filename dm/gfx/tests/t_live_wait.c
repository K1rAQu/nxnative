// The rule of the screen "the game waits for its shaders" (nvn_live_wait.h), with a clock of its own
#include "../nvn/nvn_live_wait.h"
#include <stdio.h>
static int g_bad;
#define CHECK(x) do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); g_bad++; } } while (0)
int main(void) {
    live_wait w;
    // Two frames, then nothing for minutes: shown after two seconds, kept, gone when the translation is over
    live_wait_begin(&w, 10, 2);
    CHECK(live_wait_step(&w, 10.5, 2, 40) == LIVE_WAIT_NONE);
    CHECK(live_wait_step(&w, 11.5, 2, 90) == LIVE_WAIT_NONE);
    CHECK(live_wait_step(&w, 12.0, 2, 200) == LIVE_WAIT_SHOW);
    for (int i = 0; i < 376; i++) CHECK(live_wait_step(&w, 12.5 + i * 0.5, 2, 300) == LIVE_WAIT_SHOW);
    CHECK(live_wait_step(&w, 200.5, 2, 0) == LIVE_WAIT_SHOW);   // the next stages may come at once
    CHECK(!live_wait_over(&w, 200.5));
    CHECK(live_wait_step(&w, 201.0, 2, 5) == LIVE_WAIT_SHOW);
    CHECK(live_wait_step(&w, 202.0, 2, 0) == LIVE_WAIT_SHOW);
    CHECK(live_wait_step(&w, 202.5, 2, 0) == LIVE_WAIT_HIDE);
    CHECK(live_wait_over(&w, 202.5));
    CHECK(live_wait_step(&w, 203.0, 2, 0) == LIVE_WAIT_NONE);
    // A game that goes on drawing while its shaders are translated is never covered
    live_wait_begin(&w, 0, 100);
    for (int i = 1; i < 200; i++) CHECK(live_wait_step(&w, i * 0.5, 100 + (uint64_t)i, 50) == LIVE_WAIT_NONE);
    // One frame does not end the screen, three do, and it comes back when the frames stop again
    live_wait_begin(&w, 0, 0);
    CHECK(live_wait_step(&w, 2.0, 0, 9) == LIVE_WAIT_SHOW);
    CHECK(live_wait_step(&w, 2.5, 1, 9) == LIVE_WAIT_SHOW);
    CHECK(live_wait_step(&w, 3.0, 2, 9) == LIVE_WAIT_SHOW);
    CHECK(live_wait_step(&w, 3.5, 3, 9) == LIVE_WAIT_HIDE);
    CHECK(live_wait_step(&w, 5.0, 3, 9) == LIVE_WAIT_NONE);
    CHECK(live_wait_step(&w, 5.5, 3, 9) == LIVE_WAIT_SHOW);
    if (g_bad) printf("live wait: %d FAILED\n", g_bad); else puts("live wait: ok");
    return g_bad != 0;
}
