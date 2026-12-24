// A Mac development run may invoke the packer's translator for an unmapped NVN1 stage.
// Keep its library and reflection in a separate cache and give the submit thread only
// completed entries. The game owns the control and code only while SetShaders runs, so a
// stage is copied, SetShaders returns, and threads of the host translate: a game's loading
// thread hands over hundreds of stages one after another. Whoever needs one before it is
// ready waits for it, and it goes to the front of the queue (live_lookup).
//
// DM_NVN_RUNTIME_LIBRARY names a library that translates in this process instead (nx_live_translate: the same request and answer), for a system that starts no child processes
// (machlator/translate). It takes every stage of NVN1 and NVN2 but ray tracing modules, the script NVN1's vertex and pixel stages.
//
// Shaders are translated one by one, so an NVN2 vertex or mesh shader is given the program headers of the pixel shaders it is known to be drawn with: it writes the outputs they read and it
// does not, as the packer's build arranges with its table of pairs. A pixel shader met after the translation began, or bound by a separable program, is not among them.
#if TARGET_OS_OSX
#include <dlfcn.h>
#include <spawn.h>
#include <sys/wait.h>
#include "nvn_live_wait.h"

@interface LiveJob : NSObject { @public NSString *key; NSData *control, *code; NSMutableData *pixels; NSMutableArray<dispatch_block_t> *after; } @end   // after: run once it is translated or refused; pixels: program headers
@implementation LiveJob @end

#define LIVE_THREADS 4             // the library's translators; the script has one
#define LIVE_BYTES (48u << 20)     // copies kept in the queue: past this SetShaders waits
#define LIVE_HEADER 0x80           // bytes of an NVN2 program header
enum { LIVE_PIXEL = 5, LIVE_COMPUTE, LIVE_TASK, LIVE_MESH, LIVE_RAY };   // live_stage: up to 5 a program header's stage type (0 and 1 vertex, 2 and 3 tessellation, 4 geometry)
static NSMutableDictionary<NSString *, id> *g_live_shaders;   // key → the answer, NSNull for a refused stage, its LiveJob until then
static NSMutableArray<LiveJob *> *g_live_queue;               // not begun yet
static pthread_mutex_t g_live_mu = PTHREAD_MUTEX_INITIALIZER; // these two and the counts below
static pthread_cond_t g_live_work = PTHREAD_COND_INITIALIZER, g_live_done = PTHREAD_COND_INITIALIZER;
static unsigned g_live_threads, g_live_idle, g_live_busy; static size_t g_live_bytes;   // busy: jobs with the translators
static int g_live_watched; static pthread_cond_t g_live_watch = PTHREAD_COND_INITIALIZER;   // live_watch: made, and woken when there is work
static NSString *g_live_python, *g_live_compiler, *g_live_cache;
static int (*g_live_library)(const char *profile, const char *cache, const char *chain, const char *request, const char *key);

static void live_configure(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        const char *python = getenv("DM_NVN_RUNTIME_PYTHON");
        const char *compiler = getenv("DM_NVN_RUNTIME_COMPILER");
        const char *temp = getenv("DM_TEMP"), *library = getenv("DM_NVN_RUNTIME_LIBRARY");
        if (library && *library && temp && *temp) {
            void *handle = dlopen(library, RTLD_NOW | RTLD_LOCAL);
            if (handle) *(void **)&g_live_library = dlsym(handle, "nx_live_translate");
            if (!g_live_library) MLOG("[RED] NVN runtime translator: %s", dlerror() ?: "?");
        }
        const int script = python && *python && compiler && *compiler && temp && *temp;
        if (g_live_library || script) {
            if (script) { g_live_python = @(python); g_live_compiler = @(compiler); }
            g_live_cache = [@(temp) stringByAppendingPathComponent:@"nvn-shaders"];
            g_live_queue = [NSMutableArray array];
            g_live_shaders = [NSMutableDictionary dictionary];
        }
    });
}

static NSDictionary<NSString *, NSString *> *live_lookup(NSString *key) {
    live_configure();
    if (!g_live_shaders) return nil;
    dm_host_mutex_lock(&g_live_mu);
    id entry = g_live_shaders[key];
    if ([entry isKindOfClass:LiveJob.class]) {
        NSUInteger at = [g_live_queue indexOfObjectIdenticalTo:entry];
        if (at != NSNotFound && at) { [g_live_queue removeObjectAtIndex:at]; [g_live_queue insertObject:entry atIndex:0]; }
        // The guest's other threads must be able to use this guest core meanwhile
        dm_host_work++;
        while ([(entry = g_live_shaders[key]) isKindOfClass:LiveJob.class]) pthread_cond_wait(&g_live_done, &g_live_mu);
        dm_host_work--;
    }
    pthread_mutex_unlock(&g_live_mu);
    return entry == NSNull.null ? nil : entry;
}

