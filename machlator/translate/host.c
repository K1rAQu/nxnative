// Python inside this process, for nxnative's own tools: the code rewriter in NxNative's window and the shader translator in the engine.
// Machlator starts no second process, so there is no python3 to call.
//
// Everything runs on threads of its own. A call from another thread hands its work over and waits: the engine calls from a game's thread, whose stack is far too small for this,
// and Python and the .NET translator keep state per thread.
//
// The first thread has Python's main interpreter and does whatever comes. While shaders wait and every thread is busy, up to three more are started, each with an interpreter (and its lock)
// of its own, so that they translate at the same time; 30 to 40 MB each. The rewriter's packages (lz4, capstone) run in the main interpreter only.
//
// Python's functions are declared here: 3.14's PyInitConfig (PEP 741) needs no structure of a particular build, and PyInterpreterConfig and PyStatus are as in 3.14's headers.
#include <dlfcn.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct _object PyObject;
typedef struct _ts PyThreadState;
typedef struct { int use_main_obmalloc, allow_fork, allow_exec, allow_threads, allow_daemon_threads, check_multi_interp_extensions, gil; } PyInterpreterConfig;
typedef struct { int type; const char *func, *err_msg; int exitcode; } PyStatus;   // type 0: no error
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
extern PyStatus Py_NewInterpreterFromConfig(PyThreadState **, const PyInterpreterConfig *);
extern PyThreadState *PyEval_SaveThread(void);
extern void PyEval_RestoreThread(PyThreadState *);

#define EXPORT __attribute__((visibility("default")))
#ifdef __APPLE__
#define VERSION "python3.14"
#endif

enum { WORKERS = 4 };
// nxmain.py's functions. The shader (2) has arguments of its own, the others a text and the progress
static const char *const g_names[] = {"", "prepare", "shader", "settings", "nup_scan", "nup_unpack"};
typedef struct call { int kind; const char *s[6]; void *progress; char *out; int size, result, done; struct call *next; } call_t;   // kind: the function's place in g_names
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_wake = PTHREAD_COND_INITIALIZER, g_done = PTHREAD_COND_INITIALIZER;
static call_t *g_calls;   // not taken yet, the oldest first
static int g_waiting, g_idle, g_workers, g_most = WORKERS;   // calls not taken; threads waiting for one; threads started; how many there may be
static int g_ready;   // the main interpreter has started, or cannot
static char g_lib[PATH_MAX];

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
    return 0;
}

static PyObject *nxmain(void) {
    PyObject *m = PyImport_ImportModule("nxmain");
    if (!m) PyErr_Print();
    return m;
}

static void text_out(call_t *c, const char *s) { if (c->out && c->size > 0) snprintf(c->out, (size_t)c->size, "%s", s); }

static PyObject *string(const char *s) { return PyUnicode_DecodeUTF8(s ? s : "", (ssize_t)strlen(s ? s : ""), "replace"); }

static void serve(call_t *c, PyObject *module, int worker) {
    c->result = -1;
    if (!module) { text_out(c, "Python does not start"); return; }
    PyObject *f = PyObject_GetAttrString(module, g_names[c->kind]), *args = PyTuple_New(c->kind == 2 ? 7 : 2), *r = NULL;
    if (f && args) {
        if (c->kind != 2) {
            PyTuple_SetItem(args, 0, string(c->s[0]));
            PyTuple_SetItem(args, 1, PyLong_FromUnsignedLongLong((unsigned long long)(uintptr_t)c->progress));
        } else {
            PyTuple_SetItem(args, 0, string(g_lib));
            for (int i = 0; i < 5; i++) PyTuple_SetItem(args, i + 1, string(c->s[i]));
            PyTuple_SetItem(args, 6, PyLong_FromUnsignedLongLong((unsigned long long)worker));
        }
        r = PyObject_CallObject(f, args);
    }
    if (!r) { PyErr_Print(); text_out(c, "the translator stopped"); }
    else if (c->kind != 2) {
        PyObject *code = PyTuple_GetItem(r, 0), *text = PyTuple_GetItem(r, 1);   // borrowed
        const char *s = text ? PyUnicode_AsUTF8AndSize(text, NULL) : NULL;
        if (code && s) { c->result = (int)PyLong_AsLong(code); text_out(c, s); } else PyErr_Print();
    } else c->result = (int)PyLong_AsLong(r);
    if (r) Py_DecRef(r);
    if (args) Py_DecRef(args);
    if (f) Py_DecRef(f);
}

// The oldest call this worker takes
static call_t *next_call(int worker) {
    for (call_t **p = &g_calls; *p; p = &(*p)->next)
        if (!worker || (*p)->kind == 2) { call_t *c = *p; *p = c->next; g_waiting--; return c; }
    return NULL;
}

