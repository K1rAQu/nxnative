// The part of a DLSS output a game reads (dm/gfx/nvn/nvn_dlss_region.h): the sizes seen in ELDEN RING Tarnished Edition, the limits, and the games without the rule
//   cc -std=gnu11 -Wall -Wextra -Werror dm/gfx/tests/t_dlss_region.c -o t_dlss_region && ./t_dlss_region
#include "../nvn/nvn_dlss_region.h"
#include <stdio.h>
static int checks, failed;
static void is(int factor, uint32_t iw, uint32_t ih, uint32_t ow, uint32_t oh, uint32_t w, uint32_t h, const char *what) {
    uint32_t rw = 0, rh = 0; dlss_shown_region(dlss_shown_flags(0x4a, factor), iw, ih, ow, oh, &rw, &rh); checks++;
    if (rw != w || rh != h) { failed++; fprintf(stderr, "FAIL: %s: %ux%u, expected %ux%u\n", what, rw, rh, w, h); }
}
int main(void) {
    is(2, 1024, 576, 1536, 864, 1536, 864, "an input above half the output reads all of it");
    is(2, 768, 432, 1536, 864, 1536, 864, "half the output reads all of it");
    is(2, 640, 360, 1536, 864, 1280, 720, "a smaller input reads twice its size");
    is(2, 512, 288, 1536, 864, 1024, 576, "the smallest input reads twice its size");
    is(3, 512, 288, 1536, 864, 1536, 864, "a third of the output with the method for a third");
    is(1, 512, 288, 1536, 864, 512, 288, "the method that keeps the size");
    is(2, 512, 576, 1536, 864, 1024, 864, "each axis for itself");
    is(0, 512, 288, 1536, 864, 1536, 864, "no rule, all of it");
    is(2, 0, 0, 1536, 864, 1536, 864, "no input size, all of it");
    is(2, 0xffffffffu, 0xffffffffu, 1536, 864, 1536, 864, "no overflow");
    uint32_t pw = 0, ph = 0;
    for (uint32_t w = 1; w <= 1536; w++) {   // never empty, never past the output, and never smaller for a larger input
        uint32_t rw, rh; dlss_shown_region(dlss_shown_flags(0, 2), w, w, 1536, 864, &rw, &rh); checks++;
        if (!rw || !rh || rw > 1536 || rh > 864 || rw < pw || rh < ph) { failed++; fprintf(stderr, "FAIL: input %u reads %ux%u\n", w, rw, rh); }
        pw = rw; ph = rh;
    }
    checks++;
    if ((dlss_shown_flags(0xffffffffu, 0) >> DLSS_SHOWN_SHIFT) || (dlss_shown_flags(0x4a, 2) & 0xfffffff) != 0x4a) { failed++; fprintf(stderr, "FAIL: the game's flags and the factor stay apart\n"); }
    printf("t_dlss_region: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