static NSString *live_artifact(NSString *name) {
    if (name.length <= 17 || [name characterAtIndex:16] != '_') return nil;
    NSString *directory = live_lookup([name substringToIndex:16])[@"directory"];
    return [directory stringByAppendingPathComponent:name];
}

static NSDictionary *live_answer(NSString *request) {
    NSData *result = [NSData dataWithContentsOfFile:[request stringByAppendingPathComponent:@"result.json"]];
    id json = result ? [NSJSONSerialization JSONObjectWithData:result options:0 error:nil] : nil;
    if (![json isKindOfClass:NSDictionary.class] || ![json[@"directory"] isKindOfClass:NSString.class] || ![json[@"stage"] isKindOfClass:NSString.class]) return nil;
    if ([json[@"stage"] isEqual:@"vertex"] || [json[@"stage"] isEqual:@"pixel"]) return json;
    return g_live_library && [@[@"compute", @"geometry", @"hull", @"domain", @"task", @"mesh"] containsObject:json[@"stage"]] ? json : nil;
}

// A stage translated in an earlier run, without the library: it writes a folder whole, the file stage last
static NSDictionary *live_known(NSString *key) {
    if (!g_live_library) return nil;
    NSString *directory = [g_live_cache stringByAppendingPathComponent:[NSString stringWithFormat:@"source/%s/%@", DMSH_CHAIN, key]];
    NSString *stage = [NSString stringWithContentsOfFile:[directory stringByAppendingPathComponent:@"stage"] encoding:NSUTF8StringEncoding error:nil];
    return stage && [@[@"vertex", @"pixel", @"compute", @"geometry", @"hull", @"domain", @"task", @"mesh"] containsObject:stage] ? @{@"stage": stage, @"directory": directory} : nil;
}

// A stage that needs no wait: translated in this run, or in an earlier one by the library. nil while it is being translated, when it was refused, and when nothing is known of it.
// The prewarm (warm_map_stage) and the parallel library load (shader_prefetch_rest) ask here: the shader map of a game made on the device is empty
static NSDictionary<NSString *, NSString *> *live_ready(NSString *key) {
    live_configure();
    if (!g_live_shaders || key.length != 16) return nil;
    dm_host_mutex_lock(&g_live_mu);
    id entry = g_live_shaders[key];
    if (!entry) {
        pthread_mutex_unlock(&g_live_mu);
        NSDictionary *known = live_known(key);
        dm_host_mutex_lock(&g_live_mu);
        entry = g_live_shaders[key];
        if (!entry && known) { g_live_shaders[key] = known; entry = known; }
    }
    pthread_mutex_unlock(&g_live_mu);
    return [entry isKindOfClass:NSDictionary.class] ? entry : nil;
}

static NSDictionary *live_build(LiveJob *job) {
    NSString *key = job->key;
    NSString *pattern = [NSTemporaryDirectory() stringByAppendingPathComponent:@"nxnative-nvn.XXXXXX"];
    char directory[PATH_MAX];
    if (![pattern getFileSystemRepresentation:directory maxLength:sizeof directory] || !mkdtemp(directory)) return nil;
    NSString *request = @(directory);
    NSDictionary *entry = nil;
    if ([job->control writeToFile:[request stringByAppendingPathComponent:@"control"] atomically:NO] &&
        [job->code writeToFile:[request stringByAppendingPathComponent:@"code"] atomically:NO] &&
        (!job->pixels || [job->pixels writeToFile:[request stringByAppendingPathComponent:@"pixels"] atomically:NO])) {
        NSString *profile = [g_shmap_path stringByDeletingLastPathComponent];
        if (g_live_library) {
            if (!g_live_library(profile.fileSystemRepresentation, g_live_cache.fileSystemRepresentation, DMSH_CHAIN, directory, key.UTF8String)) entry = live_answer(request);
            [NSFileManager.defaultManager removeItemAtPath:request error:nil];
            return entry;
        }
        const char *argv[] = {g_live_python.fileSystemRepresentation, "-B", g_live_compiler.fileSystemRepresentation,
                             profile.fileSystemRepresentation, g_live_cache.fileSystemRepresentation,
                             DMSH_CHAIN, directory, key.UTF8String, NULL};
        extern char **environ;
        pid_t child;
        int err = posix_spawn(&child, argv[0], NULL, NULL, (char *const *)argv, environ);
        if (err) MLOG("[RED] NVN runtime translator: %s", strerror(err));
        else {
            int status; pid_t waited;
            do { waited = waitpid(child, &status, 0); } while (waited < 0 && errno == EINTR);
            if (waited == child && WIFEXITED(status) && WEXITSTATUS(status) == 0) entry = live_answer(request);
        }
    }
    [NSFileManager.defaultManager removeItemAtPath:request error:nil];
    return entry;
}

