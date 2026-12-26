// How much of an NVN2 DLSS network's output the game reads (nvn_mtl.m dlss_eval).
//
// A game with a dynamic resolution hands one network inputs of many sizes. The network fills its whole output from each of them, and most games read all of it. ELDEN RING Tarnished
// Edition does not: from its 1536x864 network (method 0, an input of half the output) it reads 1536x864 with an input of 1024x576, but 1024x576 with one of 512x288, its input's size
// times the method's factor, no more than the network has. With the network's whole output drawn, the 3D scene then stood 1.5 times too large, cut off at the right and below, while
// the interface over it kept its place: on a phone, which goes down to 512x288, the picture jumped between the two.
//
// The factor travels in the upper bits of p_dlss.flags, which NVN2 leaves free: the record keeps its size, and a capture made before has no factor there and reads the whole output.
#pragma once
#include <stdint.h>

enum { DLSS_SHOWN_SHIFT = 28 };
// factor: output / input of the network's method (1 to 3); 0 = the game reads the whole output
static inline uint32_t dlss_shown_flags(uint32_t flags, int factor) { return (flags & ((1u << DLSS_SHOWN_SHIFT) - 1)) | (uint32_t)(factor & 15) << DLSS_SHOWN_SHIFT; }
static inline void dlss_shown_region(uint32_t flags, uint32_t iw, uint32_t ih, uint32_t ow, uint32_t oh, uint32_t *rw, uint32_t *rh) {
    uint64_t f = flags >> DLSS_SHOWN_SHIFT; *rw = ow; *rh = oh;
    if (!f || !iw || !ih) return;
    if (f * iw < ow) *rw = (uint32_t)(f * iw);
    if (f * ih < oh) *rh = (uint32_t)(f * ih);
}
