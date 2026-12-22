// Capstone's arm64 instructions as Python objects made in C. Its own binding copies each of them through ctypes, which took four fifths of the code rewriter's time (43 us an instruction, of
// which the library itself needs 2). nxcapstone.py puts disasm and disasm_lite below in place of the binding's; every attribute reads the same bytes as there.
//
// An extension module of the stable ABI (Python 3.11 and later). It links to nothing: nxcapstone.py hands it the addresses of the functions in the library the binding has loaded, and refuses
// it when the structures below differ from the binding's.
#define PY_SSIZE_T_CLEAN
#define Py_LIMITED_API 0x030b0000
#include <Python.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

// capstone/arm64.h and capstone.h, version 5
typedef struct { uint32_t base, index; int32_t disp; } mem_t;
typedef struct {
    int32_t vector_index, vas;
    uint32_t shift_type, shift_value, ext, type, svcr;
    union { uint32_t reg; int64_t imm; double fp; mem_t mem; int32_t i32; } v;
    uint8_t access;
} op_t;
typedef struct { uint32_t cc; bool update_flags, writeback, post_index; uint8_t op_count; op_t operands[8]; } arm64_t;
typedef struct {
    uint16_t regs_read[20]; uint8_t regs_read_count;
    uint16_t regs_write[20]; uint8_t regs_write_count;
    uint8_t groups[8], groups_count;
    bool writeback;
    arm64_t arm64;   // in the library a union of all architectures, so its cs_detail is longer than this
} detail_t;
typedef struct { uint32_t id; uint64_t address; uint16_t size; uint8_t bytes[24]; char mnemonic[32], op_str[160]; detail_t *detail; } insn_t;

enum { ERR_DETAIL = 7, ERR_SKIPDATA = 11 };
static size_t (*cs_disasm)(size_t, const uint8_t *, size_t, uint64_t, size_t, insn_t **);
static void (*cs_free)(insn_t *, size_t);
static int (*cs_errno)(size_t);
static int (*cs_regs_access)(size_t, const insn_t *, uint16_t *, uint8_t *, uint16_t *, uint8_t *);
static const char *(*cs_reg_name)(size_t, unsigned);
static PyObject *cs_error, *insn_type, *iter_type, *op_type, *mem_type, *shift_type;
static PyObject *reg_names[1024];

static PyObject *fail(int code) {
    PyObject *n = PyLong_FromLong(code), *e = n ? PyObject_CallFunctionObjArgs(cs_error, n, NULL) : NULL;
    if (e) PyErr_SetObject(cs_error, e);
    Py_XDECREF(n); Py_XDECREF(e);
    return NULL;
}

static void *make(PyObject *type) { return ((allocfunc)PyType_GetSlot((PyTypeObject *)type, Py_tp_alloc))((PyTypeObject *)type, 0); }
static void done(PyObject *o) { PyTypeObject *t = Py_TYPE(o); ((freefunc)PyType_GetSlot(t, Py_tp_free))(o); Py_DECREF(t); }

// ---- An operand, with its memory reference and its shift
typedef struct { PyObject_HEAD op_t o; } Op;
typedef struct { PyObject_HEAD mem_t m; } Mem;
typedef struct { PyObject_HEAD uint32_t type, value; } Shift;

