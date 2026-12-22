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
#import <Cocoa/Cocoa.h>
#include <dirent.h>
#include <stdio.h>
#include <sys/stat.h>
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

@interface AppDelegate : NSObject <NSApplicationDelegate>
@property(strong) NSWindow *window;
@property(strong) NSTextField *status;
@property(strong) NSButton *shared;   // the box: this app's engine in place of the game's own
@property(copy) NSArray<NxGame *> *games;
@property BOOL starting;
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
    self.games = all_games();
    const CGFloat w = 720, row = 44, pad = 16;
    NSString *chain = engine_chain();
    const NSUInteger rows = MAX(self.games.count, (NSUInteger)1) + (chain ? 3 : 2);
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
    [self button:tr(@"Quit", @"Выйти") action:@selector(quit:) at:NSMakeRect(w - pad - 120, y, 120, row - 12) in:v];
    self.window.contentView = v;
    NSLog(@"NxNative: %lu games found near %@", (unsigned long)self.games.count, NSBundle.mainBundle.bundlePath);
    for (NxGame *g in self.games) NSLog(@"NxNative:   %@ %@ %@%@", g.titleID, g.version, g.path, g.problem ? [@" - " stringByAppendingString:g.problem] : @"");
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

int main(void) {
    @autoreleasepool {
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
