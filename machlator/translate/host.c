// Python inside this process, for nxnative's own tools: the code rewriter in NxNative's window and the shader translator in the engine.
// Machlator starts no second process, so there is no python3 to call.
//
// Everything runs on one thread of its own. A call from another thread hands its work over and waits: the engine calls from a game's thread, whose stack is far too small for this,
// and Python and the .NET translator keep state per thread.
//
// Only functions of Python's stable interface are used, declared here: 3.14's PyInitConfig (PEP 741) needs no structure of a particular build.
#include <dlfcn.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct _object PyObject;
typedef struct PyInitConfig PyInitConfig;
extern PyInitConfig *PyInitConfig_Create(void);
extern void PyInitConfig_Free(PyInitConfig *);
extern int PyInitConfig_SetInt(PyInitConfig *, const char *, int64_t), PyInitConfig_SetStr(PyInitConfig *, const char *, const char *);
extern int PyInitConfig_SetStrList(PyInitConfig *, const char *, size_t, char *const *), PyInitConfig_GetError(PyInitConfig *, const char **);
extern int Py_InitializeFromInitConfig(PyInitConfig *);
extern PyObject *PyImport_ImportModule(const char *), *PyObject_GetAttrString(PyObject *, const char *), *PyObject_CallObject(PyObject *, PyObject *);
extern PyObject *PyTuple_New(ssize_t), *PyTuple_GetItem(PyObject *, ssize_t), *PyUnicode_DecodeUTF8(const char *, ssize_t, const char *), *PyLong_FromUnsignedLongLong(unsigned long long);
extern int PyTuple_SetItem(PyObject *, ssize_t, PyObject *);
extern long PyLong_AsLong(PyObject *);
extern const char *PyUnicode_AsUTF8AndSize(PyObject *, ssize_t *);
extern void Py_DecRef(PyObject *), PyErr_Print(void);

#define EXPORT __attribute__((visibility("default")))
#ifdef __APPLE__
#define VERSION "python3.14"
#endif

typedef struct { int kind; const char *s[6]; void *progress; char *out; int size, result; } call_t;   // kind 1: prepare, 2: a shader
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER, g_turn = PTHREAD_MUTEX_INITIALIZER;   // g_turn: one caller at a time
static pthread_cond_t g_wake = PTHREAD_COND_INITIALIZER, g_done = PTHREAD_COND_INITIALIZER;
static call_t *g_call;
static int g_started;   // 1: the thread is there, -1: it cannot be
static PyObject *g_main;

// The folders: <this library's>/../Resources/translate/{python,src}; NX_TRANSLATE names another place for the last part's parent (the tests)
static int python_start(char *lib, size_t size) {
    Dl_info i;
    if (!dladdr((void *)(uintptr_t)python_start, &i) || !i.dli_fname) return -1;
    snprintf(lib, size, "%s", i.dli_fname);
    char *slash = strrchr(lib, '/');
    if (!slash) return -1;
    *slash = 0;
    char base[PATH_MAX], src[PATH_MAX + 64], path[4][PATH_MAX + 128];
    const char *other = getenv("NX_TRANSLATE");
    if (other && *other) snprintf(base, sizeof base, "%s", other);
    else snprintf(base, sizeof base, "%s/../Resources/translate", lib);
    snprintf(src, sizeof src, "%s/src", base);
    setenv("NX_SOURCES", src, 1);
    snprintf(path[0], sizeof path[0], "%s/machlator/translate", src);
    snprintf(path[1], sizeof path[1], "%s/python/lib/python3.14", base);
    snprintf(path[2], sizeof path[2], "%s/python/lib/python3.14/lib-dynload", base);
    snprintf(path[3], sizeof path[3], "%s/python/packages", base);
    char *paths[4] = {path[0], path[1], path[2], path[3]};
    const char *home = getenv("HOME");
    char cache[PATH_MAX];
    snprintf(cache, sizeof cache, "%s/Library/Caches/nxnative-python", home ? home : "/tmp");
    // Extension modules look Python's functions up among the global symbols, and this library may have been opened privately
    if (dladdr((void *)(uintptr_t)Py_DecRef, &i) && i.dli_fname) dlopen(i.dli_fname, RTLD_NOW | RTLD_GLOBAL);
    PyInitConfig *c = PyInitConfig_Create();
    if (!c) return -1;
    // Its own files only: no environment, no site-packages, no signal handlers. UTF-8 whatever the locale says: the tools' tables are in it
    int bad = PyInitConfig_SetInt(c, "isolated", 1) || PyInitConfig_SetInt(c, "utf8_mode", 1) || PyInitConfig_SetInt(c, "site_import", 0) || PyInitConfig_SetInt(c, "install_signal_handlers", 0) ||
              PyInitConfig_SetInt(c, "write_bytecode", 1) || PyInitConfig_SetInt(c, "buffered_stdio", 0) || PyInitConfig_SetStr(c, "pycache_prefix", cache) ||
              PyInitConfig_SetInt(c, "module_search_paths_set", 1) || PyInitConfig_SetStrList(c, "module_search_paths", 4, paths) || Py_InitializeFromInitConfig(c);
    if (bad) { const char *e = NULL; PyInitConfig_GetError(c, &e); fprintf(stderr, "[RED] Python: %s\n", e ? e : "it does not start"); }
    PyInitConfig_Free(c);
    if (bad) return -1;
    g_main = PyImport_ImportModule("nxmain");
    if (!g_main) PyErr_Print();
    return g_main ? 0 : -1;
}

