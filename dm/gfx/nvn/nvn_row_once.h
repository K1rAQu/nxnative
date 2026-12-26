// Rows of a constant buffer at a fixed place, read once.
//
// The translator writes every use of a constant out in full: (*spvDescriptorSet0.cp_c4)._m0[17].x wherever the number is wanted. Where the uses lie in different branches, or a write to
// memory stands between them, the compiler of an Adreno's driver reads the row anew each time and works its address out again. Elden Ring's kernel eca0222014b5fbac came to 34,700
// instructions and kept 2500 values in memory that way; with each row read once it is 9800 instructions and 38 values. A row read before the branches can also be fetched ahead of
// the shader, once for a whole draw.
//
// A row used twice or more within a function is read into a value of its own, in the innermost block that holds all its uses and right before the statement with the first of them, so it
// takes a register no longer than it must. That may read a row on a way where the shader did not: the bytes a shader reads at fixed offsets are there in every binding (nvn_rbind.fixw:
// a slot bound shorter is encoded with zeros up to there, an empty one reads the zero bank), and nothing writes to a constant buffer while a shader runs, so the value is the same.
//
// It understands the text as SPIRV-Cross lays it out, a statement to a line and every brace of a block on a line of its own. A function with anything else in it stays as it is.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { ONCE_BUFS = 64, ONCE_NAME = 64 };
typedef struct { char name[ONCE_NAME]; } once_name;
typedef struct { size_t before; int parent, sw; } once_block;   // before: where the statement the block belongs to begins; sw: the body of a switch, where nothing may be declared
typedef struct { size_t at, len, stmt; int block, row; } once_use;
typedef struct { const char *name; size_t nlen; uint32_t num; int uses, block, first; } once_row;
typedef struct { size_t at, len; int row, put; } once_edit;   // put: the declaration goes before `at`; else the text [at, at + len) becomes the value's name

