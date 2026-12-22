// NxProbe: does what preparing a game needs work in one process under Machlator (a runtime that runs Mac apps on Android)? A window that runs probe.py and shows its log.
//
// Preparing a game is Python work, with a .NET shader translator and spirv-cross beside it. nxnative starts those as programs of their own; under Machlator a second program cannot
// run beside the first, so all of them are libraries here. Python is loaded with dlopen, not linked, so that a library that does not load is a line in the window and not an app that
// does not start. The app holds no game's files.
//
//   NxProbe             the window; the test starts by itself
//   NxProbe --console   the same test without a window, exit code 0 when every step passed (the build's own check)
#include <Python.h>
#import <Cocoa/Cocoa.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <unistd.h>

static NSString *g_log, *g_work;
static _Atomic int g_done;   // 0 running, 1 every step passed, 2 not

static void say(NSString *line) {
    FILE *f = fopen(g_log.UTF8String, "a");
    if (f) { fprintf(f, "%s\n", line.UTF8String); fclose(f); }
    fprintf(stderr, "nxprobe: %s\n", line.UTF8String);
}

// Loads and starts Python, runs probe.py; nil, or what went wrong
static NSString *run_python(NSString *res) {
    NSString *home = [res stringByAppendingPathComponent:@"python"];
    NSString *lib = [home stringByAppendingFormat:@"/lib/libpython%d.%d.dylib", PY_MAJOR_VERSION, PY_MINOR_VERSION];
    void *h = dlopen(lib.UTF8String, RTLD_NOW | RTLD_GLOBAL);   // global: Python's compiled modules look its functions up by name
    if (!h) return [NSString stringWithFormat:@"dlopen: %s", dlerror()];
#define PY(name) __typeof__(&name) p_##name = (__typeof__(&name))dlsym(h, #name); if (!p_##name) return @"no function " #name;
    PY(PyConfig_InitIsolatedConfig) PY(PyConfig_SetBytesString) PY(PyConfig_Clear) PY(Py_InitializeFromConfig) PY(PyStatus_Exception) PY(PyRun_SimpleStringFlags)
    PY(PyImport_AddModule) PY(PyObject_GetAttrString) PY(PyObject_IsTrue)
    say(@"   library loaded");
    PyConfig c;
    p_PyConfig_InitIsolatedConfig(&c);
    c.write_bytecode = 0;
    c.install_signal_handlers = 0;
    PyStatus s = p_PyConfig_SetBytesString(&c, &c.home, home.UTF8String);
    if (!p_PyStatus_Exception(s)) s = p_PyConfig_SetBytesString(&c, &c.program_name, [home stringByAppendingPathComponent:@"bin/python3"].UTF8String);
    if (!p_PyStatus_Exception(s)) s = p_Py_InitializeFromConfig(&c);
    p_PyConfig_Clear(&c);
    if (p_PyStatus_Exception(s)) return [NSString stringWithFormat:@"%s: %s", s.func ? s.func : "?", s.err_msg ? s.err_msg : "?"];
    say(@"   OK: started");
    const char *run = "import os\nwith open(os.path.join(os.environ['NX_RES'], 'probe.py'), encoding='utf-8') as f: code = compile(f.read(), 'probe.py', 'exec')\nexec(code)\n";
    if (p_PyRun_SimpleStringFlags(run, NULL)) return @"probe.py ended with an error (see the program's log)";
    PyObject *ok = p_PyObject_GetAttrString(p_PyImport_AddModule("__main__"), "NX_OK");
    atomic_store(&g_done, ok && p_PyObject_IsTrue(ok) == 1 ? 1 : 2);
    return nil;
}

static void *test_thread(void *arg) {
    (void)arg;
    @autoreleasepool {
        NSString *res = NSBundle.mainBundle.resourcePath;
        setenv("NX_RES", res.fileSystemRepresentation, 1);
        setenv("NX_LOG", g_log.fileSystemRepresentation, 1);
        setenv("NX_WORK", g_work.fileSystemRepresentation, 1);
        say(@"1. Python's library ...");
        NSString *why = run_python(res);
        if (why) { say([@"   FAILED: " stringByAppendingString:why]); say(@"RESULT: stopped"); atomic_store(&g_done, 2); }
    }
    return NULL;
}