static void text_out(call_t *c, const char *s) { if (c->out && c->size > 0) snprintf(c->out, (size_t)c->size, "%s", s); }

static PyObject *string(const char *s) { return PyUnicode_DecodeUTF8(s ? s : "", (ssize_t)strlen(s ? s : ""), "replace"); }

static void serve(call_t *c, const char *lib) {
    c->result = -1;
    if (!g_main) { text_out(c, "Python does not start"); return; }
    PyObject *f = PyObject_GetAttrString(g_main, c->kind == 1 ? "prepare" : "shader"), *args = PyTuple_New(c->kind == 1 ? 2 : 6), *r = NULL;
    if (f && args) {
        if (c->kind == 1) {
            PyTuple_SetItem(args, 0, string(c->s[0]));
            PyTuple_SetItem(args, 1, PyLong_FromUnsignedLongLong((unsigned long long)(uintptr_t)c->progress));
        } else {
            PyTuple_SetItem(args, 0, string(lib));
            for (int i = 0; i < 5; i++) PyTuple_SetItem(args, i + 1, string(c->s[i]));
        }
        r = PyObject_CallObject(f, args);
    }
    if (!r) { PyErr_Print(); text_out(c, "the translator stopped"); }
    else if (c->kind == 1) {
        PyObject *code = PyTuple_GetItem(r, 0), *text = PyTuple_GetItem(r, 1);   // borrowed
        const char *s = text ? PyUnicode_AsUTF8AndSize(text, NULL) : NULL;
        if (code && s) { c->result = (int)PyLong_AsLong(code); text_out(c, s); } else PyErr_Print();
    } else c->result = (int)PyLong_AsLong(r);
    if (r) Py_DecRef(r);
    if (args) Py_DecRef(args);
    if (f) Py_DecRef(f);
}

static void *worker(void *arg) {
    (void)arg;
    static char lib[PATH_MAX];
    if (python_start(lib, sizeof lib)) g_main = NULL;
    pthread_mutex_lock(&g_lock);
    for (;;) {
        while (!g_call) pthread_cond_wait(&g_wake, &g_lock);
        call_t *c = g_call;
        pthread_mutex_unlock(&g_lock);
        serve(c, lib);
        pthread_mutex_lock(&g_lock);
        g_call = NULL;
        pthread_cond_signal(&g_done);
    }
    return NULL;
}

static int hand_over(call_t *c) {
    pthread_mutex_lock(&g_turn);
    pthread_mutex_lock(&g_lock);
    if (!g_started) {
        pthread_attr_t a; pthread_t t;
        pthread_attr_init(&a); pthread_attr_setstacksize(&a, 32 << 20); pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
        g_started = pthread_create(&t, &a, worker, NULL) ? -1 : 1;
        pthread_attr_destroy(&a);
    }
    if (g_started < 0) { c->result = -1; text_out(c, "no thread for the translator"); }
    else {
        g_call = c;
        pthread_cond_signal(&g_wake);
        while (g_call) pthread_cond_wait(&g_done, &g_lock);
    }
    pthread_mutex_unlock(&g_lock);
    pthread_mutex_unlock(&g_turn);
    return c->result;
}

// The unpacking library's signature (main.m nxu_call). args: the game's folder, the launcher's file and the language, a line each
EXPORT int nxt_prepare(const char *args, char *out, int size, void *progress) {
    call_t c = {.kind = 1, .s = {args}, .progress = progress, .out = out, .size = size};
    return hand_over(&c);
}

// One shader for the engine (dm/gfx/nvn/nvn_live.inc): 0 when request/result.json is there
EXPORT int nx_live_translate(const char *profile, const char *cache, const char *chain, const char *request, const char *key) {
    call_t c = {.kind = 2, .s = {profile, cache, chain, request, key}};
    return hand_over(&c);
}
