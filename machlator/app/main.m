// NxNative for Machlator: a small library window for games packed by nxnative.
//
// The window uses only AppKit's plain labels and buttons, no SwiftUI and no Swift, because Machlator (a runtime that runs Mac apps on Android) draws those itself.
// It lists the packed games it finds on disk and asks the system to start the one picked, then ends: Machlator starts one program after another, never two at once.
//
// Where games are looked for, by the DMTitleID key of their Info.plist (scripts/build_ipa_from_nsp.py --platform mac-app writes it):
//   - beside this app and in the folder Games beside it;
//   - in the folder above this app's own and one level into its folders: Machlator installs every app into a folder of its own, all of them in one place.
//
// The app carries one engine for every game (Contents/Resources/engine/dmhost, built from machlator/profile_table.py's table). A game packed without an engine gets it, and
// the box in the window gives it to a game that has its own, whose engine then stays beside it as dmhost.own and comes back when the box is off.
// An engine loads only the shader library of its own translation chain, so a game of another chain is left as it is.
//
// Add: the player's own NSP, NSZ, XCI and XCZ files are unpacked here, with their own prod.keys (machlator/unpack, a library in this process). The packages and the keys are only read,
// where they lie. The result goes into the folder "NxNative Games" beside this app's own folder: Machlator deletes an app's own folder with the app.
// An unpacked game cannot be started yet: its code and shaders are not translated on the device so far.
#import <Cocoa/Cocoa.h>
#include <dirent.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

@interface NxGame : NSObject
@property(copy) NSString *path;      // the .app
@property(copy) NSString *name;
@property(copy) NSString *titleID;
@property(copy) NSString *version;
@property(copy) NSString *chain;     // the shader chain it was packed with
@property(copy) NSString *problem;   // why it cannot be started, nil when it can
@end
@implementation NxGame
@end

static BOOL g_russian;
static NSString *tr(NSString *en, NSString *ru) { return g_russian ? ru : en; }

static BOOL is_dir(NSString *p) { struct stat st; return !stat(p.UTF8String, &st) && S_ISDIR(st.st_mode); }
static BOOL is_file(NSString *p) { struct stat st; return !stat(p.UTF8String, &st) && S_ISREG(st.st_mode); }
static NSString *join(NSString *dir, NSString *name) { return [dir stringByAppendingPathComponent:name]; }
static NSString *parent_of(NSString *path) {
    NSRange r = [path rangeOfString:@"/" options:NSBackwardsSearch];
    return r.location == NSNotFound || r.location == 0 ? @"/" : [path substringToIndex:r.location];
}

// The folder's entries, without the hidden ones (a file copied from a Mac can bring "._" companions)
static NSArray<NSString *> *entries(NSString *dir) {
    NSMutableArray *out = [NSMutableArray array];
    DIR *d = opendir(dir.UTF8String);
    if (!d) return out;
    for (struct dirent *e; (e = readdir(d));) {
        if (e->d_name[0] == '.') continue;
        NSString *n = [NSString stringWithUTF8String:e->d_name];
        if (n) [out addObject:n];
    }
    closedir(d);
    return out;
}

