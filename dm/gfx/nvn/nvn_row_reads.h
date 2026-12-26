// Constant buffers read by the row, not by the number.
//
// A shader that indexes a constant buffer by a byte address comes out of the translator with two divisions per number: the row is the address / 16, the column (address / 4) & 3. A
// skinned character takes four bones of three rows from up to four buffers, so its vertex shader holds some 190 reads of one float each, every one with a column worked out at run
// time. That `bone * 48 + 8` always lies in the third column is lost on the compiler of an Adreno's driver: it fetched each number alone, ran out of registers and kept 148 of them
// in memory. The characters of Elden Ring took 19 of the 24 ms of its main pass that way.
//
// Where the address is a multiple of 16 plus a constant, the column is written as the constant it is, and the row as (multiple + whole rows) >> 4, the same words for all four numbers
// of a row. A graphics compiler then finds one read of a whole row in them. The value is the same for every address, those that wrap around included, and the check of the
// buffer's length still looks at the same row.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { ROW_IDS = 1 << 20 };   // value names are _1, _2, ...
enum { ROW_NONE, ROW_BYTES, ROW_WORDS };
typedef struct { uint32_t base, off; int kind; } row_val;   // the byte address _base + off, _base a multiple of 16; ROW_WORDS: that address / 4

static inline int row_wordc(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'; }
// Steps over the text s at *p, when it is there
static inline int row_lit(const char **p, const char *e, const char *s) { size_t n = strlen(s); if ((size_t)(e - *p) < n || memcmp(*p, s, n)) return 0; *p += n; return 1; }
static inline int row_num(const char **p, const char *e, uint32_t *v) {
    const char *q = *p; uint64_t x = 0;
    while (q < e && *q >= '0' && *q <= '9' && x <= UINT32_MAX) x = x * 10 + (uint64_t)(*q++ - '0');
    if (q == *p || x > UINT32_MAX || (q < e && row_wordc(*q))) return 0;
    *v = (uint32_t)x; *p = q; return 1;
}
static inline int row_id(const char **p, const char *e, uint32_t *id) {
    const char *q = *p; if (q >= e || *q != '_') return 0;
    q++; if (!row_num(&q, e, id) || *id >= ROW_IDS) return 0;
    *p = q; return 1;
}
// Marks the values that something writes to after their declaration (loop counters). Returns 1 + the highest name, 0 when there is none
static inline uint32_t row_scan(const char *b, const char *e, uint8_t *again) {
    uint32_t top = 0;
    for (const char *p = b; p < e && (p = memchr(p, '_', (size_t)(e - p))); ) {
        const char *s = p; uint32_t id;
        if ((s > b && row_wordc(s[-1])) || !row_id(&p, e, &id)) { p = s + 1; continue; }
        if (id >= top) top = id + 1;
        const char *q = p; while (q < e && *q == ' ') q++;
        size_t left = (size_t)(e - q);
        int writes = left >= 2 && ((*q == '=' && q[1] != '=') || (memchr("+-*/%&|^", *q, 8) && q[1] == '=') || ((*q == '+' || *q == '-') && q[1] == *q) ||
                                   (left >= 3 && (*q == '<' || *q == '>') && q[1] == *q && q[2] == '='));
        int declares = s - b >= 2 && s[-1] == ' ' && row_wordc(s[-2]);   // its type stands before the name
        int before = s - b >= 2 && ((s[-1] == '+' && s[-2] == '+') || (s[-1] == '-' && s[-2] == '-'));
        if (before || (writes && !declares)) again[id] = 1;
    }
    return top;
}
// What the statement "int|uint _id = [p, le)" gives. put: the statement that replaces it ("" when it stays); *reads counts the columns that became constants
static inline row_val row_value(const char *p, const char *le, int is_int, uint32_t id, const row_val *v, char put[96], int *reads) {
    const row_val none = {0}; const char *q = p; uint32_t a, k;
    if (is_int && row_lit(&q, le, "int(uint(") && row_id(&q, le, &a)) {
        const char *o = q;
        if (row_lit(&o, le, ") * uint(") && row_num(&o, le, &k) && row_lit(&o, le, "));") && o == le) return k && !(k & 15) ? (row_val){ id, 0, ROW_BYTES } : none;
        o = q;
        if (row_lit(&o, le, ") << uint(") && row_num(&o, le, &k) && row_lit(&o, le, "));") && o == le) return k >= 4 && k < 32 ? (row_val){ id, 0, ROW_BYTES } : none;
        o = q;
        if (row_lit(&o, le, ") + uint(") && row_num(&o, le, &k) && row_lit(&o, le, "));") && o == le && v[a].kind == ROW_BYTES) return (row_val){ v[a].base, v[a].off + k, ROW_BYTES };
        return none;
    }
    q = p;
    if (is_int && row_lit(&q, le, "int(uint(int(") && row_id(&q, le, &a) && row_lit(&q, le, ")) + uint(") && row_num(&q, le, &k) && row_lit(&q, le, "));") && q == le) {
        // The next number, when it is one of the same row: past the row's end the last address of all would wrap around in one of the two sums only
        return v[a].kind == ROW_WORDS && k < 4 && (v[a].off >> 2 & 3) + k < 4 ? (row_val){ v[a].base, v[a].off + 4 * k, ROW_WORDS } : none;
    }
    q = p;
    if (!is_int && row_lit(&q, le, "uint(int(uint(")) {
        int in = row_lit(&q, le, "int(");
        if (!row_id(&q, le, &a) || (in && !row_lit(&q, le, ")")) || !row_lit(&q, le, ") >> uint(2)));") || q != le) return none;
        if (v[a].kind == ROW_BYTES) return (row_val){ v[a].base, v[a].off, ROW_WORDS };
        uint32_t rows = v[a].off & ~15u;
        if (v[a].kind == ROW_WORDS && rows) snprintf(put, 96, "uint _%u = (uint(_%u) + %uu) >> 4u;", id, v[a].base, rows);
        else if (v[a].kind == ROW_WORDS) snprintf(put, 96, "uint _%u = uint(_%u) >> 4u;", id, v[a].base);
        return none;
    }
    q = p;
    if (is_int) {
        int in = row_lit(&q, le, "int(");
        if (row_id(&q, le, &a) && (!in || row_lit(&q, le, ")")) && row_lit(&q, le, " & 3;") && q == le && v[a].kind == ROW_WORDS) {
            snprintf(put, 96, "const int _%u = %u;", id, v[a].off >> 2 & 3); ++*reads;   // const: some compilers take only that for an index known in advance
        }
    }
    return none;
}
// The text b[0, *n) with such reads by the row, in malloc'd memory (*n its length), or NULL when it has none. *reads: how many columns became constants
static inline char *row_reads_source(const char *b, size_t *n, int *reads) {
    const char *e = b + *n; *reads = 0;
    if (!memmem(b, *n, " & 3;", 5)) return NULL;
    uint8_t *again = calloc(ROW_IDS, 1); uint32_t top = again ? row_scan(b, e, again) : 0;
    row_val *v = top ? calloc(top, sizeof *v) : NULL;
    size_t cap = *n + *n / 4 + 256, at = 0; char *r = v ? malloc(cap) : NULL;
    for (const char *l = b; r && l < e; ) {
        const char *le = memchr(l, '\n', (size_t)(e - l)), *p = l; if (!le) le = e;
        const char *next = le < e ? le + 1 : e, *keep = next; char put[96] = ""; uint32_t id;   // keep: where the words that stay end
        while (p < le && *p == ' ') p++;
        const char *words = p; int is_int = row_lit(&p, le, "int ");
        if ((is_int || row_lit(&p, le, "uint ")) && row_id(&p, le, &id) && row_lit(&p, le, " = ")) {
            row_val got = row_value(p, le, is_int, id, v, put, reads);
            v[id] = again[id] ? (row_val){0} : got;
            if (*put) keep = words;
        }
        size_t head = (size_t)(keep - l), pn = strlen(put), tail = pn ? (size_t)(next - le) : 0;
        if (at + head + pn + tail + 1 > cap) {
            char *m = realloc(r, cap = cap * 2 + head); if (!m) { free(r); r = NULL; break; }
            r = m;
        }
        memcpy(r + at, l, head); at += head; memcpy(r + at, put, pn); at += pn; memcpy(r + at, le, tail); at += tail;
        l = next;
    }
    free(again); free(v);
    if (r && *reads) { r[at] = 0; *n = at; return r; }
    *reads = 0; free(r); return NULL;
}