static void *worker(void *arg) {
    int me = (int)(intptr_t)arg;
    PyObject *module = NULL; PyThreadState *state = NULL;
    if (!me) {
        if (!python_start(g_lib, sizeof g_lib)) { module = nxmain(); state = PyEval_SaveThread(); }
        pthread_mutex_lock(&g_lock);
        g_ready = 1; pthread_cond_broadcast(&g_done);
        if (!module) g_most = 1;
    } else {
        static const PyInterpreterConfig own = {.allow_threads = 1, .check_multi_interp_extensions = 1, .gil = 2};   // an isolated interpreter with a lock of its own
        PyStatus s = Py_NewInterpreterFromConfig(&state, &own);
        if (s.type || !state) fprintf(stderr, "[RED] Python: interpreter %d: %s\n", me, s.err_msg ? s.err_msg : "it does not start");
        else { module = nxmain(); PyEval_SaveThread(); }
        pthread_mutex_lock(&g_lock);
        if (!module) { g_most = 1; pthread_mutex_unlock(&g_lock); return NULL; }   // the others do its work
    }
    for (;;) {
        call_t *c;
        while (!(c = next_call(me))) { g_idle++; pthread_cond_wait(&g_wake, &g_lock); g_idle--; }
        pthread_mutex_unlock(&g_lock);
        // Between calls the interpreter's lock is free: another interpreter loads an extension module through the main one
        if (state) PyEval_RestoreThread(state);
        serve(c, module, me);
        if (state) PyEval_SaveThread();
        pthread_mutex_lock(&g_lock);
        c->done = 1;
        pthread_cond_broadcast(&g_done);
    }
    return NULL;
}

static int start_worker(void) {   // with g_lock held
    pthread_attr_t a; pthread_t t;
    pthread_attr_init(&a); pthread_attr_setstacksize(&a, 32 << 20); pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    int e = pthread_create(&t, &a, worker, (void *)(intptr_t)g_workers);
    pthread_attr_destroy(&a);
    if (!e) g_workers++;
    return e;
}

static int hand_over(call_t *c) {
    pthread_mutex_lock(&g_lock);
    if (!g_workers) {
        const char *n = getenv("NX_TRANSLATE_WORKERS"); long half = sysconf(_SC_NPROCESSORS_ONLN) / 2;
        g_most = n && *n ? atoi(n) : half < WORKERS ? (int)half : WORKERS;
        if (g_most < 1) g_most = 1;
        if (start_worker()) { pthread_mutex_unlock(&g_lock); text_out(c, "no thread for the translator"); return -1; }
    }
    call_t **p = &g_calls;
    while (*p) p = &(*p)->next;
    *p = c; g_waiting++;
    while (!g_ready) pthread_cond_wait(&g_done, &g_lock);
    if (!c->done && c->kind == 2 && g_waiting > g_idle && g_workers < g_most) start_worker();
    pthread_cond_broadcast(&g_wake);
    while (!c->done) pthread_cond_wait(&g_done, &g_lock);
    pthread_mutex_unlock(&g_lock);
    return c->result;
}

// The unpacking library's signature (main.m nxu_call). args: the game's folder, the launcher's file and the language, a line each
EXPORT int nxt_prepare(const char *args, char *out, int size, void *progress) {
    call_t c = {.kind = 1, .s = {args}, .progress = progress, .out = out, .size = size};
    return hand_over(&c);
}

// The same signature. args: the game's app and the language of the texts (ru or en), a line each; out: a line for each setting (nxsettings.py).
// With a third line, the version of the app: writes what Machlator's library shows of the game into it, out stays empty
EXPORT int nxt_settings(const char *args, char *out, int size, void *progress) {
    call_t c = {.kind = 3, .s = {args}, .progress = progress, .out = out, .size = size};
    return hand_over(&c);
}

// The same signature, for .nup files (nxnup.py). args: the log, then the files, a line each; out: a line for each game in them
EXPORT int nxt_nup_scan(const char *args, char *out, int size, void *progress) {
    call_t c = {.kind = 4, .s = {args}, .progress = progress, .out = out, .size = size};
    return hand_over(&c);
}

// args: the log, the file, the title ID, the folder for games and the bytes free there, a line each; out: the folder made
EXPORT int nxt_nup_unpack(const char *args, char *out, int size, void *progress) {
    call_t c = {.kind = 5, .s = {args}, .progress = progress, .out = out, .size = size};
    return hand_over(&c);
}

// One shader for the engine (dm/gfx/nvn/nvn_live.inc): 0 when request/result.json is there
EXPORT int nx_live_translate(const char *profile, const char *cache, const char *chain, const char *request, const char *key) {
    call_t c = {.kind = 2, .s = {profile, cache, chain, request, key}};
    return hand_over(&c);
}