static NSString *engine_path(void) { return join(NSBundle.mainBundle.bundlePath, @"Contents/Resources/engine/dmhost"); }
// The engine's shader chain (machlator/build_app.sh writes it), nil without an engine
static NSString *engine_chain(void) {
    NSString *s = [NSString stringWithContentsOfFile:join(NSBundle.mainBundle.bundlePath, @"Contents/Resources/engine/chain.txt") encoding:NSUTF8StringEncoding error:NULL];
    s = [s stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    return s.length && is_file(engine_path()) ? s : nil;
}

// Copies through a temporary name, so that a copy cut short never stands as an engine
static BOOL copy_file(NSString *from, NSString *to) {
    NSString *part = [to stringByAppendingString:@".part"];
    FILE *in = fopen(from.UTF8String, "rb"), *out = in ? fopen(part.UTF8String, "wb") : NULL;
    BOOL ok = in && out;
    static char buf[1 << 18];
    for (size_t n; ok && (n = fread(buf, 1, sizeof buf, in)) > 0;) ok = fwrite(buf, 1, n, out) == n;
    if (in) { ok = ok && !ferror(in); fclose(in); }
    if (out) ok = !fclose(out) && ok;
    if (ok) { chmod(part.UTF8String, 0755); ok = !rename(part.UTF8String, to.UTF8String); }
    if (!ok) unlink(part.UTF8String);
    return ok;
}

// Puts the engine the game is to run with in its place; nil, or why that did not work
static NSString *set_engine(NxGame *g, BOOL shared) {
    NSString *host = join(g.path, @"Contents/MacOS/dmhost"), *own = [host stringByAppendingString:@".own"];
    if (!shared && is_file(own)) {
        if (rename(own.UTF8String, host.UTF8String)) return tr(@"its own engine could not be put back", @"не удалось вернуть её движок");
        NSLog(@"NxNative: %@ has its own engine again", g.path);
    }
    if (!shared && is_file(host)) return nil;
    NSString *chain = engine_chain();
    if (!chain) return tr(@"this app has no engine inside", @"в этом приложении нет движка");
    if (![chain isEqualToString:g.chain ?: @""])
        return [NSString stringWithFormat:tr(@"it was packed for shader version %@, this app's engine is %@", @"она собрана под версию шейдеров %@, а движок приложения под %@"), g.chain ?: @"?", chain];
    // A game that has an engine and no dmhost.own: this one is its own, kept
    if (is_file(host) && !is_file(own) && rename(host.UTF8String, own.UTF8String)) return tr(@"its own engine could not be set aside", @"не удалось отложить её движок");
    if (!copy_file(engine_path(), host)) {
        if (is_file(own)) rename(own.UTF8String, host.UTF8String);
        return tr(@"the engine could not be copied into it", @"не удалось скопировать в неё движок");
    }
    NSLog(@"NxNative: %@ runs with this app's engine", g.path);
    return nil;
}

// A packed game, or nil for any other app
static NxGame *inspect(NSString *app) {
    NSString *contents = join(app, @"Contents"), *plist = join(contents, @"Info.plist");
    if (!is_file(plist)) return nil;
    NSDictionary *info = [NSDictionary dictionaryWithContentsOfFile:plist];
    NSString *tid = info[@"DMTitleID"];
    if (!tid.length) return nil;
    NxGame *g = [NxGame new];
    g.path = app; g.titleID = tid;
    NSString *name = info[@"CFBundleDisplayName"] ?: info[@"CFBundleName"];
    g.name = name.length ? name : tid;
    g.version = info[@"CFBundleShortVersionString"] ?: @"";
    g.chain = info[@"DMChain"];
    NSString *data = join(contents, @"PlugIns/GameData.bundle/Contents/Resources"), *old = join(contents, @"Resources");
    if (!is_dir(join(contents, @"Resources/dm"))) g.problem = tr(@"its translated code is missing", @"нет переписанного кода игры");

    else if (!is_file(join(data, @"romfs.img")) && !is_dir(join(data, @"romfs")) && !is_file(join(old, @"romfs.img")) && !is_dir(join(old, @"romfs")))
        g.problem = tr(@"its files (romfs) are missing", @"нет файлов игры (romfs)");
    return g;
}

static void scan(NSString *dir, int depth, NSMutableDictionary<NSString *, NxGame *> *found) {
    for (NSString *n in entries(dir)) {
        NSString *p = join(dir, n);
        if ([n hasSuffix:@".app"]) {
            if (!found[p]) { NxGame *g = inspect(p); if (g) found[p] = g; }
        } else if (depth > 0 && is_dir(p)) {
            scan(p, depth - 1, found);
        }
    }
}

static NSArray<NxGame *> *all_games(void) {
    NSMutableDictionary *found = [NSMutableDictionary dictionary];
    NSString *home = parent_of(NSBundle.mainBundle.bundlePath);   // the folder this app lies in
    scan(home, 0, found);
    scan(join(home, @"Games"), 1, found);
    NSString *above = parent_of(home);
    if (above.length > 1) scan(above, 1, found);
    return [found.allValues sortedArrayUsingComparator:^NSComparisonResult(NxGame *a, NxGame *b) {
        NSComparisonResult r = [a.name caseInsensitiveCompare:b.name];
        return r != NSOrderedSame ? r : [a.path caseInsensitiveCompare:b.path];
    }];
}

// ---- unpacking ----

static NSString *games_dir(void) {
    NSString *above = parent_of(parent_of(NSBundle.mainBundle.bundlePath));
    return join(above.length > 1 ? above : NSHomeDirectory(), @"NxNative Games");
}

// A folder made by the library: the lines of its nxnative-game.txt, nil for any other
static NSDictionary<NSString *, NSString *> *unpacked_info(NSString *dir) {
    NSString *text = [NSString stringWithContentsOfFile:join(dir, @"nxnative-game.txt") encoding:NSUTF8StringEncoding error:NULL];
    if (!text) return nil;
    NSMutableDictionary *d = [NSMutableDictionary dictionary];
    for (NSString *line in [text componentsSeparatedByString:@"\n"]) {
        NSRange r = [line rangeOfString:@"="];
        if (r.location != NSNotFound) d[[line substringToIndex:r.location]] = [line substringFromIndex:r.location + 1];
    }
    return d;
}

// The packages and key files in a folder. seen: the files already taken, since the phone's storage answers to "switch" and "Switch" alike
static void find_packages(NSString *dir, int depth, NSMutableArray<NSString *> *packages, NSMutableDictionary<NSString *, NSString *> *keys, NSMutableSet<NSString *> *seen) {
    for (NSString *n in entries(dir)) {
        NSString *p = join(dir, n), *low = n.lowercaseString;
        struct stat st;
        if (stat(p.UTF8String, &st)) continue;
        if (S_ISDIR(st.st_mode)) {
            if (depth > 0 && ![low hasSuffix:@".app"] && ![low hasSuffix:@"_build"]) find_packages(p, depth - 1, packages, keys, seen);
            continue;
        }
        const BOOL key = [low isEqualToString:@"prod.keys"] || [low isEqualToString:@"title.keys"];
        const BOOL package = [low hasSuffix:@".nsp"] || [low hasSuffix:@".nsz"] || [low hasSuffix:@".xci"] || [low hasSuffix:@".xcz"];
        if (!S_ISREG(st.st_mode) || (!key && !package) || [p rangeOfString:@"\n"].location != NSNotFound) continue;
        if (key) { if (!keys[low]) keys[low] = p; continue; }
        NSString *same = [NSString stringWithFormat:@"%lld:%lld", (long long)st.st_dev, (long long)st.st_ino];
        if ([seen containsObject:same]) continue;
        [seen addObject:same];
        [packages addObject:p];
    }
}

static long long free_bytes(NSString *dir) {
    struct statvfs v;
    return statvfs(dir.UTF8String, &v) ? 0 : (long long)v.f_bavail * (long long)v.f_frsize;
}

static NSString *size_text(long long n) {
    return n >= 1000000000 ? [NSString stringWithFormat:tr(@"%.1f GB", @"%.1f ГБ"), (double)n / 1e9] : [NSString stringWithFormat:tr(@"%.0f MB", @"%.0f МБ"), (double)n / 1e6];
}

// machlator/unpack/Unpack.cs: the same layout there
typedef struct { int32_t stage, cancel; int64_t done, total; char detail[256]; } nxu_progress;
typedef int (*nxu_call)(const char *args, char *out, int size, nxu_progress *progress);
static nxu_progress g_progress;

// One of the library's two calls; nil with the reason in why when the library is not there or does not load
static nxu_call unpack_call(const char *name, NSString **why) {
    static void *lib;
    if (!lib) lib = dlopen(join(NSBundle.mainBundle.bundlePath, @"Contents/Frameworks/libnxunpack.dylib").UTF8String, RTLD_NOW | RTLD_LOCAL);
    void *f = lib ? dlsym(lib, name) : NULL;
    if (!f) { const char *e = dlerror(); *why = (e ? [NSString stringWithUTF8String:e] : nil) ?: @"?"; }
    return (nxu_call)f;
}

@interface NxJob : NSObject
@property nxu_call call;
@property(copy) NSString *args;
@property int result;
@property(copy) NSString *text;
@property(copy) void (^done)(NxJob *);
@end
@implementation NxJob
@end

static void *job_thread(void *arg) {
    @autoreleasepool {
        NxJob *job = CFBridgingRelease(arg);
        const int size = 1 << 18;
        char *out = calloc(1, size);
        job.result = out ? job.call(job.args.UTF8String, out, size, &g_progress) : -1;
        job.text = (out ? [NSString stringWithUTF8String:out] : nil) ?: @"";
        free(out);
        dispatch_async(dispatch_get_main_queue(), ^{ job.done(job); });
    }
    return NULL;
}

static BOOL start_job(NxJob *job) {
    memset(&g_progress, 0, sizeof g_progress);
    pthread_attr_t a;
    pthread_t t;
    pthread_attr_init(&a);
    pthread_attr_setstacksize(&a, 8 << 20);
    pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    void *arg = (void *)CFBridgingRetain(job);
    const int err = pthread_create(&t, &a, job_thread, arg);
    pthread_attr_destroy(&a);
    if (err) CFRelease(arg);
    return !err;
}

// The library's result codes in words; text: what it said itself
static NSString *failure_text(int code, NSString *text) {
    switch (code) {
        case 3: return [NSString stringWithFormat:tr(@"a file is damaged, or the keys do not fit it (%@)", @"файл повреждён или ключи к нему не подходят (%@)"), text];
        case 4: return [NSString stringWithFormat:tr(@"a key is missing: %@", @"не хватает ключа: %@"), text];
        case 5: return tr(@"it needs its update's file too", @"ей нужен ещё и файл обновления");
        case 6: return text.longLongValue > 0 ? [NSString stringWithFormat:tr(@"not enough free space, %@ more is needed", @"мало свободного места, нужно ещё %@"), size_text(text.longLongValue)]
                                              : tr(@"the storage is full", @"закончилось свободное место");
        case 7: return tr(@"stopped", @"остановлено");
        case 8: return [NSString stringWithFormat:tr(@"this folder is in the way, it was not made here: %@", @"мешает папка, созданная не этим приложением: %@"), text];
        default: return text.length ? text : @"?";
    }
}

@interface AppDelegate : NSObject <NSApplicationDelegate>
@property(strong) NSWindow *window;
@property(strong) NSTextField *status;
@property(strong) NSButton *shared;   // the box: this app's engine in place of the game's own
@property(copy) NSArray<NxGame *> *games;
@property BOOL starting;
@property BOOL busy;                                  // the library works
@property(copy) NSArray<NSString *> *packages;        // what Add found
@property(copy) NSString *prodKeys, *titleKeys;
@property(copy) NSArray<NSArray<NSString *> *> *found;   // the library's lines about them, split at tabs
@property(strong) NSProgressIndicator *bar;
@property(strong) NSTimer *timer;
@end

@implementation AppDelegate

- (void)applicationDidFinishLaunching:(NSNotification *)n {
    (void)n;
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 720, 480) styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable backing:NSBackingStoreBuffered defer:NO];
    self.window.releasedWhenClosed = NO;
    self.window.title = @"NxNative";
    [self reload:nil];
    [self.window makeKeyAndOrderFront:nil];
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)app { (void)app; return YES; }