static PyObject *small(PyObject *s, void *at) {   // at: the field's offset, and above it its kind
    const size_t a = (size_t)at; const char *p = (const char *)s + (a & 0xffff);
    switch (a >> 16) {
        case 0: { uint32_t v; memcpy(&v, p, 4); return PyLong_FromUnsignedLong(v); }
        case 1: { int32_t v; memcpy(&v, p, 4); return PyLong_FromLong(v); }
        case 2: { int64_t v; memcpy(&v, p, 8); return PyLong_FromLongLong(v); }
        case 3: { double v; memcpy(&v, p, 8); return PyFloat_FromDouble(v); }
        default: return PyLong_FromLong(*(const uint8_t *)p);
    }
}
#define F(name, type, field, kind) {name, small, NULL, NULL, (void *)(offsetof(type, field) | (size_t)(kind) << 16)}
static PyObject *op_mem(PyObject *s, void *u) { (void)u; Mem *m = make(mem_type); if (m) m->m = ((Op *)s)->o.v.mem; return (PyObject *)m; }
static PyObject *op_shift(PyObject *s, void *u) { (void)u; Shift *x = make(shift_type); if (x) { x->type = ((Op *)s)->o.shift_type; x->value = ((Op *)s)->o.shift_value; } return (PyObject *)x; }
static PyObject *op_value(PyObject *s, void *u) { (void)u; Py_INCREF(s); return s; }   // the union's fields are read from the operand itself
static PyGetSetDef op_get[] = {
    F("type", Op, o.type, 0), F("reg", Op, o.v.reg, 0), F("imm", Op, o.v.imm, 2), F("fp", Op, o.v.fp, 3), {"mem", op_mem, NULL, NULL, NULL}, {"shift", op_shift, NULL, NULL, NULL},
    F("ext", Op, o.ext, 0), F("vas", Op, o.vas, 1), F("vector_index", Op, o.vector_index, 1), F("svcr", Op, o.svcr, 0), F("access", Op, o.access, 4), F("sys", Op, o.v.reg, 0),
    F("pstate", Op, o.v.i32, 1), F("prefetch", Op, o.v.i32, 1), F("barrier", Op, o.v.i32, 1), {"value", op_value, NULL, NULL, NULL}, {0}};
static PyGetSetDef mem_get[] = {F("base", Mem, m.base, 0), F("index", Mem, m.index, 0), F("disp", Mem, m.disp, 1), {0}};
static PyGetSetDef shift_get[] = {F("type", Shift, type, 0), F("value", Shift, value, 0), {0}};

// ---- An instruction
typedef struct { PyObject_HEAD PyObject *md, *operands; size_t csh; insn_t i; } Insn;   // i.detail: a copy of its own, or NULL without details

static PyObject *insn_new(PyObject *md, size_t csh, const insn_t *from, int detail) {
    Insn *n = make(insn_type);
    if (!n) return NULL;
    n->i = *from; n->i.detail = NULL; n->csh = csh;
    Py_INCREF(md); n->md = md;
    if (detail && from->id && from->detail) {
        if (!(n->i.detail = PyMem_Malloc(sizeof(detail_t)))) { Py_DECREF(n); return PyErr_NoMemory(); }
        memcpy(n->i.detail, from->detail, sizeof(detail_t));
    }
    return (PyObject *)n;
}
static void insn_free(PyObject *s) { Insn *n = (Insn *)s; Py_XDECREF(n->operands); Py_XDECREF(n->md); PyMem_Free(n->i.detail); done(s); }

