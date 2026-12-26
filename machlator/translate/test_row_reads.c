// nvn_row_reads.h: numbers of a constant buffer whose place in the row is known are read there, all others stay as they are. The shaders here are made up.
//   cc -std=c11 -D_GNU_SOURCE -Wall -Wextra -fsanitize=address,undefined test_row_reads.c -o t && ./t
// With arguments (in.metal out.metal) it rewrites a file and prints how many reads were changed.
#include "../../dm/gfx/nvn/nvn_row_reads.h"

static int g_bad;
static void check(const char *name, const char *src, int want, const char *const *has) {
    size_t n = strlen(src); int k = -1;
    char *exact = malloc(n ? n : 1); memcpy(exact, src, n);   // no zero behind the text: a read past its end shows
    char *r = row_reads_source(exact, &n, &k);
    int ok = k == want && !r == !want && (!r || strlen(r) == n);
    for (; ok && has && *has; has++) if (!strstr(r ? r : src, *has)) { printf("  misses: %s\n", *has); ok = 0; }
    printf("%-36s %s (%d reads)\n", name, ok ? "ok" : "WRONG", k); if (!ok) { g_bad++; if (r) puts(r); }
    free(r); free(exact);
}
#define HAS(...) (const char *const[]){ __VA_ARGS__, NULL }
#define BONE "    int _10 = int(uint(_9) * uint(48));\n"
#define READ "    uint _12 = uint(int(uint(_11) >> uint(2)));\n    uint _13 = uint(int(uint(int(_12)) >> uint(2)));\n    int _14 = int(_12) & 3;\n"
#define NEXT "    int _15 = int(uint(int(_12)) + uint(1));\n    uint _16 = uint(int(uint(_15) >> uint(2)));\n    int _17 = _15 & 3;\n"

// The same sums as in the text before and after, for every place in a row, addresses that wrap around included
static void sums(void) {
    uint32_t x = 1; int bad = 0;
    for (int i = 0; i < 2000000; i++) {
        x = x * 1664525u + 1013904223u; uint32_t base = (x ^ x >> 13) & ~15u, off = (uint32_t)i % 4096;
        if (i & 1) base = 0u - (uint32_t)(i % 512) * 16;
        uint32_t word = (base + off) >> 2;
        for (uint32_t k = 0; (off >> 2 & 3) + k < 4; k++) bad |= (word + k) >> 2 != (base + ((off + 4 * k) & ~15u)) >> 4 || ((word + k) & 3) != ((off + 4 * k) >> 2 & 3);
    }
    printf("%-36s %s\n", "the sums are the same", bad ? "WRONG" : "ok"); g_bad += bad;
}

int main(int argc, char **argv) {
    if (argc == 3) {
        FILE *f = fopen(argv[1], "rb"); if (!f) return 2;
        fseek(f, 0, SEEK_END); size_t n = (size_t)ftell(f); rewind(f); char *b = malloc(n ? n : 1); if (fread(b, 1, n, f) != n) return 2; fclose(f);
        int k = 0; char *r = row_reads_source(b, &n, &k);
        f = fopen(argv[2], "wb"); if (!f) return 2; fwrite(r ? r : b, 1, n, f); fclose(f);
        printf("%d reads: %s\n", k, argv[1]); free(r); free(b); return 0;
    }
    sums();
    check("a bone's row, two numbers", BONE "    int _11 = int(uint(_10) + uint(40));\n" READ NEXT "    float _18 = s._m0[_13][_14];\n", 2,
          HAS("uint _13 = (uint(_10) + 32u) >> 4u;\n", "    const int _14 = 2;\n", "uint _16 = (uint(_10) + 32u) >> 4u;\n", "    const int _17 = 3;\n", "    uint _12 = uint(int(uint(_11) >> uint(2)));\n", "float _18 = s._m0[_13][_14];\n"));
    check("the first row", BONE "    uint _12 = uint(int(uint(_10) >> uint(2)));\n    uint _13 = uint(int(uint(int(_12)) >> uint(2)));\n    int _14 = int(_12) & 3;\n", 1, HAS("uint _13 = uint(_10) >> 4u;\n", "    const int _14 = 0;\n"));
    check("a shift, two constants", "    int _10 = int(uint(_9) << uint(5));\n    int _19 = int(uint(_10) + uint(16));\n    int _11 = int(uint(_19) + uint(12));\n" READ, 1, HAS("(uint(_10) + 16u) >> 4u;", "    const int _14 = 3;"));
    check("no end of line at the end", BONE "    int _11 = int(uint(_10) + uint(4));\n    uint _12 = uint(int(uint(_11) >> uint(2)));\n    int _14 = int(_12) & 3;", 1, HAS("    const int _14 = 1;"));
    check("the next number is in the next row", BONE "    int _11 = int(uint(_10) + uint(12));\n" READ NEXT, 1, HAS("    const int _14 = 3;", "int _17 = _15 & 3;", "uint _16 = uint(int(uint(_15) >> uint(2)));"));
    check("not a multiple of 16", "    int _10 = int(uint(_9) * uint(40));\n    int _11 = int(uint(_10) + uint(8));\n" READ, 0, NULL);
    check("a small shift", "    int _10 = int(uint(_9) << uint(3));\n    int _11 = int(uint(_10) + uint(8));\n" READ, 0, NULL);
    check("a sum of two values", BONE "    int _11 = int(uint(_10) + uint(_8));\n" READ, 0, NULL);
    check("a negative constant", BONE "    int _11 = int(uint(_10) + uint(-8));\n" READ, 0, NULL);
    check("a counter written later", BONE "    int _11 = int(uint(_10) + uint(8));\n" READ "    _10 = _18;\n", 0, NULL);
    check("a counter of a loop", BONE "    for (; _10 < 96; _10 += 48)\n    {\n    int _11 = int(uint(_10) + uint(8));\n" READ "    }\n", 0, NULL);
    check("counted up", BONE "    int _11 = int(uint(_10) + uint(8));\n" READ "    ++_10;\n", 0, NULL);
    check("a comparison is no write", BONE "    int _11 = int(uint(_10) + uint(8));\n" READ "    bool _18 = _10 == 4 || _10 <= 7;\n", 1, NULL);
    check("another mask", BONE "    uint _12 = uint(int(uint(_10) >> uint(2)));\n    int _14 = int(_12) & 7;\n    int _15 = _9 & 3;\n", 0, NULL);
    check("nothing to do", "float4 f(float4 a) { return a; }\n", 0, NULL);
    check("a name too long", "    int _99999999999 = int(uint(_9) * uint(48));\n    int _14 = _99999999999 & 3;\n", 0, NULL);
    check("empty", "", 0, NULL);
    printf("%s\n", g_bad ? "FAILED" : "all ok"); return g_bad != 0;
}