- (NSTextField *)label:(NSString *)text at:(NSRect)r in:(NSView *)v {
    NSTextField *f = [NSTextField labelWithString:text];
    f.frame = r;
    [v addSubview:f];
    return f;
}

- (NSButton *)button:(NSString *)text action:(SEL)action at:(NSRect)r in:(NSView *)v {
    NSButton *b = [NSButton buttonWithTitle:text target:self action:action];
    b.frame = r;
    [v addSubview:b];
    return b;
}

// One row per game: its name, version and title ID on the left, Play on the right
- (void)reload:(id)sender {
    (void)sender;
    if (self.busy) return;
    self.games = all_games();
    NSMutableArray<NSString *> *unpacked = [NSMutableArray array];
    for (NSString *n in entries(games_dir())) {
        NSDictionary *d = [n hasSuffix:@"_build"] ? unpacked_info(join(games_dir(), n)) : nil;
        if (!d) continue;
        NSString *name = [d[@"name"] length] ? d[@"name"] : n;
        [unpacked addObject:[d[@"state"] isEqualToString:@"unpacked"]
            ? [NSString stringWithFormat:tr(@"%@ (%@): unpacked, cannot be started yet", @"%@ (%@): распакована, запускать пока нельзя"), name, d[@"display"] ?: @""]
            : [NSString stringWithFormat:tr(@"%@: the unpacking was cut off, add it again", @"%@: распаковка прервалась, добавьте ещё раз"), name]];
    }
    const CGFloat w = 720, row = 44, pad = 16;
    NSString *chain = engine_chain();
    const NSUInteger rows = MAX(self.games.count, (NSUInteger)1) + unpacked.count + (chain ? 3 : 2);
    const CGFloat h = pad * 2 + row * rows;
    NSView *v = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, w, h)];
    CGFloat y = h - pad - row;   // AppKit counts from the bottom
    if (!self.games.count) {
        [self label:tr(@"No games found. Install a game packed by nxnative, or put its .app into the folder Games beside this app.",
                       @"Игр не найдено. Установите игру, упакованную nxnative, или положите её .app в папку Games рядом с этим приложением.")
                 at:NSMakeRect(pad, y, w - 2 * pad, row - 8) in:v];
        y -= row;
    }
    for (NSUInteger i = 0; i < self.games.count; i++, y -= row) {
        NxGame *g = self.games[i];
        NSString *text = g.version.length ? [NSString stringWithFormat:@"%@ (%@)", g.name, g.version] : g.name;
        if (g.problem) text = [NSString stringWithFormat:@"%@: %@", text, g.problem];
        [self label:text at:NSMakeRect(pad, y, 540, row - 12) in:v];
        NSButton *b = [self button:tr(@"Play", @"Играть") action:@selector(play:) at:NSMakeRect(w - pad - 120, y, 120, row - 12) in:v];
        b.tag = (NSInteger)i;
        b.enabled = !g.problem;
    }
    for (NSString *text in unpacked) {
        [self label:text at:NSMakeRect(pad, y, w - 2 * pad, row - 12) in:v];
        y -= row;
    }
    self.shared = nil;
    if (chain) {
        self.shared = [NSButton checkboxWithTitle:tr(@"Run games with this app's shared engine (a test)", @"Запускать игры на общем движке этого приложения (проверка)") target:self action:@selector(sharedChanged:)];
        self.shared.frame = NSMakeRect(pad, y, w - 2 * pad, row - 12);
        self.shared.state = [NSUserDefaults.standardUserDefaults boolForKey:@"SharedEngine"] ? NSControlStateValueOn : NSControlStateValueOff;
        [v addSubview:self.shared];
        y -= row;
    }
    self.status = [self label:[NSString stringWithFormat:tr(@"Games: %lu", @"Игр: %lu"), (unsigned long)self.games.count] at:NSMakeRect(pad, y, w - 2 * pad, row - 12) in:v];
    y -= row;
    [self button:tr(@"Refresh", @"Обновить") action:@selector(reload:) at:NSMakeRect(pad, y, 140, row - 12) in:v];
    [self button:tr(@"Add a game", @"Добавить игру") action:@selector(add:) at:NSMakeRect(pad + 156, y, 180, row - 12) in:v];
    [self button:tr(@"Quit", @"Выйти") action:@selector(quit:) at:NSMakeRect(w - pad - 120, y, 120, row - 12) in:v];
    self.window.contentView = v;
    NSLog(@"NxNative: %lu games found near %@", (unsigned long)self.games.count, NSBundle.mainBundle.bundlePath);
    for (NxGame *g in self.games) NSLog(@"NxNative:   %@ %@ %@%@", g.titleID, g.version, g.path, g.problem ? [@" - " stringByAppendingString:g.problem] : @"");
}