#define SELF Insn *n = (Insn *)s; (void)u
#define DETAIL if (!n->i.id) return fail(ERR_SKIPDATA); if (!n->i.detail) return fail(ERR_DETAIL)
static PyObject *insn_id(PyObject *s, void *u) { SELF; return PyLong_FromUnsignedLong(n->i.id); }
static PyObject *insn_address(PyObject *s, void *u) { SELF; return PyLong_FromUnsignedLongLong(n->i.address); }
static PyObject *insn_size(PyObject *s, void *u) { SELF; return PyLong_FromLong(n->i.size); }
static PyObject *insn_bytes(PyObject *s, void *u) { SELF; return PyByteArray_FromStringAndSize((const char *)n->i.bytes, n->i.size); }
static PyObject *insn_mnemonic(PyObject *s, void *u) { SELF; return PyUnicode_FromString(n->i.mnemonic); }
static PyObject *insn_op_str(PyObject *s, void *u) { SELF; return PyUnicode_FromString(n->i.op_str); }
static PyObject *insn_cc(PyObject *s, void *u) { SELF; DETAIL; return PyLong_FromUnsignedLong(n->i.detail->arm64.cc); }
static PyObject *insn_flags(PyObject *s, void *u) { SELF; DETAIL; return PyBool_FromLong(n->i.detail->arm64.update_flags); }
static PyObject *insn_writeback(PyObject *s, void *u) { SELF; DETAIL; return PyBool_FromLong(n->i.detail->arm64.writeback); }
static PyObject *insn_post(PyObject *s, void *u) { SELF; DETAIL; return PyBool_FromLong(n->i.detail->arm64.post_index); }
static PyObject *numbers(const uint16_t *v, const uint8_t *b, int count) {
    PyObject *l = PyList_New(count);
    for (int i = 0; l && i < count; i++) {
        PyObject *x = PyLong_FromLong(v ? v[i] : b[i]);
        if (!x) { Py_DECREF(l); return NULL; }
        PyList_SetItem(l, i, x);
    }
    return l;
}
static PyObject *insn_read(PyObject *s, void *u) { SELF; DETAIL; return numbers(n->i.detail->regs_read, NULL, n->i.detail->regs_read_count); }
static PyObject *insn_write(PyObject *s, void *u) { SELF; DETAIL; return numbers(n->i.detail->regs_write, NULL, n->i.detail->regs_write_count); }
static PyObject *insn_groups(PyObject *s, void *u) { SELF; DETAIL; return numbers(NULL, n->i.detail->groups, n->i.detail->groups_count); }
static PyObject *insn_operands(PyObject *s, void *u) {   // one list for the instruction's life, as in the binding
    SELF; DETAIL;
    if (!n->operands) {
        const arm64_t *a = &n->i.detail->arm64;
        PyObject *l = PyList_New(a->op_count);
        for (int i = 0; l && i < a->op_count; i++) {
            Op *o = make(op_type);
            if (!o) { Py_DECREF(l); return NULL; }
            o->o = a->operands[i]; PyList_SetItem(l, i, (PyObject *)o);
        }
        if (!(n->operands = l)) return NULL;
    }
    Py_INCREF(n->operands); return n->operands;
}
static PyObject *insn_reg_name(PyObject *s, PyObject *args) {
    unsigned id; PyObject *other = Py_None;
    if (!PyArg_ParseTuple(args, "I|O", &id, &other)) return NULL;
    if (id < 1024 && reg_names[id]) { Py_INCREF(reg_names[id]); return reg_names[id]; }
    const char *t = cs_reg_name(((Insn *)s)->csh, id);
    if (!t) { Py_INCREF(other); return other; }
    PyObject *r = PyUnicode_InternFromString(t);
    if (r && id < 1024) { Py_INCREF(r); reg_names[id] = r; }
    return r;
}
static PyObject *insn_regs_access(PyObject *s, PyObject *u) {
    SELF;
    uint16_t r[64], w[64]; uint8_t nr = 0, nw = 0;
    if (!n->i.id) return fail(ERR_SKIPDATA);
    if (!n->i.detail) return fail(ERR_DETAIL);
    const int e = cs_regs_access(n->csh, &n->i, r, &nr, w, &nw);
    if (e) return fail(e);
    PyObject *a = numbers(r, NULL, nr), *b = a ? numbers(w, NULL, nw) : NULL, *t = b ? PyTuple_Pack(2, a, b) : NULL;
    Py_XDECREF(a); Py_XDECREF(b);
    return t;
}
static PyObject *insn_group(PyObject *s, PyObject *arg) {
    PyObject *u = NULL; SELF; DETAIL;
    const long g = PyLong_AsLong(arg);
    if (g == -1 && PyErr_Occurred()) return NULL;
    for (int i = 0; i < n->i.detail->groups_count; i++) if (n->i.detail->groups[i] == g) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}
static PyObject *insn_repr(PyObject *s) { Insn *n = (Insn *)s; return PyUnicode_FromFormat("<CsInsn 0x%llx: %s %s>", (unsigned long long)n->i.address, n->i.mnemonic, n->i.op_str); }
static PyGetSetDef insn_get[] = {
    {"id", insn_id, NULL, NULL, NULL}, {"address", insn_address, NULL, NULL, NULL}, {"size", insn_size, NULL, NULL, NULL}, {"bytes", insn_bytes, NULL, NULL, NULL},
    {"mnemonic", insn_mnemonic, NULL, NULL, NULL}, {"op_str", insn_op_str, NULL, NULL, NULL}, {"cc", insn_cc, NULL, NULL, NULL}, {"update_flags", insn_flags, NULL, NULL, NULL},
    {"writeback", insn_writeback, NULL, NULL, NULL}, {"post_index", insn_post, NULL, NULL, NULL}, {"regs_read", insn_read, NULL, NULL, NULL}, {"regs_write", insn_write, NULL, NULL, NULL},
    {"groups", insn_groups, NULL, NULL, NULL}, {"operands", insn_operands, NULL, NULL, NULL}, {0}};
