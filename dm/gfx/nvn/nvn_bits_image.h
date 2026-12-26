// Shader images whose texels are bits, not numbers.
//
// On the Switch a formatted surface access moves 32-bit registers, so a shader may pack two half floats into one register and keep them in an R32_UINT volume (Elden Ring's fog:
// density and three colours in two of them). The translator does not know the texture's format and declares such an image float: every texel read goes through as_type<uint> before
// it is used, every texel written comes out of as_type<float>. Metal leaves a float access to an integer texture undefined. Apple's GPUs hand the bits over; an Adreno converts, and
// small values came back as zero or as other numbers: coloured blocks over the whole picture. A float view of the texture would not do either, as it may flush what is a
// denormal as a float, and "blue is nearly nothing" in the upper half makes one.
//
// So where the text shows that an image is only ever used that way, it is declared uint, and the bits pass unchanged. An image with any other use keeps its declaration. Bits alone
// are not enough: a compiler also takes the bits of an ordinary number (to clear its sign, to choose between two). Only a texel taken apart into two half floats says that the
// texture's words are packed; an image that is only written shows no such thing and stays float.
// The Android renderer of nxnative's Banana Native branch retypes the SPIR-V for the same reason (vka_spv_img_retype); this works on the Metal text and shares no code with it.
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static inline int bi_word(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'; }
static inline int bi_at(const char *b, const char *e, const char *p, const char *s) { size_t n = strlen(s); (void)b; return (size_t)(e - p) >= n && !memcmp(p, s, n); }
// The next occurrence of the word w[0, n) in [p, e)
static inline const char *bi_find(const char *b, const char *p, const char *e, const char *w, size_t n) {
    for (; p < e && (p = memmem(p, (size_t)(e - p), w, n)); p++)
        if ((p == b || !bi_word(p[-1])) && (p + n == e || !bi_word(p[n]))) return p;
    return NULL;
}
// The bracket that closes the one at p, NULL when the text ends first
static inline const char *bi_close(const char *p, const char *e) {
    int d = 0;
    for (; p < e; p++) { if (*p == '(') d++; else if (*p == ')' && !--d) return p; }
    return NULL;
}
// The start of the expression that ends in the member at p ("spvDescriptorSet0." before it)
static inline const char *bi_expr(const char *b, const char *p) { while (p > b && (bi_word(p[-1]) || p[-1] == '.')) p--; return p; }
// Whether every use of the value w[0, n) but the one at `made` takes its bits. *halves: raised when one takes them as two half floats
static inline int bi_only_bits(const char *b, const char *e, const char *w, size_t n, const char *made, int *halves) {
    static const char U[] = "as_type<uint>(", I[] = "as_type<int>(", H[] = "as_type<half2>(as_type<uint>(";
    int uses = 0;
    for (const char *p = b; (p = bi_find(b, p, e, w, n)); p += n) {
        if (p == made) continue;
        size_t before = (size_t)(p - b);
        int u = before >= sizeof U - 1 && !memcmp(p - (sizeof U - 1), U, sizeof U - 1), i = before >= sizeof I - 1 && !memcmp(p - (sizeof I - 1), I, sizeof I - 1);
        if ((!u && !i) || p + n >= e || p[n] != ')') return 0;
        if (before >= sizeof H - 1 && !memcmp(p - (sizeof H - 1), H, sizeof H - 1)) *halves = 1;
        uses++;
    }
    return uses > 0;
}
// Whether each of the values in the brackets that open at p is as_type<float>(...) and nothing more
static inline int bi_from_bits(const char *p, const char *e) {
    static const char F[] = "as_type<float>(";
    const char *end = bi_close(p, e); if (!end) return 0;
    for (p++;;) {
        while (p < end && *p == ' ') p++;
        if (!bi_at(p, end, p, F)) return 0;
        const char *c = bi_close(p + sizeof F - 2, end); if (!c) return 0;
        p = c + 1;
        if (p == end) return 1;
        if (*p != ',') return 0;
        p++;
    }
}

typedef struct { const char *at; size_t skip; const char *put; } bi_edit;   // at `at`, `skip` bytes go and `put` comes
typedef struct { bi_edit *v; size_t n, cap; int bad; } bi_edits;
static inline void bi_add(bi_edits *o, const char *at, size_t skip, const char *put) {
    if (o->n == o->cap) { size_t c = o->cap ? o->cap * 2 : 64; bi_edit *v = realloc(o->v, c * sizeof *v); if (!v) { o->bad = 1; return; } o->v = v; o->cap = c; }
    o->v[o->n++] = (bi_edit){ at, skip, put };
}
static inline int bi_cmp(const void *x, const void *y) { const bi_edit *a = x, *b = y; return a->at < b->at ? -1 : a->at > b->at; }

// The edits for the image w[0, n) declared at decl; nothing is added (0) when some use of it is not of bits
static inline int bi_image(const char *b, const char *e, const char *w, size_t n, const char *decl, bi_edits *o) {
    size_t keep = o->n; int halves = 0;
    for (const char *p = b; (p = bi_find(b, p, e, w, n)); p += n) {
        if (p == decl) continue;
        const char *x = bi_expr(b, p), *q = p + n;
        if (bi_at(b, e, q, ")") && x - b >= 14 && !memcmp(x - 14, "spvImageFence(", 14)) continue;
        if (bi_at(b, e, q, ".read(")) {   // float NAME = IMAGE.read(...).x;
            const char *c = bi_close(q + 5, e); if (!c || !bi_at(b, e, c, ").x;")) goto other;
            if (x - b < 4 || memcmp(x - 3, " = ", 3)) goto other;
            const char *ne = x - 3, *ns = ne; while (ns > b && bi_word(ns[-1])) ns--;
            if (ns == ne || ns - b < 6 || memcmp(ns - 6, "float ", 6) || !bi_only_bits(b, e, ns, (size_t)(ne - ns), ns, &halves)) goto other;
            bi_add(o, x, 0, "as_type<float>("); bi_add(o, c + 3, 0, ")");
        } else if (bi_at(b, e, q, ".write(float4(")) {
            const char *open = q + 13, *c = bi_close(open, e);
            if (!c || c + 1 >= e || c[1] != ',' || !bi_from_bits(open, e)) goto other;
            bi_add(o, q + 7, 0, "as_type<uint4>("); bi_add(o, c + 1, 0, ")");
        } else goto other;
    }
    if (halves) return 1;
other:
    o->n = keep; return 0;
}

enum { BITS_IMAGE_IDS = 256 };
// The text b[0, *n) with such images declared uint, in malloc'd memory (*n its length), or NULL when it has none. *images: how many; ids: a bit for the [[id(...)]] of each
static inline char *bits_images_source(const char *b, size_t *n, int *images, uint64_t ids[BITS_IMAGE_IDS / 64]) {
    const char *e = b + *n; bi_edits o = {0}; *images = 0; memset(ids, 0, BITS_IMAGE_IDS / 8);
    if (!memmem(b, *n, "as_type<", 8)) return NULL;
    static const char *const kinds[] = { "texture2d<float", "texture2d_array<float", "texture3d<float" };
    for (size_t k = 0; k < sizeof kinds / sizeof *kinds; k++) {
        size_t kn = strlen(kinds[k]);
        for (const char *p = b; p < e && (p = memmem(p, (size_t)(e - p), kinds[k], kn)); p += kn) {
            if (p > b && bi_word(p[-1])) continue;
            const char *t = p + kn;   // the end of "...<float"
            const char *g = memchr(t, '>', (size_t)(e - t)); if (!g || g - t > 24 || (g != t && *t != ',')) continue;
            if (g + 1 >= e || g[1] != ' ') continue;
            const char *w = g + 2, *we = w; while (we < e && bi_word(*we)) we++;
            if (we - w < 5 || memcmp(w + 1, "p_i_", 4) || !bi_at(b, e, we, " [[id(")) continue;   // cp_i_, vp_i_, fp_i_: an image slot
            unsigned id = 0; const char *d = we + 6; while (d < e && *d >= '0' && *d <= '9' && id < BITS_IMAGE_IDS) id = id * 10 + (unsigned)(*d++ - '0');
            if (d == we + 6 || id >= BITS_IMAGE_IDS || !bi_at(b, e, d, ")]]")) continue;
            size_t keep = o.n; bi_add(&o, t - 5, 5, "uint");
            if (bi_image(b, e, w, (size_t)(we - w), w, &o)) { ++*images; ids[id / 64] |= 1ull << (id % 64); } else o.n = keep;
        }
    }
    char *r = NULL;
    if (*images && !o.bad) {
        size_t grow = 0; for (size_t i = 0; i < o.n; i++) grow += strlen(o.v[i].put);
        qsort(o.v, o.n, sizeof *o.v, bi_cmp);
        if ((r = malloc(*n + grow + 1))) {
            char *d = r; const char *s = b;
            for (size_t i = 0; i < o.n; i++) {
                memcpy(d, s, (size_t)(o.v[i].at - s)); d += o.v[i].at - s;
                size_t pn = strlen(o.v[i].put); memcpy(d, o.v[i].put, pn); d += pn; s = o.v[i].at + o.v[i].skip;
            }
            memcpy(d, s, (size_t)(e - s)); d += e - s; *d = 0; *n = (size_t)(d - r);
        }
    }
    if (!r) *images = 0;
    free(o.v); return r;
}