// A page of plain rows: lines of text, then a row of buttons (title, selector name)
- (void)page:(NSArray<NSString *> *)lines unpack:(NSDictionary<NSNumber *, NSNumber *> *)unpack bar:(BOOL)bar buttons:(NSArray<NSArray<NSString *> *> *)buttons {
    const CGFloat w = 720, row = 44, pad = 16;
    const CGFloat h = pad * 2 + row * (CGFloat)(lines.count + (bar ? 1 : 0) + 1);
    NSView *v = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, w, h)];
    CGFloat y = h - pad - row;
    for (NSUInteger i = 0; i < lines.count; i++, y -= row) {
        NSNumber *game = unpack[@(i)];   // the line's place in self.found, for a line with a button
        NSTextField *f = [self label:lines[i] at:NSMakeRect(pad, y, game ? 520 : w - 2 * pad, row - 12) in:v];
        if (i + 1 == lines.count) self.status = f;
        if (!game) continue;
        NSButton *b = [self button:tr(@"Unpack", @"Распаковать") action:@selector(unpack:) at:NSMakeRect(w - pad - 150, y, 150, row - 12) in:v];
        b.tag = game.integerValue;
    }
    self.bar = nil;
    if (bar) {
        self.bar = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(pad, y, w - 2 * pad, 20)];
        self.bar.indeterminate = NO;
        self.bar.minValue = 0;
        self.bar.maxValue = 100;
        [v addSubview:self.bar];
        y -= row;
    }
    CGFloat x = pad;
    for (NSArray<NSString *> *b in buttons) {
        [self button:b[0] action:NSSelectorFromString(b[1]) at:NSMakeRect(x, y, 180, row - 12) in:v];
        x += 196;
    }
    self.window.contentView = v;
}