static PyMethodDef insn_methods[] = {{"reg_name", insn_reg_name, METH_VARARGS, NULL}, {"regs_access", insn_regs_access, METH_NOARGS, NULL}, {"group", insn_group, METH_O, NULL}, {0}};

// ---- What disasm and disasm_lite return. As with the binding's generators the code is read at the first step, but it is decoded in portions: the library keeps some 2 KB for each instruction
// it has not been asked to free, and a whole module at once spends its time on that memory
enum { PORTION = 32 };   // up to here the library takes room for exactly as many as are asked for
typedef struct { PyObject_HEAD PyObject *md, *code; size_t csh, count, found, at, pos; uint64_t offset; insn_t *all; int detail, lite, last; } Iter;   // count: 0 for all; pos: bytes decoded

static void iter_end(Iter *t) {
    if (t->all) cs_free(t->all, t->found);
    t->all = NULL; t->found = t->at = 0;
    Py_CLEAR(t->code);
}
static void iter_free(PyObject *s) { Iter *t = (Iter *)s; iter_end(t); Py_XDECREF(t->md); done(s); }
static PyObject *iter_self(PyObject *s) { Py_INCREF(s); return s; }
static PyObject *iter_next(PyObject *s) {
    Iter *t = (Iter *)s;
    if (t->code && t->at >= t->found) {
        if (t->last) { iter_end(t); return NULL; }
        if (!PyBytes_CheckExact(t->code)) {   // its own copy of what may change between two steps
            PyObject *b = PyBytes_FromObject(t->code);
            if (!b) return NULL;
            Py_DECREF(t->code); t->code = b;
        }
        char *b; Py_ssize_t len;
        if (PyBytes_AsStringAndSize(t->code, &b, &len)) return NULL;
        const size_t left = (size_t)len - t->pos; const int first = !t->pos;
        size_t want = left / 4 ? left / 4 : 1;
        if (want > PORTION) want = PORTION;
        if (t->count && want > t->count) want = t->count;
        if (t->all) cs_free(t->all, t->found);
        t->all = NULL; t->at = 0;
        t->found = left || first ? cs_disasm(t->csh, (const uint8_t *)b + t->pos, left, t->offset + t->pos, want, &t->all) : 0;
        if (!t->found) { t->all = NULL; iter_end(t); const int e = first ? cs_errno(t->csh) : 0; return e ? fail(e) : NULL; }
        t->pos += t->found * 4;
        t->last = t->found < want || (t->count && !(t->count -= t->found));
    }
    if (t->at >= t->found) return NULL;
    const insn_t *i = &t->all[t->at++];
    return t->lite ? Py_BuildValue("(KIss)", (unsigned long long)i->address, (unsigned)i->size, i->mnemonic, i->op_str) : insn_new(t->md, t->csh, i, t->detail);
}
static PyObject *m_disasm(PyObject *m, PyObject *args) {   // (md, its handle, details, lite, code, offset, count)
    (void)m;
    PyObject *md, *code; unsigned long long csh, offset, count; int detail, lite;
    if (!PyArg_ParseTuple(args, "OKppOKK", &md, &csh, &detail, &lite, &code, &offset, &count)) return NULL;
    Iter *t = make(iter_type);
    if (!t) return NULL;
    Py_INCREF(md); Py_INCREF(code);
    t->md = md; t->code = code; t->csh = (size_t)csh; t->offset = offset; t->count = (size_t)count; t->detail = detail; t->lite = lite;
    return (PyObject *)t;
}