static BOOL start_test(pthread_t *t) {
    // The log of the run before stays beside the new one: a run that crashed ends in the middle of a step
    NSString *dir = [NSHomeDirectory() stringByAppendingPathComponent:@"NxProbe"];
    g_log = [dir stringByAppendingPathComponent:@"log.txt"];
    g_work = [dir stringByAppendingPathComponent:@"work"];
    [NSFileManager.defaultManager createDirectoryAtPath:g_work withIntermediateDirectories:YES attributes:nil error:NULL];
    rename(g_log.UTF8String, [dir stringByAppendingPathComponent:@"log-before.txt"].UTF8String);
    pthread_attr_t a;
    pthread_attr_init(&a);
    pthread_attr_setstacksize(&a, 16 << 20);   // Python and the translator recurse deeper than a second thread's 512 KB
    BOOL ok = !pthread_create(t, &a, test_thread, NULL);
    pthread_attr_destroy(&a);
    return ok;
}

enum { LINES = 24 };

@interface AppDelegate : NSObject <NSApplicationDelegate>
@property(strong) NSWindow *window;
@property(strong) NSMutableArray<NSTextField *> *lines;
@property(strong) NSTextField *head;
@property(strong) NSTimer *timer;
@end

@implementation AppDelegate

- (NSTextField *)label:(NSString *)text at:(NSRect)r in:(NSView *)v size:(CGFloat)size {
    NSTextField *l = [NSTextField labelWithString:text];
    l.frame = r;
    l.font = [NSFont systemFontOfSize:size];
    [v addSubview:l];
    return l;
}

- (void)applicationDidFinishLaunching:(NSNotification *)n {
    (void)n;
    const CGFloat w = 900, h = 640;
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, w, h) styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"NxProbe";
    self.window.releasedWhenClosed = NO;
    NSView *v = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, w, h)];
    self.head = [self label:@"Проверка идёт / Test running" at:NSMakeRect(20, h - 44, w - 180, 28) in:v size:18];
    NSButton *quit = [NSButton buttonWithTitle:@"Выйти / Quit" target:self action:@selector(quit:)];
    quit.frame = NSMakeRect(w - 150, h - 46, 130, 32);
    [v addSubview:quit];
    self.lines = [NSMutableArray array];
    for (int i = 0; i < LINES; i++) [self.lines addObject:[self label:@"" at:NSMakeRect(20, h - 80 - i * 23, w - 40, 21) in:v size:13]];
    self.window.contentView = v;
    [self.window center];
    [self.window makeKeyAndOrderFront:nil];
    pthread_t t;
    if (!start_test(&t)) { self.head.stringValue = @"No thread"; return; }
    pthread_detach(t);
    self.timer = [NSTimer scheduledTimerWithTimeInterval:0.5 target:self selector:@selector(refresh:) userInfo:nil repeats:YES];
}

// The log's last lines; a finished step takes one line: its name and its result
- (void)refresh:(NSTimer *)timer {
    const int done = atomic_load(&g_done);
    NSString *text = [NSString stringWithContentsOfFile:g_log encoding:NSUTF8StringEncoding error:NULL];
    NSMutableArray<NSString *> *rows = [NSMutableArray array];
    for (NSString *line in [text componentsSeparatedByString:@"\n"]) {
        if (!line.length) continue;
        if ([line hasPrefix:@"   "] && rows.count) {
            NSString *last = rows.lastObject;
            if ([last hasSuffix:@" ..."]) last = [last substringToIndex:last.length - 4];
            [rows removeLastObject];
            [rows addObject:[NSString stringWithFormat:@"%@ - %@", last, [line substringFromIndex:3]]];
        } else [rows addObject:line];
    }
    const NSUInteger skip = rows.count > LINES ? rows.count - LINES : 0;
    for (NSUInteger i = 0; i < LINES; i++) self.lines[i].stringValue = i + skip < rows.count ? rows[i + skip] : @"";
    if (done) {
        self.head.stringValue = done == 1 ? @"Всё работает / Every step passed" : @"Не всё работает / Some steps failed";
        [timer invalidate];
    }
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)a { (void)a; return YES; }
- (void)quit:(id)sender { (void)sender; _exit(0); }   // a step may still run in its thread

@end

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc > 1 && !strcmp(argv[1], "--console")) {
            pthread_t t;
            if (!start_test(&t)) return 2;
            pthread_join(t, NULL);
            fflush(NULL);
            _exit(atomic_load(&g_done) == 1 ? 0 : 1);
        }
        NSApplication *app = NSApplication.sharedApplication;
        static AppDelegate *delegate;   // NSApplication keeps no reference of its own
        delegate = [AppDelegate new];
        app.delegate = delegate;
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        [app activateIgnoringOtherApps:YES];
        [app run];
    }
    return 0;
}