- (NSArray *)backButtons { return @[@[tr(@"Back", @"Назад"), @"reload:"], @[tr(@"Search again", @"Искать ещё раз"), @"add:"]]; }

- (void)add:(id)sender {
    (void)sender;
    if (self.busy || self.starting) return;
    NSString *dir = games_dir(), *home = parent_of(NSBundle.mainBundle.bundlePath), *phone = @"/storage/emulated/0";
    mkdir(dir.UTF8String, 0755);
    NSMutableArray *packages = [NSMutableArray array];
    NSMutableDictionary *keys = [NSMutableDictionary dictionary];
    NSMutableSet *seen = [NSMutableSet set];
    find_packages(dir, 1, packages, keys, seen);
    find_packages(home, 1, packages, keys, seen);
    find_packages(phone, 0, packages, keys, seen);
    for (NSString *n in @[@"Download", @"NxNative", @"switch"]) find_packages(join(phone, n), 2, packages, keys, seen);
    find_packages(join(NSHomeDirectory(), @"Downloads"), 2, packages, keys, seen);
    self.packages = packages;
    self.prodKeys = keys[@"prod.keys"];
    self.titleKeys = keys[@"title.keys"];
    NSLog(@"NxNative: add: %lu packages, prod.keys %@, title.keys %@", (unsigned long)packages.count, self.prodKeys ?: @"not found", self.titleKeys ?: @"not found");
    for (NSString *p in packages) NSLog(@"NxNative:   %@", p);
    if (!is_dir(dir)) {
        [self page:@[[NSString stringWithFormat:tr(@"The folder %@ cannot be made.", @"Не удаётся создать папку %@."), dir]] unpack:nil bar:NO buttons:self.backButtons];
        return;
    }
    if (!packages.count || !self.prodKeys) {
        NSString *put = [NSString stringWithFormat:tr(@"Put them into Download or into %@.", @"Положите их в Download или в %@."), dir];
        [self page:@[packages.count ? [NSString stringWithFormat:tr(@"Game files found: %lu", @"Файлов игр найдено: %lu"), (unsigned long)packages.count]
                                    : tr(@"No game files (NSP, NSZ, XCI, XCZ) were found.", @"Файлы игр (NSP, NSZ, XCI, XCZ) не найдены."),
                     self.prodKeys ? tr(@"prod.keys: found", @"prod.keys: найден") : tr(@"prod.keys was not found.", @"Файл prod.keys не найден."), put]
            unpack:nil bar:NO buttons:self.backButtons];
        return;
    }
    [self page:@[tr(@"Reading the game files…", @"Читаю файлы игр…")] unpack:nil bar:NO buttons:@[]];
    __weak AppDelegate *me = self;
    [self run:"nxu_scan" with:@[] done:^(NxJob *job) { [me scanned:job]; }];
}

