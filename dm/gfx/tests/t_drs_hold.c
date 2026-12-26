// One size for a game's dynamic resolution (dm/gfx/nvn/nvn_drs_hold.h)
//   cc -std=gnu11 -Wall -Wextra -Werror dm/gfx/tests/t_drs_hold.c -o t_drs_hold && ./t_drs_hold
#include "../nvn/nvn_drs_hold.h"
#include <stdio.h>
static int checks, failed;
#define CHECK(c, what) do { checks++; if (!(c)) { failed++; fprintf(stderr, "FAIL: %s\n", what); } } while (0)
int main(void) {
    const uint64_t b = 5000000000ull, ms = 1000000;
    CHECK(drs_mode("game") == DRS_GAME && drs_mode("none") == DRS_GAME && drs_mode("low") == DRS_LOW && drs_mode("full") == DRS_FULL, "the names");
    CHECK(drs_mode(NULL) == -1 && drs_mode("") == -1 && drs_mode("1") == -1, "anything else is no mode");
    for (int m = DRS_GAME; m <= DRS_FULL; m++) {
        uint64_t last = 0;
        CHECK(drs_ns(m, b, b) == b && drs_ns(m, b, b - 7) == b - 7 && drs_ns(m, b, 0) == 0, "the clock starts where the other one is, and nothing before it moves");
        for (uint64_t t = b - 3 * ms; t < b + 400 * ms; t += 333333) { uint64_t v = drs_ns(m, b, t); CHECK(v >= last, "never backwards"); last = v; }
    }
    // Any span, however late in a session: ten hours on, a frame of 20 ms
    for (uint64_t at = b; at < b + 36000000 * ms; at += 3599999 * ms) {
        CHECK(drs_ns(DRS_GAME, b, at + 20 * ms) - drs_ns(DRS_GAME, b, at) == 20 * ms, "as the game has it");
        CHECK(drs_ns(DRS_LOW, b, at + 20 * ms) - drs_ns(DRS_LOW, b, at) == 80 * ms, "low: four times as long");
        uint64_t f = drs_ns(DRS_FULL, b, at + 20 * ms) - drs_ns(DRS_FULL, b, at);
        CHECK(f >= 2500000 - 1 && f <= 2500000 + 1, "full: an eighth");
    }
    CHECK(drs_ns(DRS_LOW, b, b + 9 * ms) - b > 33 * ms, "low: even a light frame reads past 33 ms");
    CHECK(drs_ns(DRS_FULL, b, b + 100 * ms) - b < 16 * ms, "full: even a very heavy one reads under 16 ms");
    printf("t_drs_hold: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
