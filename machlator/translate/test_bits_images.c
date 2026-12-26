// nvn_bits_image.h: images that only hold bits are declared uint, all others stay as they are. The shaders here are made up.
//   cc -std=c11 -D_GNU_SOURCE -Wall -Wextra -fsanitize=address,undefined test_bits_images.c -o t && ./t
// With arguments (in.metal out.metal) it rewrites a file and prints how many images were taken.
#include "../../dm/gfx/nvn/nvn_bits_image.h"
#include <stdio.h>

static int g_bad;
static void check(const char *name, const char *src, int want, const char *const *has) {
    size_t n = strlen(src); int k = -1;
    char *exact = malloc(n); memcpy(exact, src, n);   // no zero behind the text: a read past its end shows
    uint64_t ids[BITS_IMAGE_IDS / 64], none = 0; char *r = bits_images_source(exact, &n, &k, ids);
    for (int i = 1; i < BITS_IMAGE_IDS / 64; i++) none |= ids[i];
    int ok = k == want && !r == !want && (!r || strlen(r) == n) && !none && ids[0] == (want ? 1ull << 3 : 0);   // every image taken here is [[id(3)]]
    for (; ok && has && *has; has++) if (!strstr(r ? r : src, *has)) { printf("  misses: %s\n", *has); ok = 0; }
    printf("%-28s %s (%d images)\n", name, ok ? "ok" : "WRONG", k); if (!ok) { g_bad++; if (r) puts(r); }
    free(r); free(exact);
}
#define IMG(kind, acc, name) "    " kind "<float" acc "> " name " [[id(3)]];\n"
#define READ(v, i) "    float " v " = s." i ".read(uint3(int3(_1, _2, _3))).x;\n"