// One of the library's calls on a thread of its own: the log, the keys, what the call takes itself, the packages
- (void)run:(const char *)name with:(NSArray<NSString *> *)more done:(void (^)(NxJob *))done {
    NSString *why = nil;
    NxJob *job = [NxJob new];
    job.call = unpack_call(name, &why);
    NSMutableArray *args = [NSMutableArray arrayWithObjects:join(games_dir(), @"unpack-log.txt"), self.prodKeys, self.titleKeys ?: @"-", nil];
    [args addObjectsFromArray:more];
    [args addObjectsFromArray:self.packages];
    job.args = [args componentsJoinedByString:@"\n"];
    job.done = done;
    self.busy = YES;
    if (job.call && start_job(job)) return;
    job.result = -1;
    job.text = why ?: tr(@"no thread could be started", @"не удалось запустить поток");
    done(job);
}

- (void)scanned:(NxJob *)job {
    self.busy = NO;
    if (job.result) {
        NSLog(@"NxNative: the packages could not be read: %d %@", job.result, job.text);
        [self page:@[[NSString stringWithFormat:tr(@"The game files could not be read: %@", @"Не удалось прочитать файлы игр: %@"), failure_text(job.result, job.text)]] unpack:nil bar:NO buttons:self.backButtons];
        return;
    }
    NSMutableArray *found = [NSMutableArray array], *lines = [NSMutableArray array];
    NSMutableDictionary *unpack = [NSMutableDictionary dictionary];
    for (NSString *line in [job.text componentsSeparatedByString:@"\n"]) {
        NSArray<NSString *> *f = [line componentsSeparatedByString:@"\t"];
        if (f.count >= 3 && [f[0] isEqualToString:@"bad"]) {
            [lines addObject:[NSString stringWithFormat:tr(@"%@ was not read: %@", @"%@ не прочитан: %@"), f[1], f[2]]];
        } else if (f.count >= 8 && [f[0] isEqualToString:@"game"]) {
            NSString *name = f[2].length ? f[2] : f[1], *why = f[7];
            if ([why isEqualToString:@"base"]) {
                [lines addObject:[NSString stringWithFormat:tr(@"%@: only an update or DLC, the base game's file is missing", @"%@: только обновление или DLC, нет файла самой игры"), name]];
            } else if (why.length) {
                [lines addObject:[NSString stringWithFormat:@"%@: %@", name, failure_text(4, why)]];
            } else {
                NSDictionary *was = unpacked_info(join(games_dir(), [f[1] stringByAppendingString:@"_build"]));
                unpack[@(lines.count)] = @(found.count);
                [lines addObject:[NSString stringWithFormat:tr(@"%@ (%@), DLC: %@, up to %@%@", @"%@ (%@), DLC: %@, займёт до %@%@"), name, f[3], f[5], size_text(f[6].longLongValue),
                                  [was[@"state"] isEqualToString:@"unpacked"] ? tr(@", already unpacked", @", уже распакована") : @""]];
                [found addObject:f];
            }
        }
    }
    NSLog(@"NxNative: %lu games to add", (unsigned long)found.count);
    for (NSString *l in lines) NSLog(@"NxNative:   %@", l);
    self.found = found;
    [lines addObject:[NSString stringWithFormat:tr(@"Free space: %@", @"Свободно: %@"), size_text(free_bytes(games_dir()))]];
    [self page:lines unpack:unpack bar:NO buttons:self.backButtons];
}

