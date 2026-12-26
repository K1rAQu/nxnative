// nvn_row_once.h: rows of a constant buffer that are used more than once are read once, before the first use and inside the block that holds them all. The shaders here are made up.
//   cc -std=c11 -D_GNU_SOURCE -Wall -Wextra -fsanitize=address,undefined test_row_once.c -o t && ./t
// With arguments (in.metal out.metal) it rewrites a file and prints how many rows were read once.
#include "../../dm/gfx/nvn/nvn_row_once.h"

static int g_bad;
#define HEAD "struct _16\n{\n    float4 _m0[4096];\n};\n\nstruct _27\n{\n    uint4 _m0[48];\n};\n\nstruct spvDescriptorSetBuffer0\n{\n    constant _16* cp_c3 [[id(0)]];\n" \
             "    constant _27* cp_c27 [[id(1)]];\n    constant _16* cp_c4 [[id(2)]];\n    device _40* cp_s0 [[id(3)]];\n};\n\nkernel void main0(constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]])\n{\n"
#define R(n) "(*spvDescriptorSet0.cp_c4)._m0[" #n "]"
// want: the body afterwards, NULL when the text must stay as it is
static void check(const char *name, const char *body, const char *want, int rows) {
    size_t hn = strlen(HEAD), n = hn + strlen(body); int k = -1;
    char *exact = malloc(n); memcpy(exact, HEAD, hn); memcpy(exact + hn, body, n - hn);   // no zero behind the text: a read past its end shows
    char *r = row_once_source(exact, &n, &k);
    int ok = k == rows && !r == !want && (!r || (strlen(r) == n && !strncmp(r, HEAD, hn) && !strcmp(r + hn, want)));
    printf("%-44s %s (%d rows)\n", name, ok ? "ok" : "WRONG", k); if (!ok) { g_bad++; if (r) puts(r + (n > hn ? hn : 0)); }
    free(r); free(exact);
}