// The front end's screen for a game that waits for its shaders (front.h); none in the unit tests
__attribute__((weak)) void front_shader_wait(long ready, long waiting) { (void)ready; (void)waiting; }
uint64_t mtl_present_count(void);
// Shows that screen while stages are being translated and the game draws nothing, with how many are ready (those of earlier runs too, as the game asks for them) and how many it has
// handed over that are not. How many a game has in all is not known here
static void *live_watch(__unused void *arg) {
    pthread_setname_np("dm.nvn.live-watch");
    pthread_mutex_lock(&g_live_mu);
    for (;;) {
        while (!g_live_queue.count && !g_live_busy) pthread_cond_wait(&g_live_watch, &g_live_mu);
        live_wait w; live_wait_begin(&w, clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1e9, mtl_present_count());
        for (int over = 0; !over;) {
            const unsigned long waiting = g_live_queue.count + g_live_busy, all = g_live_shaders.count;
            pthread_mutex_unlock(&g_live_mu);
            const double now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1e9;
            const live_wait_do what = live_wait_step(&w, now, mtl_present_count(), waiting);
            if (what == LIVE_WAIT_SHOW) front_shader_wait(all > waiting ? (long)(all - waiting) : 0, (long)waiting);
            else if (what == LIVE_WAIT_HIDE) front_shader_wait(0, -1);
            if (!(over = live_wait_over(&w, now))) usleep(500000);
            pthread_mutex_lock(&g_live_mu);
        }
    }
    return NULL;
}

static void *live_worker(__unused void *arg) {
    pthread_setname_np("dm.nvn.translate");
    pthread_mutex_lock(&g_live_mu);
    for (;;) @autoreleasepool {
        while (!g_live_queue.count) { g_live_idle++; pthread_cond_wait(&g_live_work, &g_live_mu); g_live_idle--; }
        LiveJob *job = g_live_queue[0];
        [g_live_queue removeObjectAtIndex:0]; g_live_busy++;
        pthread_mutex_unlock(&g_live_mu);
        NSDictionary *entry = live_build(job);
        if (entry) MLOG("runtime shader %s (%s) ready", job->key.UTF8String, [entry[@"stage"] UTF8String]);
        pthread_mutex_lock(&g_live_mu);
        g_live_bytes -= job->control.length + job->code.length; g_live_busy--;
        g_live_shaders[job->key] = entry ?: NSNull.null;
        pthread_cond_broadcast(&g_live_done);
        pthread_mutex_unlock(&g_live_mu);
        for (dispatch_block_t block in job->after) block();   // nothing is added any more: the key has its answer
        pthread_mutex_lock(&g_live_mu);
    }
    return NULL;
}

static int live_stage(const NVNshaderData *sd, int nvn2) {   // -1: none this translator knows
    const uint8_t *code = (const uint8_t *)(uintptr_t)sd->data;
    uint32_t magic, sph;
    if (nvn2) {   // no code header; compute, task, mesh and ray tracing are told by a byte of the control section
        const uint8_t kind = ((const uint8_t *)sd->control)[0x56];
        if (kind >= 5 && kind <= 8) return LIVE_COMPUTE + kind - 5;
        memcpy(&sph, code, sizeof sph);
    } else {
        memcpy(&magic, code, sizeof magic);
        if (magic == 0x12345679) return LIVE_COMPUTE;
        if (magic != 0x12345678) return -1;
        memcpy(&sph, code + 0x30, sizeof sph);
    }
    const int type = (sph >> 10) & 15;
    return type <= LIVE_PIXEL ? type : -1;
}
static NSData *live_pixel(const prog_t *p) {   // the program header of a program's NVN2 pixel stage
    for (unsigned i = 0; i < p->nstage; i++) {
        const NVNshaderData *sd = &p->sd[i];
        int nvn2 = 0;
        if (!sd->control || !sd->data || !mtl_addr_known(sd->data, LIVE_HEADER)) continue;
        nvn_ctl_whole(sd->control, &nvn2);
        if (nvn2 && live_stage(sd, 1) == LIVE_PIXEL) return [NSData dataWithBytes:(const void *)(uintptr_t)sd->data length:LIVE_HEADER];
    }
    return nil;
}
static void live_pair(LiveJob *job, NSData *pixel) {   // the lock is held and the job not begun
    if (!job->pixels) job->pixels = [NSMutableData data];
    for (NSUInteger at = 0; at < job->pixels.length; at += LIVE_HEADER)
        if (!memcmp((const uint8_t *)job->pixels.bytes + at, pixel.bytes, LIVE_HEADER)) return;
    [job->pixels appendData:pixel];
}