- (void)unpack:(NSButton *)b {
    const NSInteger i = b.tag;
    if (self.busy || i < 0 || (NSUInteger)i >= self.found.count) return;
    NSArray<NSString *> *f = self.found[(NSUInteger)i];
    NSString *name = f[2].length ? f[2] : f[1], *dir = games_dir();
    NSLog(@"NxNative: unpacking %@ %@ into %@, %lld bytes free", f[1], name, dir, free_bytes(dir));
    [self page:@[[NSString stringWithFormat:tr(@"Unpacking %@. Keep this window open.", @"Распаковывается %@. Не закрывайте это окно."), name], tr(@"Starting…", @"Начинаю…")]
        unpack:nil bar:YES buttons:@[@[tr(@"Stop", @"Остановить"), @"stopUnpacking:"]]];
    NSDate *from = [NSDate date];
    __weak AppDelegate *me = self;
    [self run:"nxu_unpack" with:@[f[1], dir, [NSString stringWithFormat:@"%lld", free_bytes(dir)]] done:^(NxJob *job) {
        [me unpacked:job name:name seconds:-from.timeIntervalSinceNow];
    }];
    if (self.busy) self.timer = [NSTimer scheduledTimerWithTimeInterval:0.5 target:self selector:@selector(progress:) userInfo:nil repeats:YES];
}