int main(int argc, char **argv) {
    if (argc == 3) {
        FILE *f = fopen(argv[1], "rb"); if (!f) return 2;
        fseek(f, 0, SEEK_END); size_t n = (size_t)ftell(f); rewind(f); char *b = malloc(n ? n : 1); if (fread(b, 1, n, f) != n) return 2; fclose(f);
        int k = 0; char *r = row_once_source(b, &n, &k);
        f = fopen(argv[2], "wb"); if (!f) return 2; fwrite(r ? r : b, 1, n, f); fclose(f);
        printf("%d rows: %s\n", k, argv[1]); free(r); free(b); return 0;
    }
    check("two uses in one block", "    int _1 = 0;\n    float _2 = " R(5) ".x;\n    float _3 = _2 * " R(5) "[_1];\n}\n",
          "    int _1 = 0;\n    const float4 dm_row0 = " R(5) ";\n    float _2 = dm_row0.x;\n    float _3 = _2 * dm_row0[_1];\n}\n", 1);
    check("two uses in one statement", "    float _2 = " R(5) ".x + " R(5) ".y;\n}\n", "    const float4 dm_row0 = " R(5) ";\n    float _2 = dm_row0.x + dm_row0.y;\n}\n", 1);
    check("one use", "    float _2 = " R(5) ".x + " R(6) ".x;\n}\n", NULL, 0);
    check("two branches", "    if (_1)\n    {\n        _2 = " R(5) ".x;\n    }\n    else\n    {\n        _2 = " R(5) ".y;\n    }\n}\n",
          "    const float4 dm_row0 = " R(5) ";\n    if (_1)\n    {\n        _2 = dm_row0.x;\n    }\n    else\n    {\n        _2 = dm_row0.y;\n    }\n}\n", 1);
    check("only in the other branch and behind it", "    if (_1)\n    {\n        _2 = 0.0;\n    }\n    else\n    {\n        _2 = " R(5) ".x;\n    }\n    _3 = " R(5) ".x;\n}\n",
          "    const float4 dm_row0 = " R(5) ";\n    if (_1)\n    {\n        _2 = 0.0;\n    }\n    else\n    {\n        _2 = dm_row0.x;\n    }\n    _3 = dm_row0.x;\n}\n", 1);
    check("a chain of conditions", "    if (_1)\n    {\n        _2 = 0.0;\n    }\n    else if (_2 < " R(5) ".x)\n    {\n        _2 = " R(5) ".y;\n    }\n}\n",
          "    const float4 dm_row0 = " R(5) ";\n    if (_1)\n    {\n        _2 = 0.0;\n    }\n    else if (_2 < dm_row0.x)\n    {\n        _2 = dm_row0.y;\n    }\n}\n", 1);
    check("both inside a branch", "    if (_1)\n    {\n        _4 = 1;\n        _2 = " R(5) ".x;\n        if (_3)\n        {\n            _2 = " R(5) ".y;\n        }\n    }\n}\n",
          "    if (_1)\n    {\n        _4 = 1;\n        const float4 dm_row0 = " R(5) ";\n        _2 = dm_row0.x;\n        if (_3)\n        {\n            _2 = dm_row0.y;\n        }\n    }\n}\n", 1);
    check("a loop's body and its condition", "    int _1 = 0;\n    do\n    {\n        _1++;\n    } while (_1 < as_type<int>(" R(5) ".x) + as_type<int>(" R(5) ".y));\n}\n",
          "    int _1 = 0;\n    const float4 dm_row0 = " R(5) ";\n    do\n    {\n        _1++;\n    } while (_1 < as_type<int>(dm_row0.x) + as_type<int>(dm_row0.y));\n}\n", 1);
    check("cases of a switch", "    switch (_1)\n    {\n        case 0:\n        {\n            _2 = " R(5) ".x;\n            break;\n        }\n        default:\n        {\n            _2 = " R(5) ".y;\n            break;\n        }\n    }\n}\n",
          "    const float4 dm_row0 = " R(5) ";\n    switch (_1)\n    {\n        case 0:\n        {\n            _2 = dm_row0.x;\n            break;\n        }\n        default:\n        {\n            _2 = dm_row0.y;\n            break;\n        }\n    }\n}\n", 1);
    check("a statement over two lines", "    float _2 = fma(_1,\n        " R(5) ".x, " R(5) ".y);\n}\n", "    const float4 dm_row0 = " R(5) ";\n    float _2 = fma(_1,\n        dm_row0.x, dm_row0.y);\n}\n", 1);
    check("blocks within one line", "    if (_1) { _2 = " R(5) ".x; }\n    main0_out out = {};\n    _2 = " R(5) ".y;   // a note {\n}\n",
          "    const float4 dm_row0 = " R(5) ";\n    if (_1) { _2 = dm_row0.x; }\n    main0_out out = {};\n    _2 = dm_row0.y;   // a note {\n}\n", 1);
    check("two buffers, two rows", "    _2 = " R(7) ".x + (*spvDescriptorSet0.cp_c3)._m0[7].x;\n    _3 = (*spvDescriptorSet0.cp_c3)._m0[7].x + " R(7) ".x;\n}\n",
          "    const float4 dm_row0 = " R(7) ";\n    const float4 dm_row1 = (*spvDescriptorSet0.cp_c3)._m0[7];\n    _2 = dm_row0.x + dm_row1.x;\n    _3 = dm_row1.x + dm_row0.x;\n}\n", 2);
    check("two functions", "    _2 = " R(5) ".x + " R(6) ".x + " R(6) ".y;\n}\n\nfragment float4 other()\n{\n    _2 = " R(9) ".x;\n    _3 = " R(9) ".y;\n}\n",
          "    const float4 dm_row1 = " R(6) ";\n    _2 = " R(5) ".x + dm_row1.x + dm_row1.y;\n}\n\nfragment float4 other()\n{\n    const float4 dm_row0 = " R(9) ";\n    _2 = dm_row0.x;\n    _3 = dm_row0.y;\n}\n", 2);
    check("a function laid out otherwise stays, the next not", "    if (_1)\n        _2 = " R(5) ".x;\n    _3 = " R(5) ".y;\n}\n\nvoid g()\n{\n    _2 = " R(9) ".x * " R(9) ".y;\n}\n",
          "    if (_1)\n        _2 = " R(5) ".x;\n    _3 = " R(5) ".y;\n}\n\nvoid g()\n{\n    const float4 dm_row0 = " R(9) ";\n    _2 = dm_row0.x * dm_row0.y;\n}\n", 1);
    check("a brace behind the condition", "    if (_1) {\n        _2 = " R(5) ".x;\n    }\n    _3 = " R(5) ".y;\n}\n", NULL, 0);
    check("comments within a line", "    do\n    {\n        _2 = " R(5) ".x /* one */;\n    } while ((true) && dm_go(_1) /* a loop */);\n    _3 = " R(5) ".y;\n}\n",
          "    const float4 dm_row0 = " R(5) ";\n    do\n    {\n        _2 = dm_row0.x /* one */;\n    } while ((true) && dm_go(_1) /* a loop */);\n    _3 = dm_row0.y;\n}\n", 1);
    check("a comment over two lines", "    _2 = " R(5) ".x; /* one\n    two */\n    _3 = " R(5) ".y;\n}\n", NULL, 0);
    check("a preprocessor line", "#if 1\n    _2 = " R(5) ".x;\n    _3 = " R(5) ".y;\n#endif\n}\n", NULL, 0);
    check("another kind of buffer", "    _2 = (*spvDescriptorSet0.cp_c27)._m0[0].x + (*spvDescriptorSet0.cp_c27)._m0[0].y;\n}\n", NULL, 0);
    check("a place worked out", "    _2 = (*spvDescriptorSet0.cp_c4)._m0[_5].x + (*spvDescriptorSet0.cp_c4)._m0[_5].y;\n}\n", NULL, 0);
    check("read through its address", "    _2 = dm_uword(" R(5) ", 0) + dm_uword(" R(5) ", 1);\n    _3 = &" R(6) " == &" R(6) ";\n}\n", NULL, 0);
    check("no end of the function", "    _2 = " R(5) ".x + " R(5) ".y;\n", NULL, 0);
    check("the text ends in a use", "    _2 = " R(5) ".x + (*spvDescriptorSet0.cp_c4)._m0[5", NULL, 0);
    check("empty body", "}\n", NULL, 0);
    size_t n = 0; int k = -1; char *r = row_once_source("", &n, &k); if (r || k) { g_bad++; puts("empty text WRONG"); }
    printf("%s\n", g_bad ? "FAILED" : "all ok"); return g_bad != 0;
}