// A stage that is in no package → 1 when it is being translated: after runs when that is over. 0: it has its answer (live_lookup), or is none this translator takes.
// drawn_with: the header of the pixel shader in the same program (live_pixel), or nil
static int live_compile(NSString *key, const NVNshaderData *sd, NSData *drawn_with, dispatch_block_t after) {
    if (!g_live_shaders || !sd->control || !sd->data) return 0;
    uint32_t nctl, ncode; int nvn2;
    nvn_ctl_lens(sd->control, &nctl, &ncode);
    nctl = nvn_ctl_whole(sd->control, &nvn2);
    if ((!nvn2 && nctl < 0x760) || ncode < 0x80 || ncode >= (1u << 24) || !mtl_addr_known(sd->data, ncode)) return 0;
    const uint8_t *code = (const uint8_t *)(uintptr_t)sd->data;
    const int stage = live_stage(sd, nvn2);
    if (stage < 0 || (!g_live_library && (nvn2 || (stage > 1 && stage != LIVE_PIXEL)))) return 0;
    NSData *pixel = nvn2 && (stage <= 1 || stage == LIVE_MESH) ? drawn_with : nil;

    dm_host_mutex_lock(&g_live_mu);
    if (stage == LIVE_RAY) {
        if (!g_live_shaders[key]) { MLOG("[RED] shader %s is a ray tracing module, which is not translated on the device: what uses it is skipped", key.UTF8String); g_live_shaders[key] = NSNull.null; }
        pthread_mutex_unlock(&g_live_mu);
        return 0;
    }
    id saved = g_live_shaders[key];
    if (!saved) {
        pthread_mutex_unlock(&g_live_mu);
        NSDictionary *known = live_known(key);
        dm_host_mutex_lock(&g_live_mu);
        if (!(saved = g_live_shaders[key]) && known) saved = g_live_shaders[key] = known;
    }
    if (!saved) {
        LiveJob *job = [LiveJob new];
        job->key = [key copy]; job->after = [NSMutableArray array];
        job->control = [NSData dataWithBytes:sd->control length:nctl];
        job->code = [NSData dataWithBytes:code length:ncode];
        if (pixel) live_pair(job, pixel);
        g_live_shaders[key] = saved = job;
        g_live_bytes += nctl + ncode;
        [g_live_queue addObject:job];
        if (g_live_queue.count > g_live_idle && g_live_threads < (g_live_library ? LIVE_THREADS : 1)) {
            pthread_attr_t a; pthread_t t;
            pthread_attr_init(&a); pthread_attr_setstacksize(&a, 1 << 20); pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
            pthread_attr_set_qos_class_np(&a, QOS_CLASS_USER_INITIATED, 0);
            if (!pthread_create(&t, &a, live_worker, NULL)) g_live_threads++;
            else if (!g_live_threads) {   // no thread at all: the stage is refused, as one that cannot be translated
                MLOG("[RED] NVN runtime translator: no thread");
                [g_live_queue removeLastObject]; g_live_bytes -= nctl + ncode;
                g_live_shaders[key] = saved = NSNull.null;
            }
            pthread_attr_destroy(&a);
        }
        if (!g_live_watched) {
            pthread_t t; g_live_watched = 1;
            if (!pthread_create(&t, NULL, live_watch, NULL)) pthread_detach(t);
        }
        pthread_cond_signal(&g_live_work); pthread_cond_signal(&g_live_watch);
    }
    const int pending = [saved isKindOfClass:LiveJob.class];
    if (pending) {
        if (after) [((LiveJob *)saved)->after addObject:after];
        if (pixel && [g_live_queue indexOfObjectIdenticalTo:saved] != NSNotFound) live_pair(saved, pixel);
        dm_host_work++;
        while (g_live_bytes > LIVE_BYTES) pthread_cond_wait(&g_live_done, &g_live_mu);
        dm_host_work--;
    }
    pthread_mutex_unlock(&g_live_mu);
    return pending;
}
#else
static NSDictionary *live_lookup(__unused NSString *key) { return nil; }
static NSDictionary<NSString *, NSString *> *live_ready(__unused NSString *key) { return nil; }
static NSString *live_artifact(__unused NSString *name) { return nil; }
#endif