- (void)progress:(NSTimer *)t {
    (void)t;
    if (!self.busy || !self.bar) return;
    if (g_progress.cancel) { self.status.stringValue = tr(@"Stopping…", @"Останавливаю…"); return; }
    const long long done = g_progress.done, total = g_progress.total;
    NSString *what = nil;
    switch (g_progress.stage) {
        case 2: what = tr(@"Decompressing", @"Разжимаю"); break;
        case 3: what = tr(@"The game's code", @"Код игры"); break;
        case 4: what = tr(@"The game's files", @"Файлы игры"); break;
        case 5: what = @"DLC"; break;
        default: what = tr(@"Reading the game files", @"Читаю файлы игр"); break;
    }
    self.status.stringValue = total > 0 ? [NSString stringWithFormat:tr(@"%@: %@ of %@", @"%@: %@ из %@"), what, size_text(done), size_text(total)] : what;
    self.bar.doubleValue = total > 0 ? 100.0 * (double)done / (double)total : 0;
}

- (void)stopUnpacking:(id)sender {
    (void)sender;
    __atomic_store_n(&g_progress.cancel, 1, __ATOMIC_RELEASE);
}

- (void)unpacked:(NxJob *)job name:(NSString *)name seconds:(double)seconds {
    self.busy = NO;
    [self.timer invalidate];
    self.timer = nil;
    NSLog(@"NxNative: unpacking ended after %.0f s: %d %@", seconds, job.result, job.text);
    NSString *line = job.result ? [NSString stringWithFormat:tr(@"%@ was not unpacked: %@", @"%@ не распакована: %@"), name, failure_text(job.result, job.text)]
                                : [NSString stringWithFormat:tr(@"%@ is unpacked, it took %.0f s. It cannot be started yet.", @"%@ распакована за %.0f с. Запускать её пока нельзя."), name, seconds];
    [self page:@[line, [NSString stringWithFormat:tr(@"Folder: %@", @"Папка: %@"), games_dir()]] unpack:nil bar:NO buttons:self.backButtons];
}

- (void)sharedChanged:(NSButton *)b {
    [NSUserDefaults.standardUserDefaults setBool:b.state == NSControlStateValueOn forKey:@"SharedEngine"];
    [NSUserDefaults.standardUserDefaults synchronize];
}

- (void)notStarted:(NxGame *)g because:(NSString *)why {
    self.starting = NO;
    self.status.stringValue = [NSString stringWithFormat:tr(@"%@ was not started: %@", @"%@ не запустилась: %@"), g.name, why];
    NSLog(@"NxNative: %@ was not started: %@", g.path, why);
}

- (void)play:(NSButton *)b {
    const NSInteger i = b.tag;
    if (self.starting || i < 0 || (NSUInteger)i >= self.games.count) return;
    self.starting = YES;
    NxGame *g = self.games[(NSUInteger)i];
    NSString *why = set_engine(g, self.shared && self.shared.state == NSControlStateValueOn);
    if (why) { [self notStarted:g because:why]; return; }
    self.status.stringValue = [NSString stringWithFormat:tr(@"Starting %@", @"Запускается %@"), g.name];
    NSLog(@"NxNative: starting %@", g.path);
    [NSWorkspace.sharedWorkspace openApplicationAtURL:[NSURL fileURLWithPath:g.path] configuration:[NSWorkspaceOpenConfiguration configuration]
                                    completionHandler:^(NSRunningApplication *app, NSError *error) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (app && !error) { [NSApp terminate:nil]; return; }
            [self notStarted:g because:error.localizedDescription ?: @"?"];
        });
    }];
}

- (void)quit:(id)sender { (void)sender; [NSApp terminate:nil]; }

@end

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc > 1 && !strcmp(argv[1], "--check-library")) {   // the build's own check
            NSString *why = nil;
            const BOOL ok = unpack_call("nxu_scan", &why) && unpack_call("nxu_unpack", &why);
            printf("%s\n", ok ? "the unpacking library is there" : why.UTF8String);
            return !ok;
        }
        g_russian = [NSLocale.preferredLanguages.firstObject hasPrefix:@"ru"];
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