// (code, offset, number): the addresses of the words with that number in one of the places of a register (bits 0, 5, 10, 16). An instruction can name x18 or w18 only when it is among them
static PyObject *m_with_register(PyObject *m, PyObject *args) {
    (void)m;
    Py_buffer b; unsigned long long offset; unsigned r;
    if (!PyArg_ParseTuple(args, "y*KI", &b, &offset, &r)) return NULL;
    PyObject *l = PyList_New(0);
    for (Py_ssize_t i = 0; l && i + 4 <= b.len; i += 4) {
        uint32_t w; memcpy(&w, (const char *)b.buf + i, 4);
        if ((w & 0x7C000000) == 0x14000000 || w >> 24 == 0x54) continue;   // b, bl and b.cond name no register; cbz, tbz, adr, adrp and mov of a constant one, in the lowest bits
        if ((w & 0x7C000000) == 0x34000000 || (w & 0x1F000000) == 0x10000000 || (w & 0x1F800000) == 0x12800000) { if ((w & 31) != r) continue; }
        else if ((w & 31) != r && (w >> 5 & 31) != r && (w >> 10 & 31) != r && (w >> 16 & 31) != r) continue;
        PyObject *a = PyLong_FromUnsignedLongLong(offset + (unsigned long long)i);
        if (!a || PyList_Append(l, a)) Py_CLEAR(l);
        Py_XDECREF(a);
    }
    PyBuffer_Release(&b);
    return l;
}

// ---- Whole-module looks for dm/tools/nso_code.py, which has each of them in Python as well
static int32_t branch(uint32_t w, int *is) {   // a direct branch's distance in words
    const uint32_t t = w >> 24; *is = 1;
    if ((t == 0x54 && !(w & 0x10)) || (t & 0x7E) == 0x34) return (int32_t)(w << 8) >> 13;   // b.cond, cbz / cbnz
    if ((t & 0x7E) == 0x36) return (int32_t)(w << 13) >> 18;                                 // tbz / tbnz
    if ((t & 0x7C) == 0x14) return (int32_t)(w << 6) >> 6;                                   // b, bl
    *is = 0; return 0;
}

// (code, offset, starts, ends, outside): [(k, at, target)] of the direct branches into the ranges, which are given as sorted uint64s; outside: only those from outside the range they reach
static PyObject *m_branches(PyObject *m, PyObject *args) {
    (void)m;
    Py_buffer b, s, e; unsigned long long offset; int outside;
    if (!PyArg_ParseTuple(args, "y*Ky*y*p", &b, &offset, &s, &e, &outside)) return NULL;
    PyObject *l = PyList_New(0); const uint64_t *lo = s.buf, *hi = e.buf; const size_t n = (size_t)s.len / 8;
    for (Py_ssize_t i = 0; l && n && i + 4 <= b.len; i += 4) {
        uint32_t w; int is; memcpy(&w, (const char *)b.buf + i, 4);
        const int64_t d = branch(w, &is), at = (int64_t)offset + i, to = at + 4 * d;
        if (!is || to < (int64_t)lo[0] || to >= (int64_t)hi[n - 1]) continue;
        size_t x = 0, y = n;
        while (y - x > 1) { const size_t z = (x + y) / 2; if ((int64_t)lo[z] <= to) x = z; else y = z; }
        if (to >= (int64_t)hi[x] || (outside && at >= (int64_t)lo[x] && at < (int64_t)hi[x])) continue;
        PyObject *t = Py_BuildValue("(nLL)", (Py_ssize_t)x, (long long)at, (long long)to);
        if (!t || PyList_Append(l, t)) Py_CLEAR(l);
        Py_XDECREF(t);
    }
    PyBuffer_Release(&b); PyBuffer_Release(&s); PyBuffer_Release(&e);
    return l;
}

// (code, offset, pairs of uint32 mask and value): the addresses of the words that any of the pairs fits
static PyObject *m_like(PyObject *m, PyObject *args) {
    (void)m;
    Py_buffer b, v; unsigned long long offset;
    if (!PyArg_ParseTuple(args, "y*Ky*", &b, &offset, &v)) return NULL;
    PyObject *l = PyList_New(0); const uint32_t *pair = v.buf; const size_t n = (size_t)v.len / 8; uint8_t tops[256] = {0};
    for (unsigned t = 0; t < 256; t++) for (size_t k = 0; k < n; k++) tops[t] |= (t << 24 & pair[2 * k] & 0xFF000000) == (pair[2 * k + 1] & 0xFF000000);
    for (Py_ssize_t i = 0; l && i + 4 <= b.len; i += 4) {
        uint32_t w; size_t k = 0; memcpy(&w, (const char *)b.buf + i, 4);
        if (!tops[w >> 24]) continue;
        while (k < n && (w & pair[2 * k]) != pair[2 * k + 1]) k++;
        if (k == n) continue;
        PyObject *a = PyLong_FromUnsignedLongLong(offset + (unsigned long long)i);
        if (!a || PyList_Append(l, a)) Py_CLEAR(l);
        Py_XDECREF(a);
    }
    PyBuffer_Release(&b); PyBuffer_Release(&v);
    return l;
}