int main(int argc, char **argv) {
    if (argc == 3) {
        FILE *f = fopen(argv[1], "rb"); if (!f) return 2;
        fseek(f, 0, SEEK_END); size_t n = (size_t)ftell(f); rewind(f); char *b = malloc(n ? n : 1); if (fread(b, 1, n, f) != n) return 2; fclose(f);
        int k = 0; uint64_t ids[BITS_IMAGE_IDS / 64]; char *r = bits_images_source(b, &n, &k, ids);
        f = fopen(argv[2], "wb"); if (!f) return 2; fwrite(r ? r : b, 1, n, f); fclose(f);
        printf("%d images: %s\n", k, argv[1]); free(r); free(b); return 0;
    }
    check("read and write", IMG("texture3d", ", access::read_write", "cp_i_a") "spvImageFence(s.cp_i_a);\n" READ("_4", "cp_i_a")
          "    float _5 = float2(as_type<half2>(as_type<uint>(_4))).x;\n    s.cp_i_a.write(float4(as_type<float>(_7), as_type<float>(_8), as_type<float>(_7), as_type<float>((_7 + 1))), uint3(1));\n", 1,
          (const char *const[]){"texture3d<uint, access::read_write> cp_i_a [[id(3)]]", "float _4 = as_type<float>(s.cp_i_a.read(uint3(int3(_1, _2, _3))).x);",
                                "s.cp_i_a.write(as_type<uint4>(float4(as_type<float>(_7), as_type<float>(_8), as_type<float>(_7), as_type<float>((_7 + 1)))), uint3(1));", NULL});
    check("read only, twice", IMG("texture3d", "", "cp_i_a") READ("_4", "cp_i_a") READ("_41", "cp_i_a") "float _5 = float2(as_type<half2>(as_type<uint>(_4))).y; int _6 = as_type<int>(_4) + as_type<int>(_41);\n", 1,
          (const char *const[]){"texture3d<uint> cp_i_a", "float _41 = as_type<float>(", NULL});
    check("write only", IMG("texture2d", ", access::write", "fp_i_a") "s.fp_i_a.write(float4(as_type<float>(_7), as_type<float>(_7), as_type<float>(_7), as_type<float>(_7)), uint2(1));", 0, NULL);
    check("2d, 2d array", IMG("texture2d_array", "", "fp_i_a") "float _4 = s.fp_i_a.read(uint2(1), 0u).x; float _5 = float2(as_type<half2>(as_type<uint>(_4))).x;\n", 1,
          (const char *const[]){"texture2d_array<uint> fp_i_a", "float _4 = as_type<float>(s.fp_i_a.read(uint2(1), 0u).x);", NULL});
    check("the bits of a number", IMG("texture3d", "", "cp_i_a") READ("_4", "cp_i_a") "float _5 = as_type<float>(as_type<uint>(_4) & 2147483647u);\n", 0, NULL);
    check("one of two", IMG("texture3d", "", "cp_i_a") "    texture3d<float> cp_i_ab [[id(9)]];\n" READ("_4", "cp_i_a") READ("_5", "cp_i_ab") "half2 _6 = as_type<half2>(as_type<uint>(_4)); float _8 = _5 * 2.0;\n", 1,
          (const char *const[]){"texture3d<uint> cp_i_a [[", "texture3d<float> cp_i_ab [[", "float _5 = s.cp_i_ab.read", NULL});
    check("used as a number too", IMG("texture3d", "", "cp_i_a") READ("_4", "cp_i_a") "half2 _6 = as_type<half2>(as_type<uint>(_4)); float _8 = _4 * 2.0;\n", 0, NULL);
    check("never used", IMG("texture3d", "", "cp_i_a") READ("_4", "cp_i_a"), 0, NULL);
    check("numbers written", IMG("texture3d", ", access::write", "cp_i_a") "s.cp_i_a.write(float4(_7, _7, _7, _7), uint3(1)); uint _1 = as_type<uint>(_7);\n", 0, NULL);
    check("one number among bits", IMG("texture3d", ", access::write", "cp_i_a") "s.cp_i_a.write(float4(as_type<float>(_7), 1.0, as_type<float>(_7), as_type<float>(_7)), uint3(1));\n", 0, NULL);
    check("bits in a sum", IMG("texture3d", ", access::write", "cp_i_a") "s.cp_i_a.write(float4(as_type<float>(_7) + 1.0, as_type<float>(_7), as_type<float>(_7), as_type<float>(_7)), uint3(1));\n", 0, NULL);
    check("bits read, numbers written", IMG("texture3d", ", access::read_write", "cp_i_a") READ("_4", "cp_i_a") "half2 _6 = as_type<half2>(as_type<uint>(_4)); s.cp_i_a.write(float4(_7, _7, _7, _7), uint3(1));\n", 0, NULL);
    check("whole texel", IMG("texture2d", "", "cp_i_a") "float4 _4 = s.cp_i_a.read(uint2(1)); half2 _5 = as_type<half2>(as_type<uint>(_4.x));\n", 0, NULL);
    check("another use", IMG("texture3d", "", "cp_i_a") READ("_4", "cp_i_a") "half2 _6 = as_type<half2>(as_type<uint>(_4)); uint w = s.cp_i_a.get_width();\n", 0, NULL);
    check("a texture, not an image", IMG("texture3d", "", "cp_t_a") READ("_4", "cp_t_a") "half2 _6 = as_type<half2>(as_type<uint>(_4));\n", 0, NULL);
    check("already uint", "texture3d<uint> cp_i_a [[id(3)]];\nuint _4 = s.cp_i_a.read(uint3(1)).x; float _5 = as_type<float>(_4);\n", 0, NULL);
    check("an id out of range", "    texture3d<float> cp_i_a [[id(256)]];\n" READ("_4", "cp_i_a") "half2 _6 = as_type<half2>(as_type<uint>(_4));\n", 0, NULL);
    check("cut short", IMG("texture3d", "", "cp_i_a") "    float _4 = s.cp_i_a.read(uint3(as_type<", 0, NULL);
    check("empty", "", 0, NULL);
    printf("%s\n", g_bad ? "FAILED" : "all passed"); return g_bad != 0;
}
