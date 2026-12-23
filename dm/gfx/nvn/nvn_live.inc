// A Mac development run may invoke the packer's translator for an unmapped NVN1 stage.
// Keep its library and reflection in a separate cache and give the submit thread only
// completed entries. The game owns the control and code only while SetShaders runs, so a
// stage is copied, SetShaders returns, and threads of the host translate: a game's loading
// thread hands over hundreds of stages one after another. Whoever needs one before it is
// ready waits for it, and it goes to the front of the queue (live_lookup).
//
// DM_NVN_RUNTIME_LIBRARY names a library that translates in this process instead (nx_live_translate: the same request and answer), for a system that starts no child processes
// (machlator/translate). It takes every NVN1 stage, the script vertex and pixel stages.
#if TARGET_OS_OSX
#include <dlfcn.h>
#include <spawn.h>
#include <sys/wait.h>

@interface LiveJob : NSObject { @public NSString *key; NSData *control, *code; NSMutableArray<dispatch_block_t> *after; } @end   // after: run once it is translated or refused
@implementation LiveJob @end

#define LIVE_THREADS 4             // the library's translators; the script has one
#define LIVE_BYTES (48u << 20)     // copies kept in the queue: past this SetShaders waits
static NSMutableDictionary<NSString *, id> *g_live_shaders;   // key → the answer, NSNull for a refused stage, its LiveJob until then
static NSMutableArray<LiveJob *> *g_live_queue;               // not begun yet
static pthread_mutex_t g_live_mu = PTHREAD_MUTEX_INITIALIZER; // these two and the counts below
static pthread_cond_t g_live_work = PTHREAD_COND_INITIALIZER, g_live_done = PTHREAD_COND_INITIALIZER;
static unsigned g_live_threads, g_live_idle; static size_t g_live_bytes;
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
    return g_live_library && [@[@"compute", @"geometry", @"hull", @"domain"] containsObject:json[@"stage"]] ? json : nil;
}

// A stage translated in an earlier run, without the library: it writes a folder whole, the file stage last
static NSDictionary *live_known(NSString *key) {
    if (!g_live_library) return nil;
    NSString *directory = [g_live_cache stringByAppendingPathComponent:[NSString stringWithFormat:@"source/%s/%@", DMSH_CHAIN, key]];
    NSString *stage = [NSString stringWithContentsOfFile:[directory stringByAppendingPathComponent:@"stage"] encoding:NSUTF8StringEncoding error:nil];
    return stage && [@[@"vertex", @"pixel", @"compute", @"geometry", @"hull", @"domain"] containsObject:stage] ? @{@"stage": stage, @"directory": directory} : nil;
}

static NSDictionary *live_build(LiveJob *job) {
    NSString *key = job->key;
    NSString *pattern = [NSTemporaryDirectory() stringByAppendingPathComponent:@"nxnative-nvn.XXXXXX"];
    char directory[PATH_MAX];
    if (![pattern getFileSystemRepresentation:directory maxLength:sizeof directory] || !mkdtemp(directory)) return nil;
    NSString *request = @(directory);
    NSDictionary *entry = nil;
    if ([job->control writeToFile:[request stringByAppendingPathComponent:@"control"] atomically:NO] &&
        [job->code writeToFile:[request stringByAppendingPathComponent:@"code"] atomically:NO]) {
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

static void *live_worker(__unused void *arg) {
    pthread_setname_np("dm.nvn.translate");
    pthread_mutex_lock(&g_live_mu);
    for (;;) @autoreleasepool {
        while (!g_live_queue.count) { g_live_idle++; pthread_cond_wait(&g_live_work, &g_live_mu); g_live_idle--; }
        LiveJob *job = g_live_queue[0];
        [g_live_queue removeObjectAtIndex:0];
        pthread_mutex_unlock(&g_live_mu);
        NSDictionary *entry = live_build(job);
        if (entry) MLOG("runtime shader %s (%s) ready", job->key.UTF8String, [entry[@"stage"] UTF8String]);
        pthread_mutex_lock(&g_live_mu);
        g_live_bytes -= job->control.length + job->code.length;
        g_live_shaders[job->key] = entry ?: NSNull.null;
        pthread_cond_broadcast(&g_live_done);
        pthread_mutex_unlock(&g_live_mu);
        for (dispatch_block_t block in job->after) block();   // nothing is added any more: the key has its answer
        pthread_mutex_lock(&g_live_mu);
    }
    return NULL;
}

// A stage that is in no package → 1 when it is being translated: after runs when that is over. 0: it has its answer (live_lookup), or is none this translator takes
static int live_compile(NSString *key, const NVNshaderData *sd, dispatch_block_t after) {
    if (!g_live_shaders || !sd->control || !sd->data) return 0;
    uint32_t nctl, ncode;
    nvn_ctl_lens(sd->control, &nctl, &ncode);
    if (nctl < 0x760 || ncode < 0x80 || ncode >= (1u << 24) || !mtl_addr_known(sd->data, ncode)) return 0;
    uint32_t magic, sph;
    const uint8_t *code = (const uint8_t *)(uintptr_t)sd->data;
    memcpy(&magic, code, sizeof magic);
    memcpy(&sph, code + 0x30, sizeof sph);
    unsigned type = (sph >> 10) & 15;
    // A compute stage has a magic of its own and no program header; types 2 to 4 are the tessellation and geometry stages
    const int compute = magic == 0x12345679;
    if (compute ? !g_live_library : magic != 0x12345678 || (type != 0 && type != 1 && type != 5 && !(g_live_library && type >= 2 && type <= 4))) return 0;

    dm_host_mutex_lock(&g_live_mu);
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
        pthread_cond_signal(&g_live_work);
    }
    const int pending = [saved isKindOfClass:LiveJob.class];
    if (pending) {
        if (after) [((LiveJob *)saved)->after addObject:after];
        dm_host_work++;
        while (g_live_bytes > LIVE_BYTES) pthread_cond_wait(&g_live_done, &g_live_mu);
        dm_host_work--;
    }
    pthread_mutex_unlock(&g_live_mu);
    return pending;
}
#else
static NSDictionary *live_lookup(__unused NSString *key) { return nil; }
static NSString *live_artifact(__unused NSString *name) { return nil; }
#endif