static inline int once_wordc(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_'; }
static inline int once_starts(const char *p, const char *e, const char *s) { size_t n = strlen(s); return (size_t)(e - p) >= n && !memcmp(p, s, n); }
static inline size_t once_word(const char *p, const char *e) { const char *q = p; while (q < e && once_wordc(*q)) q++; return (size_t)(q - p); }
// Grows *v to hold one more of n things of size sz
static inline int once_room(void **v, int *cap, int n, size_t sz) {
    if (n < *cap) return 1;
    int c = *cap ? *cap * 2 : 64; void *m = realloc(*v, (size_t)c * sz); if (!m) return 0;
    *v = m; *cap = c; return 1;
}
// The constant buffers made of rows of four floats: "constant _16* cp_c4 [[id(4)]];" where struct _16 is nothing but float4 _m0[...]
static inline int once_buffers(const char *b, const char *e, once_name *out) {
    int n = 0;
    for (const char *p = b; p < e && (p = memmem(p, (size_t)(e - p), "constant _", 10)); p++) {
        const char *t = p + 9; size_t tn = once_word(t, e); const char *q = t + tn;
        if (!once_starts(q, e, "* ")) continue;
        q += 2; size_t nn = once_word(q, e);
        if (!nn || nn >= ONCE_NAME || tn >= ONCE_NAME || !once_starts(q + nn, e, " [[id(")) continue;
        char head[ONCE_NAME + 48]; int hn = snprintf(head, sizeof head, "struct %.*s\n{\n    float4 _m0[", (int)tn, t);
        const char *d = memmem(b, (size_t)(e - b), head, (size_t)hn);
        if (!d) continue;
        d += hn; while (d < e && *d >= '0' && *d <= '9') d++;
        if (!once_starts(d, e, "];\n};")) continue;
        if (n == ONCE_BUFS) return 0;
        memcpy(out[n].name, q, nn); out[n++].name[nn] = 0;
    }
    return n;
}
static inline int once_edit_cmp(const void *a, const void *b) {
    const once_edit *x = a, *y = b;
    return x->at != y->at ? (x->at < y->at ? -1 : 1) : x->put != y->put ? y->put - x->put : x->row - y->row;
}
typedef struct { const char *b; const once_name *buf; int nbuf; once_block *bl; int nbl, cbl; once_use *us; int nus, cus; once_row *ro; int nro, cro; once_edit *ed; int ned, ced; int oom; } once_state;

// Notes the reads of rows in the line [p, le): they belong to block, their statement begins at stmt
static inline void once_line(once_state *o, const char *p, const char *le, int block, size_t stmt) {
    while (p < le && (p = memmem(p, (size_t)(le - p), "(*spvDescriptorSet", 18))) {
        const char *s = p, *q = p + 18; p = q;
        while (q < le && *q >= '0' && *q <= '9') q++;
        if (q >= le || *q != '.') continue;
        const char *name = s + 2, *f = q + 1; size_t fn = once_word(f, le); q = f + fn;
        if (!once_starts(q, le, ")._m0[")) continue;
        size_t nlen = (size_t)(q - name); q += 6;
        uint64_t num = 0; const char *d = q; while (q < le && *q >= '0' && *q <= '9' && num < 65536) num = num * 10 + (uint64_t)(*q++ - '0');
        if (q == d || q >= le || *q != ']' || num >= 65536) continue;
        q++;
        if ((s > o->b && s[-1] == '&') || (s - o->b >= 9 && !memcmp(s - 9, "dm_uword(", 9))) continue;   // its address is wanted, not its value
        int known = 0; for (int i = 0; i < o->nbuf && !known; i++) known = strlen(o->buf[i].name) == fn && !memcmp(o->buf[i].name, f, fn);
        if (!known) continue;
        int r = 0; while (r < o->nro && !(o->ro[r].num == num && o->ro[r].nlen == nlen && !memcmp(o->ro[r].name, name, nlen))) r++;
        if (r == o->nro) {
            if (!once_room((void **)&o->ro, &o->cro, o->nro, sizeof *o->ro)) { o->oom = 1; return; }
            o->ro[o->nro++] = (once_row){ name, nlen, (uint32_t)num, 0, block, o->nus };
        }
        if (!once_room((void **)&o->us, &o->cus, o->nus, sizeof *o->us)) { o->oom = 1; return; }
        o->us[o->nus++] = (once_use){ (size_t)(s - o->b), (size_t)(q - s), stmt, block, r };
        int a = o->ro[r].block, c = block;   // blocks are numbered as they open, so the later one is never the outer one
        while (a != c) { if (a > c) a = o->bl[a].parent; else c = o->bl[c].parent; }
        o->ro[r].block = a; o->ro[r].uses++; p = q;
    }
}
// Reads the function whose body follows the line "{" that ends before p. Returns where its last line "}" begins, or NULL when the text is not laid out as expected
static inline const char *once_body(once_state *o, const char *p, const char *e) {
    o->nbl = o->nus = o->nro = 0;
    if (!once_room((void **)&o->bl, &o->cbl, 0, sizeof *o->bl)) { o->oom = 1; return NULL; }
    o->bl[o->nbl++] = (once_block){ 0, -1, 0 };
    int cur = 0, head = 0, sw = 0, whole = 1; size_t stmt = 0, closed = 0;   // head: the line before opens a statement whose block must follow; whole: the line before ended its statement
    while (p < e) {
        const char *line = p, *le = memchr(p, '\n', (size_t)(e - p)); if (!le) return NULL;
        if (*line == '}') return cur == 0 && !head && whole ? line : NULL;
        p = le + 1;
        const char *s = line; while (s < le && *s == ' ') s++;
        for (const char *c = s; c + 1 < le; c++) if (c[0] == '/' && c[1] == '/') { le = c; break; }
        while (le > s && (le[-1] == ' ' || le[-1] == '\r')) le--;
        if (s == le) continue;
        if (*s == '#') return NULL;
        for (const char *c = s; (c = memmem(c, (size_t)(le - c), "/*", 2)); ) if (!(c = memmem(c + 2, (size_t)(le - c - 2), "*/", 2))) return NULL;   // a comment must end on its line
        if (*s == '{') {
            if (le - s != 1 || (!head && !whole)) return NULL;
            if (!once_room((void **)&o->bl, &o->cbl, o->nbl, sizeof *o->bl)) { o->oom = 1; return NULL; }
            o->bl[o->nbl] = (once_block){ head ? stmt : (size_t)(line - o->b), cur, head && sw }; cur = o->nbl++; head = sw = 0; whole = 1; continue;
        }
        if (head) return NULL;
        if (*s == '}') {
            if (!whole || cur == 0) return NULL;
            closed = o->bl[cur].before; cur = o->bl[cur].parent;
            if (le - s == 1) continue;
            if (!once_starts(s, le, "} while (") || le[-1] != ';') return NULL;
            once_line(o, s, le, cur, closed); continue;
        }
        int depth = 0; for (const char *c = s; c < le; c++) { depth += *c == '{' ? 1 : *c == '}' ? -1 : 0; if (depth < 0) return NULL; }
        if (depth) return NULL;
        int other = once_starts(s, le, "else") && (le - s == 4 || !once_wordc(s[4]));
        if (whole) stmt = other ? closed : (size_t)(line - o->b);
        else if (other) return NULL;
        once_line(o, s, le, cur, stmt); if (o->oom) return NULL;
        size_t w = once_word(s, le); int opens = other;
        static const char *const words[] = { "if", "for", "while", "do", "switch" };
        for (int i = 0; i < 5 && whole; i++) opens |= strlen(words[i]) == w && !memcmp(s, words[i], w);
        char last = le[-1];
        if (opens && last != ';' && last != '}') {
            if (last != ')' && !(other && le - s == 4) && !(w == 2 && !memcmp(s, "do", 2) && le - s == 2)) return NULL;
            head = 1; sw = w == 6 && !memcmp(s, "switch", 6); continue;
        }
        whole = last == ';' || last == '}' || (last == ':' && (once_starts(s, le, "case ") || once_starts(s, le, "default")));
    }
    return NULL;
}
// The text b[0, *n) with such rows read once, in malloc'd memory (*n its length), or NULL when it has none. *rows: how many got a value of their own
static inline char *row_once_source(const char *b, size_t *n, int *rows) {
    const char *e = b + *n; once_name buf[ONCE_BUFS]; *rows = 0;
    once_state o = { .b = b, .buf = buf, .nbuf = once_buffers(b, e, buf) };
    if (!o.nbuf) return NULL;
    size_t grow = 0; char *r = NULL;
    for (const char *p = b; p < e && !o.oom && (p = memmem(p, (size_t)(e - p), "\n{\n", 3)); ) {
        p += 3; const char *end = once_body(&o, p, e);
        if (!end) continue;
        p = end;
        for (int i = 0; i < o.nro && !o.oom; i++) {
            once_row *w = &o.ro[i]; if (w->uses < 2) { w->uses = 0; continue; }
            while (o.bl[w->block].sw) w->block = o.bl[w->block].parent;
            const once_use *u = &o.us[w->first]; size_t at = u->stmt;
            for (int k = u->block; k != w->block; k = o.bl[k].parent) at = o.bl[k].before;
            if (!once_room((void **)&o.ed, &o.ced, o.ned, sizeof *o.ed)) { o.oom = 1; break; }
            const char *s = b + at; while (s < e && *s == ' ') s++;
            o.ed[o.ned++] = (once_edit){ at, (size_t)(s - b) - at, i, 1 }; grow += (size_t)(s - b) - at + 2 * w->nlen + 96; ++*rows;
        }
        for (int i = 0; i < o.nus && !o.oom; i++) {
            if (!o.ro[o.us[i].row].uses) continue;
            if (!once_room((void **)&o.ed, &o.ced, o.ned, sizeof *o.ed)) { o.oom = 1; break; }
            o.ed[o.ned++] = (once_edit){ o.us[i].at, o.us[i].len, o.us[i].row, 0 }; grow += 24;
        }
    }
    if (!o.oom && *rows && (r = malloc(*n + grow + 1))) {
        // Within one function the values are told apart by their number, and the same number in another function is another value: the row's own text is still in b
        qsort(o.ed, (size_t)o.ned, sizeof *o.ed, once_edit_cmp);
        size_t at = 0, from = 0;
        for (int i = 0; i < o.ned; i++) {
            const once_edit *d = &o.ed[i]; memcpy(r + at, b + from, d->at - from); at += d->at - from; from = d->at;
            if (!d->put) { at += (size_t)sprintf(r + at, "dm_row%d", d->row); from += d->len; continue; }
            int k = i; while (o.ed[k].put || o.ed[k].row != d->row) k++;   // its first use, always behind its declaration
            at += (size_t)sprintf(r + at, "%.*sconst float4 dm_row%d = %.*s;\n", (int)d->len, b + d->at, d->row, (int)o.ed[k].len, b + o.ed[k].at);
        }
        memcpy(r + at, b + from, *n - from); at += *n - from; r[at] = 0; *n = at;
    }
    free(o.bl); free(o.us); free(o.ro); free(o.ed);
    if (!r) *rows = 0;
    return r;
}