// (code, near): the word numbers right after a ret, br or b that no conditional branch, and no b of up to near bytes, crosses (patch_nso.py, pieces)
static PyObject *m_cuts(PyObject *m, PyObject *args) {
    (void)m;
    Py_buffer b; long long near;
    if (!PyArg_ParseTuple(args, "y*L", &b, &near)) return NULL;
    const Py_ssize_t n = b.len / 4; const char *p = b.buf;
    int32_t *cross = PyMem_Calloc((size_t)n + 2, 4);
    if (!cross) { PyBuffer_Release(&b); return PyErr_NoMemory(); }
    for (Py_ssize_t i = 0; i < n; i++) {
        uint32_t w; int is; memcpy(&w, p + 4 * i, 4);
        const int64_t d = branch(w, &is), to = i + d;
        if (!is || ((w >> 24 & 0x7C) == 0x14 && (w >> 31 || 4 * (d < 0 ? -d : d) > near))) continue;
        int64_t lo = to < i ? to : i, hi = to < i ? i : to;
        if (lo < -1) lo = -1;
        if (hi > n) hi = n;
        if (lo > n) lo = n;
        cross[lo + 1]++; cross[hi + 1]--;
    }
    PyObject *l = PyList_New(0); int64_t c = n ? cross[0] : 0;
    for (Py_ssize_t k = 1; l && k < n; k++) {
        uint32_t w; memcpy(&w, p + 4 * (k - 1), 4); c += cross[k];
        if (c || ((w & 0xFFFFFC1F) != 0xD65F0000 && (w & 0xFFFFFC1F) != 0xD61F0000 && w >> 26 != 5)) continue;
        PyObject *a = PyLong_FromSsize_t(k);
        if (!a || PyList_Append(l, a)) Py_CLEAR(l);
        Py_XDECREF(a);
    }
    PyMem_Free(cross); PyBuffer_Release(&b);
    return l;
}

static int plain(uint32_t w) {   // decodes whatever its other bits are: b, bl, b.cond, cbz, tbz; adr, adrp; add, sub of a constant; ldr, str of x, w and b registers at a constant offset
    const uint32_t t = w >> 24;
    return (t & 0x7C) == 0x14 || (t & 0x7C) == 0x34 || (t == 0x54 && !(w & 0x10)) || (t & 0x1F) == 0x10 || ((t & 0x1F) == 0x11 && !(w & 0x800000)) || ((t == 0xF9 || t == 0xB9 || t == 0x39) && !(w & 0x800000));
}
// (the disassembler's handle, code, offset): how many words the library does not decode
static PyObject *m_undecodable(PyObject *m, PyObject *args) {
    (void)m;
    Py_buffer b; unsigned long long csh, offset; Py_ssize_t bad = 0;
    if (!PyArg_ParseTuple(args, "Ky*K", &csh, &b, &offset)) return NULL;
    enum { KEPT = 1 << 16 };   // words already asked about, with the answer in a byte beside them
    uint32_t *word = PyMem_Calloc(KEPT, 4); uint8_t *known = PyMem_Calloc(KEPT, 1);
    if (word && known) for (Py_ssize_t i = 0; i + 4 <= b.len; i += 4) {
        const uint8_t *p = (const uint8_t *)b.buf + i; uint32_t w; memcpy(&w, p, 4);
        if (plain(w)) continue;
        const uint32_t h = w * 2654435761u >> 16;
        if (!known[h] || word[h] != w) {
            insn_t *one = NULL; const size_t n = cs_disasm((size_t)csh, p, 4, offset + (unsigned long long)i, 1, &one);
            if (n) cs_free(one, n);
            word[h] = w; known[h] = n ? 1 : 2;
        }
        bad += known[h] == 2;
    }
    const int ok = word && known;
    PyMem_Free(word); PyMem_Free(known); PyBuffer_Release(&b);
    return ok ? PyLong_FromSsize_t(bad) : PyErr_NoMemory();
}

