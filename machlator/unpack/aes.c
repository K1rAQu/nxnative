// CommonCrypto's AES cryptor for libnxunpack.dylib alone: .NET's own AES on a Mac is the system's CCCryptor, and Machlator answers that one with "not implemented".
// The linker takes these definitions before the system library's, so nothing outside this library is touched. Only what .NET asks for here: AES-128/192/256 in ECB and CBC,
// whole blocks, no padding (.NET pads by itself). Any other request is refused, as CommonCrypto refuses what it cannot do.
#include <arm_neon.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { OK = 0, PARAM = -4300, SMALL = -4301, MEMORY = -4302, ALIGNMENT = -4303, UNIMPLEMENTED = -4305 };
enum { ENCRYPT = 0, MODE_ECB = 1, MODE_CBC = 2 };
typedef struct cryptor { uint8x16_t k[15]; uint8x16_t iv; int rounds, decrypt, cbc; } cryptor;
#define OWN __attribute__((visibility("hidden")))

static uint32_t sub_word(uint32_t w) {   // the S-box, by the AES instruction with an all-zero round key; the same word in every column, so that ShiftRows changes nothing
    return vgetq_lane_u32(vreinterpretq_u32_u8(vaeseq_u8(vreinterpretq_u8_u32(vdupq_n_u32(w)), vdupq_n_u8(0))), 0);
}

static void expand(cryptor *c, const uint8_t *key, int words) {
    uint32_t w[60];
    const int n = 4 * (c->rounds + 1);
    memcpy(w, key, (size_t)words * 4);
    uint32_t rcon = 1;
    for (int i = words; i < n; i++) {
        uint32_t t = w[i - 1];
        if (i % words == 0) { t = sub_word(t >> 8 | t << 24) ^ rcon; rcon = rcon << 1 ^ (rcon >> 7) * 0x11b; }
        else if (words > 6 && i % words == 4) t = sub_word(t);
        w[i] = w[i - words] ^ t;
    }
    for (int i = 0; i <= c->rounds; i++) {
        const int from = c->decrypt ? c->rounds - i : i;
        c->k[i] = vreinterpretq_u8_u32(vld1q_u32(w + 4 * from));
        if (c->decrypt && i && i < c->rounds) c->k[i] = vaesimcq_u8(c->k[i]);
    }
}

static inline uint8x16_t encrypt1(const cryptor *c, uint8x16_t b) {
    for (int i = 0; i < c->rounds - 1; i++) b = vaesmcq_u8(vaeseq_u8(b, c->k[i]));
    return veorq_u8(vaeseq_u8(b, c->k[c->rounds - 1]), c->k[c->rounds]);
}
static inline uint8x16_t decrypt1(const cryptor *c, uint8x16_t b) {
    for (int i = 0; i < c->rounds - 1; i++) b = vaesimcq_u8(vaesdq_u8(b, c->k[i]));
    return veorq_u8(vaesdq_u8(b, c->k[c->rounds - 1]), c->k[c->rounds]);
}

OWN int32_t CCCryptorReset(cryptor *c, const void *iv) {
    if (!c) return PARAM;
    c->iv = iv ? vld1q_u8(iv) : vdupq_n_u8(0);
    return OK;
}

OWN int32_t CCCryptorCreateWithMode(uint32_t op, uint32_t mode, uint32_t alg, uint32_t padding, const void *iv, const void *key, size_t keyLength, const void *tweak, size_t tweakLength,
                                    int numRounds, uint32_t options, cryptor **out) {
    (void)tweak; (void)tweakLength; (void)numRounds; (void)options;
    if (!out || !key) return PARAM;
    *out = NULL;
    if (alg != 0 || padding != 0 || (mode != MODE_ECB && mode != MODE_CBC)) return UNIMPLEMENTED;   // 0: AES; 0: no padding
    if (keyLength != 16 && keyLength != 24 && keyLength != 32) return PARAM;
    cryptor *c = aligned_alloc(16, sizeof *c);
    if (!c) return MEMORY;
    c->rounds = (int)keyLength / 4 + 6;
    c->decrypt = op != ENCRYPT;
    c->cbc = mode == MODE_CBC;
    expand(c, key, (int)keyLength / 4);
    CCCryptorReset(c, iv);
    *out = c;
    return OK;
}

OWN int32_t CCCryptorUpdate(cryptor *c, const void *in, size_t n, void *out, size_t room, size_t *moved) {
    if (moved) *moved = 0;
    if (!c || (n && (!in || !out))) return PARAM;
    if (n % 16) return ALIGNMENT;
    if (room < n) return SMALL;
    const uint8_t *s = in;
    uint8_t *d = out;
    size_t i = 0;
    if (!c->cbc && !c->decrypt) {   // the counter blocks of a whole game go through here: eight at a time
        for (; i + 128 <= n; i += 128) {
            uint8x16_t b[8];
            for (int j = 0; j < 8; j++) b[j] = vld1q_u8(s + i + 16 * j);
            for (int r = 0; r < c->rounds - 1; r++) for (int j = 0; j < 8; j++) b[j] = vaesmcq_u8(vaeseq_u8(b[j], c->k[r]));
            for (int j = 0; j < 8; j++) vst1q_u8(d + i + 16 * j, veorq_u8(vaeseq_u8(b[j], c->k[c->rounds - 1]), c->k[c->rounds]));
        }
    }
    for (; i < n; i += 16) {
        uint8x16_t b = vld1q_u8(s + i), o;
        if (!c->decrypt) { o = encrypt1(c, c->cbc ? veorq_u8(b, c->iv) : b); if (c->cbc) c->iv = o; }
        else { o = decrypt1(c, b); if (c->cbc) { o = veorq_u8(o, c->iv); c->iv = b; } }
        vst1q_u8(d + i, o);
    }
    if (moved) *moved = n;
    return OK;
}

OWN int32_t CCCryptorFinal(cryptor *c, void *out, size_t room, size_t *moved) {   // whole blocks only: nothing is left over
    (void)out; (void)room;
    if (moved) *moved = 0;
    return c ? OK : PARAM;
}

OWN int32_t CCCryptorRelease(cryptor *c) {
    if (c) { memset(c, 0, sizeof *c); free(c); }
    return OK;
}