#define SPEC(var, label, type, ...) static PyType_Slot var##_slots[] = {__VA_ARGS__, {0, NULL}}; static PyType_Spec var = {label, sizeof(type), 0, Py_TPFLAGS_DEFAULT, var##_slots}
SPEC(op_spec, "nxcs.Op", Op, {Py_tp_getset, op_get}, {Py_tp_dealloc, (void *)done});
SPEC(mem_spec, "nxcs.Mem", Mem, {Py_tp_getset, mem_get}, {Py_tp_dealloc, (void *)done});
SPEC(shift_spec, "nxcs.Shift", Shift, {Py_tp_getset, shift_get}, {Py_tp_dealloc, (void *)done});
SPEC(insn_spec, "nxcs.Insn", Insn, {Py_tp_getset, insn_get}, {Py_tp_methods, insn_methods}, {Py_tp_dealloc, (void *)insn_free}, {Py_tp_repr, (void *)insn_repr});
SPEC(iter_spec, "nxcs.Iter", Iter, {Py_tp_iter, (void *)iter_self}, {Py_tp_iternext, (void *)iter_next}, {Py_tp_dealloc, (void *)iter_free});

static PyObject *m_layout(PyObject *m, PyObject *u) {   // the structures as they are here, for nxcapstone.py to compare
    (void)m; (void)u;
    return Py_BuildValue("(nnnnnnnn)", (Py_ssize_t)sizeof(insn_t), (Py_ssize_t)offsetof(insn_t, op_str), (Py_ssize_t)offsetof(insn_t, detail), (Py_ssize_t)offsetof(detail_t, arm64),
                         (Py_ssize_t)sizeof(arm64_t), (Py_ssize_t)sizeof(op_t), (Py_ssize_t)offsetof(op_t, v), (Py_ssize_t)offsetof(op_t, access));
}
static PyObject *m_setup(PyObject *m, PyObject *args) {   // the addresses of cs_disasm, cs_free, cs_errno, cs_regs_access and cs_reg_name, and CsError
    (void)m;
    unsigned long long a[5]; PyObject *e;
    if (!PyArg_ParseTuple(args, "KKKKKO", &a[0], &a[1], &a[2], &a[3], &a[4], &e)) return NULL;
    memcpy(&cs_disasm, &a[0], sizeof cs_disasm); memcpy(&cs_free, &a[1], sizeof cs_free); memcpy(&cs_errno, &a[2], sizeof cs_errno);
    memcpy(&cs_regs_access, &a[3], sizeof cs_regs_access); memcpy(&cs_reg_name, &a[4], sizeof cs_reg_name);
    Py_INCREF(e); Py_XDECREF(cs_error); cs_error = e;
    Py_RETURN_NONE;
}
static PyMethodDef methods[] = {{"disasm", m_disasm, METH_VARARGS, NULL}, {"with_register", m_with_register, METH_VARARGS, NULL}, {"like", m_like, METH_VARARGS, NULL}, {"branches", m_branches, METH_VARARGS, NULL}, {"cuts", m_cuts, METH_VARARGS, NULL},
                                {"undecodable", m_undecodable, METH_VARARGS, NULL}, {"layout", m_layout, METH_NOARGS, NULL}, {"setup", m_setup, METH_VARARGS, NULL}, {0}};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "nxcs", NULL, -1, methods, NULL, NULL, NULL, NULL};

PyMODINIT_FUNC PyInit_nxcs(void) {
    struct { PyObject **at; PyType_Spec *spec; } types[] = {{&op_type, &op_spec}, {&mem_type, &mem_spec}, {&shift_type, &shift_spec}, {&insn_type, &insn_spec}, {&iter_type, &iter_spec}};
    for (size_t i = 0; i < sizeof types / sizeof *types; i++) if (!*types[i].at && !(*types[i].at = PyType_FromSpec(types[i].spec))) return NULL;
    return PyModule_Create(&module);
}
