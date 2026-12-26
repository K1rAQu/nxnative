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
// where they lie: the player picks them with the system's panel, and what is not picked is looked for in the usual places. A NUP file (Switch 2 games, not encrypted) needs no keys: the
// translating library unpacks it (machlator/translate/nxnup.py) into the same folder. The result goes into the folder "NxNative Games" beside this app's own folder: Machlator deletes an app's own folder with the app.
// Prepare: an unpacked game's code is rewritten here (machlator/translate, Python and nxnative's own rewriter in this process) and its files become an app beside it, which this window starts as
// any other. Its shaders are translated while it runs, each when the game first asks for it, by the same library in the engine's process.
// Settings: what nxnative lets a player choose for a game (dm/games/settings.tsv), as far as it does something here (machlator/translate/nxsettings.py). Only what differs from the game's
// default is kept, in the game's dm/env.txt, which the engine reads at its start. That file is the only place: Machlator's own page of the game reads and writes the same lines.
// Machlator shows the games made here as games of its own. What it cannot know by itself, the icon and the list of settings, lies in each game (nxmain.py for_machlator), written when a
// game is prepared and again when this app has another version.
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
@property BOOL onDevice;             // made here (machlator/translate/nxpack.py): it always runs with this app's engine and translator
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

// Whether to holds what from does. A new version of this app can bring another engine of the same size, and the dates say nothing about files out of a disk image
static BOOL same_file(NSString *from, NSString *to) {
    struct stat a, b;
    if (stat(from.UTF8String, &a) || stat(to.UTF8String, &b) || a.st_size != b.st_size) return NO;
    FILE *f = fopen(from.UTF8String, "rb"), *g = fopen(to.UTF8String, "rb");
    static char one[1 << 17], two[1 << 17];
    BOOL same = f && g;
    for (size_t n; same && (n = fread(one, 1, sizeof one, f)) > 0;) same = fread(two, 1, n, g) == n && !memcmp(one, two, n);
    if (f) { same = same && !ferror(f); fclose(f); }
    if (g) fclose(g);
    return same;
}

// Where the engine finds the shader translator, for a start without its launcher: Machlator starts the engine of a packed game itself and reads the variables from Contents/Resources/dm/env.txt.
// library: nil for a game that brings its shaders. choices: VAR=value lines of the settings page, put between two lines of this app's own (nxsettings.py knows them too).
// The player's own lines in it stay
static BOOL write_env(NSString *game, NSString *library, NSString *choices) {
    NSString *path = join(game, @"Contents/Resources/dm/env.txt"), *part = [path stringByAppendingString:@".part"];
    static const char key[] = "DM_NVN_RUNTIME_LIBRARY=", begin[] = "# NxNative settings\n", end[] = "# NxNative settings end\n";
    FILE *in = fopen(path.UTF8String, "r");
    static char line[8192];
    if (!library && !choices.length) {   // nothing to say and nothing said before: a game packed on a Mac stays as it is
        BOOL ours = NO;
        while (!ours && in && fgets(line, sizeof line, in)) ours = !strcmp(line, begin);
        if (!ours) { if (in) fclose(in); return YES; }
        rewind(in);
    }
    FILE *out = fopen(part.UTF8String, "w");
    BOOL ok = out != NULL, ours = NO, whole = YES;   // whole: the line before ended with its line break
    if (ok && library) ok = fprintf(out, "%s%s\n", key, library.UTF8String) > 0;
    if (ok && choices.length) ok = fprintf(out, "%s%s\n%s", begin, choices.UTF8String, end) > 0;
    while (ok && in && fgets(line, sizeof line, in)) {
        const BOOL start = whole;
        whole = strchr(line, '\n') != NULL;
        if (start && !strcmp(line, begin)) { ours = YES; continue; }
        if (ours) { if (start && !strcmp(line, end)) ours = NO; continue; }
        if (start && library && !strncmp(line, key, sizeof key - 1)) continue;
        ok = fputs(line, out) >= 0;
    }
    if (in) fclose(in);
    if (out) ok = !fclose(out) && ok;
    if (!ok || rename(part.UTF8String, path.UTF8String)) { unlink(part.UTF8String); return NO; }
    return YES;
}

// What the player set for a game, out of its env.txt: VAR=value lines, nil when everything is as the game has it
static NSString *choices_of(NxGame *g) {
    NSString *text = [NSString stringWithContentsOfFile:join(g.path, @"Contents/Resources/dm/env.txt") encoding:NSUTF8StringEncoding error:NULL];
    NSMutableArray<NSString *> *lines = [NSMutableArray array];
    BOOL ours = NO;
    for (NSString *line in [text ?: @"" componentsSeparatedByString:@"\n"]) {
        if ([line isEqualToString:@"# NxNative settings"]) ours = YES;
        else if ([line isEqualToString:@"# NxNative settings end"]) ours = NO;
        else if (ours && line.length) [lines addObject:line];
    }
    return lines.count ? [lines componentsJoinedByString:@"\n"] : nil;
}
static BOOL give_choices(NxGame *g, NSString *choices) {
    return write_env(g.path, g.onDevice ? join(NSBundle.mainBundle.bundlePath, @"Contents/Frameworks/libnxtranslate.dylib") : nil, choices);
}
// Up to 0.1.24 the choices were kept in this app's defaults as well, and written over the game's at every start: once into the game, then no more
static void move_choices(NxGame *g) {
    NSUserDefaults *d = NSUserDefaults.standardUserDefaults;
    NSString *key = [@"Settings." stringByAppendingString:g.titleID], *kept = [d stringForKey:key];
    if (!kept || (kept.length && !choices_of(g) && !give_choices(g, kept))) return;
    [d removeObjectForKey:key];
    [d synchronize];
}

static NSString *app_version(void) { return NSBundle.mainBundle.infoDictionary[@"CFBundleShortVersionString"] ?: @"?"; }
// Whether the game holds what Machlator's library shows of it, from this version of the app (nxsettings.py write_lists)
static BOOL described(NxGame *g) {
    NSString *text = [NSString stringWithContentsOfFile:join(g.path, @"Contents/Resources/dm/nxnative-settings.ru.tsv") encoding:NSUTF8StringEncoding error:NULL];
    return [text hasPrefix:[NSString stringWithFormat:@"# %@\n", app_version()]];
}

// Puts the engine the game is to run with in its place; nil, or why that did not work
static NSString *set_engine(NxGame *g, BOOL shared) {
    NSString *host = join(g.path, @"Contents/MacOS/dmhost"), *own = [host stringByAppendingString:@".own"];
    if (g.onDevice) {
        if (!engine_chain()) return tr(@"this app has no engine inside", @"в этом приложении нет движка");
        if (!same_file(engine_path(), host) && !copy_file(engine_path(), host)) return tr(@"the engine could not be copied into it", @"не удалось скопировать в неё движок");
        // Where its launcher finds the shader translator (machlator/translate/launcher.c): this app may have moved since the last start
        NSString *me = [join(NSBundle.mainBundle.bundlePath, @"Contents") stringByAppendingString:@"\n"];
        return [me writeToFile:join(g.path, @"Contents/Resources/nxnative.txt") atomically:YES encoding:NSUTF8StringEncoding error:NULL] ? nil : tr(@"its folder cannot be written to", @"в её папку не удаётся записать");
    }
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
    // Machlator reads only the strings of a property list, so NXOnDevice (a boolean) is not there: the launcher nxpack.py puts in tells it as well
    g.onDevice = [info[@"NXOnDevice"] boolValue] || is_file(join(contents, @"MacOS/nxnative-game"));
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

static NSString *games_dir(void) {
    NSString *above = parent_of(parent_of(NSBundle.mainBundle.bundlePath));
    return join(above.length > 1 ? above : NSHomeDirectory(), @"NxNative Games");
}

static NSArray<NxGame *> *all_games(void) {
    NSMutableDictionary *found = [NSMutableDictionary dictionary];
    NSString *home = parent_of(NSBundle.mainBundle.bundlePath);   // the folder this app lies in
    scan(home, 0, found);
    scan(join(home, @"Games"), 1, found);
    NSString *above = parent_of(home);
    if (above.length > 1) scan(above, 1, found);
    scan(games_dir(), 1, found);   // the games made ready here, each in its <title ID>_build
    return [found.allValues sortedArrayUsingComparator:^NSComparisonResult(NxGame *a, NxGame *b) {
        NSComparisonResult r = [a.name caseInsensitiveCompare:b.name];
        return r != NSOrderedSame ? r : [a.path caseInsensitiveCompare:b.path];
    }];
}

// ---- unpacking ----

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

static BOOL is_nup(NSString *p) { return [p.lowercaseString hasSuffix:@".nup"]; }
static BOOL is_package(NSString *p) {
    NSString *low = p.lowercaseString;
    return is_nup(p) || [low hasSuffix:@".nsp"] || [low hasSuffix:@".nsz"] || [low hasSuffix:@".xci"] || [low hasSuffix:@".xcz"];
}

// seen: the files already taken, since the phone's storage answers to "switch" and "Switch" alike
static void add_package(NSString *p, NSMutableArray<NSString *> *packages, NSMutableSet<NSString *> *seen) {
    struct stat st;
    if (stat(p.UTF8String, &st) || !S_ISREG(st.st_mode)) return;
    NSString *same = [NSString stringWithFormat:@"%lld:%lld", (long long)st.st_dev, (long long)st.st_ino];
    if ([seen containsObject:same]) return;
    [seen addObject:same];
    [packages addObject:p];
}

// A path as the player knows it: without the phone's own prefix
static NSString *short_path(NSString *p) {
    NSString *phone = @"/storage/emulated/0/";
    return [p hasPrefix:phone] ? [p substringFromIndex:phone.length] : p;
}

// The packages and key files in a folder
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
        if (!S_ISREG(st.st_mode) || (!key && !is_package(p)) || [p rangeOfString:@"\n"].location != NSNotFound) continue;
        if (key) { if (!keys[low]) keys[low] = p; continue; }
        add_package(p, packages, seen);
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

// A call of one of the two libraries, nxu_ of the unpacking one and nxt_ of the translating one; nil with the reason in why when the library is not there or does not load
static nxu_call unpack_call(const char *name, NSString **why) {
    static void *libs[2];
    const int which = !strncmp(name, "nxt_", 4);
    if (!libs[which]) libs[which] = dlopen(join(NSBundle.mainBundle.bundlePath, which ? @"Contents/Frameworks/libnxtranslate.dylib" : @"Contents/Frameworks/libnxunpack.dylib").UTF8String, RTLD_NOW | RTLD_LOCAL);
    void *f = libs[which] ? dlsym(libs[which], name) : NULL;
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

// What the rewriter does now (machlator/translate/nxwatch.py STEPS): "<step from 0> <module>"
static NSString *rewriting_step(const char *detail) {
    NSArray<NSString *> *steps = @[tr(@"looking for the engine's places", @"ищу места движка"), tr(@"reading all instructions", @"читаю все инструкции"),
                                   tr(@"jump tables", @"таблицы переходов"), tr(@"patching", @"вношу правки"), tr(@"waiting loops", @"циклы ожидания"), tr(@"writing", @"записываю")];
    const int n = atoi(detail);
    return [NSString stringWithFormat:tr(@"step %d of %d: %@", @"этап %d из %d: %@"), n + 1, (int)steps.count, n >= 0 && n < (int)steps.count ? steps[(NSUInteger)n] : @"?"];
}

// What nxnup.py says in a word, in the player's language; any other text as it is
static NSString *reason_text(NSString *text) {
    if ([text isEqualToString:@"cut"]) return tr(@"the file is cut short, copy it again", @"файл обрезан, скопируйте его заново");
    if ([text isEqualToString:@"profile"]) return tr(@"nxnative does not know this game yet", @"nxnative пока не знает эту игру");
    if ([text isEqualToString:@"programs"]) return tr(@"it consists of several programs that start one another, this does not work on the phone yet", @"она состоит из нескольких программ, запускающих друг друга, на телефоне это пока не работает");
    if ([text isEqualToString:@"32bit"]) return tr(@"a 32-bit game, this does not work on the phone yet", @"32-битная игра, на телефоне это пока не работает");
    if ([text isEqualToString:@"code"]) return tr(@"the file does not hold the game's code", @"в файле нет кода игры");
    return text.length ? text : @"?";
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
        case 9: return [text isEqualToString:@"cut"] ? reason_text(text) : [NSString stringWithFormat:tr(@"the file is damaged, copy it again (%@)", @"файл повреждён, скопируйте его заново (%@)"), text];
        default: return reason_text(text);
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
@property(copy) NSString *prodKeys, *titleKeys, *unpackingTitle;
@property BOOL choosing;   // the system's panel is open
@property(copy) NSArray<NSArray<NSString *> *> *found;   // the libraries' lines about them, split at tabs; one from a NUP file has more fields (F_FILE on)
@property(copy) NSArray<NSString *> *nups;               // the NUP files those lines count
@property(copy) NSArray<NSArray<NSString *> *> *toPrepare;   // the unpacked games' folders and names
@property(strong) NSDate *since;
@property(strong) NSProgressIndicator *bar;
@property(strong) NSTimer *timer;
@property(strong) NSMutableSet<NSString *> *describing;       // the games this start has written the list of settings for, or tried to
@property(strong) NxGame *setGame;                             // whose settings are shown
@property(copy) NSArray<NSArray<NSString *> *> *settings;      // its rows, split at tabs: the fields are those of nxsettings.py
@property(strong) NSMutableDictionary<NSString *, NSString *> *choices;   // what differs from the defaults
@end

enum { F_FILE = 8, F_PROGRAM, F_CONSOLE, F_NUP_FIELDS };   // machlator/translate/nxnup.py scan: the file's place in nups, the program's index, 1 or 2 for the console
enum { S_VAR, S_KIND, S_SECTION, S_DEFAULT, S_NEEDS, S_FIXED, S_LABEL, S_NOTE, S_VALUES };   // the fields of a row; from S_VALUES on: value=label
static NSString *before_eq(NSString *s) { NSRange r = [s rangeOfString:@"="]; return r.location == NSNotFound ? s : [s substringToIndex:r.location]; }
static NSString *after_eq(NSString *s) { NSRange r = [s rangeOfString:@"="]; return r.location == NSNotFound ? @"" : [s substringFromIndex:r.location + 1]; }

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
    for (NxGame *g in self.games) if (!g.problem) move_choices(g);
    if ([self describeNext]) return;
    NSMutableArray<NSString *> *unpacked = [NSMutableArray array];
    NSMutableArray<NSArray<NSString *> *> *prepare = [NSMutableArray array];   // the first lines of unpacked
    for (NSString *n in entries(games_dir())) {
        NSDictionary *d = [n hasSuffix:@"_build"] ? unpacked_info(join(games_dir(), n)) : nil;
        if (!d) continue;
        NSString *name = [d[@"name"] length] ? d[@"name"] : n, *folder = join(games_dir(), n);
        if ([d[@"state"] isEqualToString:@"ready"] && [d[@"app"] length] && is_dir(join(folder, d[@"app"]))) continue;   // among the games above
        if ([d[@"state"] isEqualToString:@"unpacked"] || [d[@"state"] isEqualToString:@"ready"]) {
            [unpacked insertObject:[NSString stringWithFormat:tr(@"%@ (%@): unpacked, its code is not prepared yet", @"%@ (%@): распакована, код ещё не подготовлен"), name, d[@"display"] ?: @""] atIndex:prepare.count];
            [prepare addObject:@[folder, name]];
        } else {
            [unpacked addObject:[NSString stringWithFormat:tr(@"%@: the unpacking was cut off, add it again", @"%@: распаковка прервалась, добавьте ещё раз"), name]];
        }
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
        [self label:text at:NSMakeRect(pad, y, 400, row - 12) in:v];
        NSButton *s = [self button:tr(@"Settings", @"Настройки") action:@selector(openSettings:) at:NSMakeRect(w - pad - 256, y, 124, row - 12) in:v];
        s.tag = (NSInteger)i;
        s.enabled = !g.problem;
        NSButton *b = [self button:tr(@"Play", @"Играть") action:@selector(play:) at:NSMakeRect(w - pad - 120, y, 120, row - 12) in:v];
        b.tag = (NSInteger)i;
        b.enabled = !g.problem;
    }
    self.toPrepare = prepare;
    for (NSUInteger i = 0; i < unpacked.count; i++, y -= row) {
        const BOOL can = i < prepare.count;
        [self label:unpacked[i] at:NSMakeRect(pad, y, can ? 520 : w - 2 * pad, row - 12) in:v];
        if (can) [self button:tr(@"Prepare", @"Подготовить") action:@selector(prepare:) at:NSMakeRect(w - pad - 150, y, 150, row - 12) in:v].tag = (NSInteger)i;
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
    for (NSString *s in unpacked) NSLog(@"NxNative:   %@", s);
    for (NxGame *g in self.games) NSLog(@"NxNative:   %@ %@ %@%@", g.titleID, g.version, g.path, g.problem ? [@" - " stringByAppendingString:g.problem] : @"");
}

// Writes what Machlator's library shows of a game into the next one that has nothing from this version; NO when there is none. The list of games comes after the last one
- (BOOL)describeNext {
    if (!self.describing) self.describing = [NSMutableSet set];
    for (NxGame *g in self.games) {
        if (g.problem || !g.onDevice || [self.describing containsObject:g.path] || described(g)) continue;
        [self.describing addObject:g.path];
        NSString *why = nil;
        NxJob *job = [NxJob new];
        job.call = unpack_call("nxt_settings", &why);
        job.args = [@[g.path, @"en", app_version()] componentsJoinedByString:@"\n"];
        __weak AppDelegate *me = self;
        job.done = ^(NxJob *j) {
            if (j.result) NSLog(@"NxNative: %@: no list of settings for Machlator: %@", g.titleID, j.text);
            me.busy = NO;
            [me reload:nil];
        };
        if (!job.call || !start_job(job)) { NSLog(@"NxNative: %@: no list of settings for Machlator: %@", g.titleID, why ?: @"no thread"); continue; }
        self.busy = YES;
        [self page:@[[NSString stringWithFormat:tr(@"Reading the settings of %@…", @"Читаю настройки: %@…"), g.name]] unpack:nil bar:NO buttons:@[]];
        return YES;
    }
    return NO;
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

- (NSArray *)backButtons { return @[@[tr(@"Back", @"Назад"), @"reload:"], @[tr(@"Choose files", @"Выбор файлов"), @"add:"]]; }

// The player's own choice, kept between runs: one file of keys, one folder of packages, single packages
- (NSString *)chosen:(NSString *)key { NSString *s = [NSUserDefaults.standardUserDefaults stringForKey:key]; return s.length ? s : nil; }
- (void)choose:(NSString *)value for:(NSString *)key {
    NSUserDefaults *d = NSUserDefaults.standardUserDefaults;
    if (value.length) [d setObject:value forKey:key]; else [d removeObjectForKey:key];
    [d synchronize];
}

// Fills packages, prodKeys and titleKeys. What the player chose goes first; the known places are searched only for what was not chosen
- (void)collect {
    NSString *dir = games_dir(), *home = parent_of(NSBundle.mainBundle.bundlePath), *phone = @"/storage/emulated/0";
    NSString *keyFile = [self chosen:@"KeysFile"], *folder = [self chosen:@"GamesFolder"], *files = [self chosen:@"GameFiles"];
    NSMutableArray *packages = [NSMutableArray array], *others = [NSMutableArray array];
    NSMutableDictionary *keys = [NSMutableDictionary dictionary];
    NSMutableSet *seen = [NSMutableSet set], *otherSeen = [NSMutableSet set];
    if (keyFile && is_file(keyFile)) {
        keys[@"prod.keys"] = keyFile;
        NSString *title = join(parent_of(keyFile), @"title.keys");
        if (is_file(title)) keys[@"title.keys"] = title;
    }
    if (folder) find_packages(folder, 4, packages, keys, seen);
    for (NSString *p in files ? [files componentsSeparatedByString:@"\n"] : @[]) add_package(p, packages, seen);
    const BOOL own = folder || files;
    NSMutableArray *into = own ? others : packages;
    NSMutableSet *intoSeen = own ? otherSeen : seen;
    if (!own || !keys[@"prod.keys"]) {
        find_packages(dir, 1, into, keys, intoSeen);
        find_packages(home, 1, into, keys, intoSeen);
        find_packages(phone, 0, into, keys, intoSeen);
        for (NSString *n in @[@"Download", @"NxNative", @"switch"]) find_packages(join(phone, n), 2, into, keys, intoSeen);
        find_packages(join(NSHomeDirectory(), @"Downloads"), 2, into, keys, intoSeen);
    }
    if (keyFile && !is_file(keyFile)) [keys removeObjectForKey:@"prod.keys"];   // not another file in silence: the page says that the chosen one is gone
    self.packages = packages;
    self.prodKeys = keys[@"prod.keys"];
    self.titleKeys = keys[@"title.keys"];
    NSLog(@"NxNative: add: %lu packages%@, prod.keys %@%@, title.keys %@", (unsigned long)packages.count, own ? @" (chosen by the player)" : @"",
          self.prodKeys ?: @"not found", keyFile ? @" (chosen by the player)" : @"", self.titleKeys ?: @"not found");
    for (NSString *p in packages) NSLog(@"NxNative:   %@", p);
}

- (void)add:(id)sender {
    (void)sender;
    if (self.busy || self.starting) return;
    [self setup:nil];
}

// The page of the choice: a line and its button each for the keys, the folder and single files, then what is ready. note: what the last choice came to, or nil
- (void)setup:(NSString *)note {
    NSString *dir = games_dir();
    mkdir(dir.UTF8String, 0755);
    if (!is_dir(dir)) {
        [self page:@[[NSString stringWithFormat:tr(@"The folder %@ cannot be made.", @"Не удаётся создать папку %@."), dir]] unpack:nil bar:NO buttons:@[@[tr(@"Back", @"Назад"), @"reload:"]]];
        return;
    }
    [self collect];
    NSString *keyFile = [self chosen:@"KeysFile"], *folder = [self chosen:@"GamesFolder"], *files = [self chosen:@"GameFiles"], *gone = tr(@"%@ is not there now", @"%@ сейчас недоступен");
    const NSUInteger nups = [self packages:YES].count, keyed = self.packages.count - nups;
    NSString *keyText = keyFile && !self.prodKeys ? [NSString stringWithFormat:gone, short_path(keyFile)] : self.prodKeys ? short_path(self.prodKeys)
                                                  : nups && !keyed ? tr(@"not found, NUP files need none", @"не найден, для файлов NUP не нужен") : tr(@"not found", @"не найден");
    NSString *folderText = !folder ? (files ? tr(@"not chosen", @"не выбрана") : tr(@"not chosen, the usual places are searched", @"не выбрана, ищу в обычных местах"))
                                   : is_dir(folder) ? short_path(folder) : [NSString stringWithFormat:tr(@"%@ is not there now", @"%@ сейчас недоступна"), short_path(folder)];
    NSString *fileText = files ? [NSString stringWithFormat:@"%lu", (unsigned long)[files componentsSeparatedByString:@"\n"].count] : tr(@"not chosen", @"не выбраны");
    NSArray<NSArray<NSString *> *> *rows = @[
        @[[NSString stringWithFormat:@"prod.keys: %@", keyText], tr(@"Choose the file", @"Выбрать файл"), @"chooseKeys:"],
        @[[NSString stringWithFormat:tr(@"Folder with games: %@", @"Папка с играми: %@"), folderText], tr(@"Choose the folder", @"Выбрать папку"), @"chooseFolder:"],
        @[[NSString stringWithFormat:tr(@"Single files: %@", @"Отдельные файлы: %@"), fileText], tr(@"Choose files", @"Выбрать файлы"), @"chooseFiles:"]];
    const BOOL ready = nups || (self.prodKeys && keyed), chosen = keyFile || folder || files;
    NSString *result = self.packages.count ? [NSString stringWithFormat:tr(@"Game files found: %lu", @"Файлов игр найдено: %lu"), (unsigned long)self.packages.count]
                                           : tr(@"No game files (NSP, NSZ, XCI, XCZ, NUP) were found.", @"Файлы игр (NSP, NSZ, XCI, XCZ, NUP) не найдены.");
    if (nups && keyed && !self.prodKeys) result = [result stringByAppendingString:tr(@", only the NUP files can be read without prod.keys", @", без prod.keys прочитаются только файлы NUP")];
    const CGFloat w = 720, row = 44, pad = 16, h = pad * 2 + row * (CGFloat)(rows.count + (note ? 3 : 2));
    NSView *v = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, w, h)];
    CGFloat y = h - pad - row;
    for (NSArray<NSString *> *r in rows) {
        [self label:r[0] at:NSMakeRect(pad, y, 480, row - 12) in:v];
        [self button:r[1] action:NSSelectorFromString(r[2]) at:NSMakeRect(w - pad - 190, y, 190, row - 12) in:v];
        y -= row;
    }
    if (note) {
        [self label:note at:NSMakeRect(pad, y, w - 2 * pad, row - 12) in:v];
        y -= row;
    }
    self.bar = nil;
    self.status = [self label:result at:NSMakeRect(pad, y, w - 2 * pad, row - 12) in:v];
    y -= row;
    [self button:tr(@"Back", @"Назад") action:@selector(reload:) at:NSMakeRect(pad, y, 180, row - 12) in:v];
    if (chosen) [self button:tr(@"Forget the choice", @"Сбросить выбор") action:@selector(forgetChoice:) at:NSMakeRect(pad + 196, y, 180, row - 12) in:v];
    NSButton *next = [self button:tr(@"Show the games", @"Показать игры") action:@selector(readPackages:) at:NSMakeRect(w - pad - 190, y, 190, row - 12) in:v];
    next.enabled = ready;
    self.window.contentView = v;
}

// The files found: the NUP files, or those that need the player's keys
- (NSArray<NSString *> *)packages:(BOOL)nup {
    NSMutableArray *some = [NSMutableArray array];
    for (NSString *p in self.packages) if (is_nup(p) == nup) [some addObject:p];
    return some;
}

// The system's own panel. done gets the paths, or nil when the player chose nothing
- (void)panel:(NSString *)message folders:(BOOL)folders many:(BOOL)many done:(void (^)(NSArray<NSString *> *))done {
    if (self.choosing) return;   // a second tap before the panel covers the window: Machlator answers a second panel "cancelled" at once, which reads as "no panel" below
    self.choosing = YES;
    NSOpenPanel *p = [NSOpenPanel openPanel];
    p.canChooseFiles = !folders;
    p.canChooseDirectories = folders;
    p.allowsMultipleSelection = many;
    p.message = message;
    NSDate *asked = [NSDate date];
    __weak AppDelegate *me = self;
    [p beginWithCompletionHandler:^(NSInteger answer) {
        me.choosing = NO;
        NSMutableArray<NSString *> *paths = [NSMutableArray array];
        if (answer == NSModalResponseOK)
            for (NSURL *u in p.URLs) if (u.path.length && [u.path rangeOfString:@"\n"].location == NSNotFound) [paths addObject:u.path];
        const double took = -asked.timeIntervalSinceNow;
        NSLog(@"NxNative: the panel answered %ld after %.1f s, %lu paths", (long)answer, took, (unsigned long)paths.count);
        if (paths.count) { done(paths); return; }
        // No one cancels that fast: a Machlator without a panel answers so by itself
        NSString *none = answer != NSModalResponseOK && took < 0.3
            ? [NSString stringWithFormat:tr(@"This Machlator cannot choose files yet: update it, or put them into %@.", @"Эта версия Machlator ещё не умеет выбирать файлы: обновите её или положите файлы в %@."), short_path(games_dir())] : nil;
        [me setup:none];
    }];
}

- (void)chooseKeys:(id)sender {
    (void)sender;
    __weak AppDelegate *me = self;
    [self panel:tr(@"Choose your prod.keys", @"Выберите свой prod.keys") folders:NO many:NO done:^(NSArray<NSString *> *paths) {
        struct stat st;
        if (stat([paths[0] UTF8String], &st) || !S_ISREG(st.st_mode) || st.st_size > 4 << 20) {   // a few hundred lines of text: a package picked by mistake would be read whole
            [me setup:[NSString stringWithFormat:tr(@"%@ is not a file of keys.", @"%@: это не файл ключей."), short_path(paths[0])]];
            return;
        }
        [me choose:paths[0] for:@"KeysFile"];
        [me setup:nil];
    }];
}

- (void)chooseFolder:(id)sender {
    (void)sender;
    __weak AppDelegate *me = self;
    [self panel:tr(@"Choose the folder with your games", @"Выберите папку с играми") folders:YES many:NO done:^(NSArray<NSString *> *paths) {
        [me choose:paths[0] for:@"GamesFolder"];
        [me setup:nil];
    }];
}

// Adds to the files chosen before: a game, its update and its DLC can lie in different folders
- (void)chooseFiles:(id)sender {
    (void)sender;
    __weak AppDelegate *me = self;
    [self panel:tr(@"Choose the game, its update and its DLC", @"Выберите игру, её обновление и DLC") folders:NO many:YES done:^(NSArray<NSString *> *paths) {
        NSString *was = [me chosen:@"GameFiles"], *wrong = nil;
        NSMutableArray<NSString *> *all = [NSMutableArray array];
        if (was) [all addObjectsFromArray:[was componentsSeparatedByString:@"\n"]];
        for (NSString *p in paths) {
            if (!is_package(p)) wrong = p;
            else if (![all containsObject:p]) [all addObject:p];
        }
        [me choose:[all componentsJoinedByString:@"\n"] for:@"GameFiles"];
        [me setup:wrong ? [NSString stringWithFormat:tr(@"%@ is not an NSP, NSZ, XCI, XCZ or NUP file.", @"%@: это не NSP, NSZ, XCI, XCZ или NUP."), short_path(wrong)] : nil];
    }];
}

- (void)forgetChoice:(id)sender {
    (void)sender;
    for (NSString *k in @[@"KeysFile", @"GamesFolder", @"GameFiles"]) [self choose:nil for:k];
    [self setup:nil];
}

// Each library reads its own kind of file, one after the other
- (void)readPackages:(id)sender {
    (void)sender;
    NSArray *keyed = self.prodKeys ? [self packages:NO] : @[];
    self.nups = [self packages:YES];
    if (self.busy || !(keyed.count + self.nups.count)) return;
    [self page:@[tr(@"Reading the game files…", @"Читаю файлы игр…")] unpack:nil bar:NO buttons:@[]];
    __weak AppDelegate *me = self;
    void (^rest)(NxJob *) = ^(NxJob *first) {
        if (!me.nups.count) { [me scanned:first ? @[first] : @[]]; return; }
        NSMutableArray *args = [NSMutableArray arrayWithObject:[me logFile]];
        [args addObjectsFromArray:me.nups];
        [me run:"nxt_nup_scan" with:args done:^(NxJob *job) { [me scanned:first ? @[first, job] : @[job]]; }];
    };
    if (keyed.count) [self run:"nxu_scan" with:[self keyArgs:@[]] done:rest]; else rest(nil);
}

- (NSString *)logFile { return join(games_dir(), @"unpack-log.txt"); }

// What a call of the unpacking library takes: the log, the keys, what the call takes itself, the packages
- (NSArray<NSString *> *)keyArgs:(NSArray<NSString *> *)more {
    NSMutableArray *args = [NSMutableArray arrayWithObjects:[self logFile], self.prodKeys, self.titleKeys ?: @"-", nil];
    [args addObjectsFromArray:more];
    [args addObjectsFromArray:[self packages:NO]];
    return args;
}

// One of the libraries' calls on a thread of its own
- (void)run:(const char *)name with:(NSArray<NSString *> *)args done:(void (^)(NxJob *))done {
    NSString *why = nil;
    NxJob *job = [NxJob new];
    job.call = unpack_call(name, &why);
    job.args = [args componentsJoinedByString:@"\n"];
    job.done = done;
    self.busy = YES;
    if (job.call && start_job(job)) return;
    job.result = -1;
    job.text = why ?: tr(@"no thread could be started", @"не удалось запустить поток");
    done(job);
}

- (void)scanned:(NSArray<NxJob *> *)jobs {
    self.busy = NO;
    NSMutableArray *found = [NSMutableArray array], *lines = [NSMutableArray array], *rows = [NSMutableArray array];
    NSMutableDictionary *unpack = [NSMutableDictionary dictionary];
    for (NxJob *job in jobs) {   // one library's trouble leaves the other's games
        if (!job.result) { [rows addObjectsFromArray:[job.text componentsSeparatedByString:@"\n"]]; continue; }
        NSLog(@"NxNative: the packages could not be read: %d %@", job.result, job.text);
        [lines addObject:[NSString stringWithFormat:tr(@"The game files could not be read: %@", @"Не удалось прочитать файлы игр: %@"), failure_text(job.result, job.text)]];
    }
    for (NSString *line in rows) {
        NSArray<NSString *> *f = [line componentsSeparatedByString:@"\t"];
        if (f.count >= 3 && [f[0] isEqualToString:@"bad"]) {
            [lines addObject:[NSString stringWithFormat:tr(@"%@ was not read: %@", @"%@ не прочитан: %@"), f[1], reason_text(f[2])]];
        } else if (f.count >= 8 && [f[0] isEqualToString:@"game"]) {
            NSString *name = f[2].length ? f[2] : f[1], *why = f[7];
            const BOOL nup = f.count >= F_NUP_FIELDS;
            if (nup) name = [name stringByAppendingString:[f[F_CONSOLE] isEqualToString:@"2"] ? @", Switch 2" : @", Switch 1"];   // one file can hold the game for both
            if (nup && why.length) {
                [lines addObject:[NSString stringWithFormat:@"%@: %@", name, reason_text(why)]];
            } else if ([why isEqualToString:@"base"]) {
                [lines addObject:[NSString stringWithFormat:tr(@"%@: only an update or DLC, the base game's file is missing", @"%@: только обновление или DLC, нет файла самой игры"), name]];
            } else if (why.length) {
                [lines addObject:[NSString stringWithFormat:@"%@: %@", name, failure_text(4, why)]];
            } else {
                NSDictionary *was = unpacked_info(join(games_dir(), [f[1] stringByAppendingString:@"_build"]));
                unpack[@(lines.count)] = @(found.count);
                [lines addObject:[NSString stringWithFormat:tr(@"%@ (%@), DLC: %@, up to %@%@", @"%@ (%@), DLC: %@, займёт до %@%@"), name, f[3], f[5], size_text(f[6].longLongValue),
                                  [was[@"state"] isEqualToString:@"unpacked"] || [was[@"state"] isEqualToString:@"ready"] ? tr(@", already unpacked", @", уже распакована") : @""]];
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
    self.unpackingTitle = f[1];
    NSDate *from = [NSDate date];
    __weak AppDelegate *me = self;
    NSString *space = [NSString stringWithFormat:@"%lld", free_bytes(dir)];
    const NSUInteger file = f.count >= F_NUP_FIELDS ? (NSUInteger)atoi(f[F_FILE].UTF8String) : NSNotFound;
    const BOOL nup = file < self.nups.count;
    [self run:nup ? "nxt_nup_unpack" : "nxu_unpack" with:nup ? @[[self logFile], self.nups[file], f[1], dir, space] : [self keyArgs:@[f[1], dir, space]] done:^(NxJob *job) {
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
        case 10: {   // detail: the step's number and the module
            const int s = (int)-self.since.timeIntervalSinceNow;
            const double part = total > 0 ? 100.0 * (double)done / (double)total : 0;
            self.status.stringValue = [NSString stringWithFormat:tr(@"Rewriting the code: %.0f%%, %@, %d:%02d", @"Переписываю код: %.0f%%, %@, прошло %d:%02d"),
                                       part, rewriting_step(g_progress.detail), s / 60, s % 60];
            self.bar.doubleValue = part;
            return;
        }
        case 11: what = tr(@"Putting the game together", @"Собираю игру"); break;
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
    if (!job.result) {   // the folder is the library's own answer: its last line
        NSString *folder = nil;
        for (NSString *n in entries(games_dir())) {
            NSDictionary *d = [n hasSuffix:@"_build"] ? unpacked_info(join(games_dir(), n)) : nil;
            if ([d[@"state"] isEqualToString:@"unpacked"] && [(NSString *)d[@"title"] isEqualToString:self.unpackingTitle ?: @""]) folder = join(games_dir(), n);
        }
        if (folder) { [self prepareGame:folder name:name]; return; }
    }
    NSString *line = job.result ? [NSString stringWithFormat:tr(@"%@ was not unpacked: %@", @"%@ не распакована: %@"), name, failure_text(job.result, job.text)]
                                : [NSString stringWithFormat:tr(@"%@ is unpacked, it took %.0f s.", @"%@ распакована за %.0f с."), name, seconds];
    [self page:@[line, [NSString stringWithFormat:tr(@"Folder: %@", @"Папка: %@"), games_dir()]] unpack:nil bar:NO buttons:self.backButtons];
}

- (void)prepare:(NSButton *)b {
    const NSInteger i = b.tag;
    if (self.busy || self.starting || i < 0 || (NSUInteger)i >= self.toPrepare.count) return;
    [self prepareGame:self.toPrepare[(NSUInteger)i][0] name:self.toPrepare[(NSUInteger)i][1]];
}

// The code of an unpacked game, on a thread of its own like the unpacking
- (void)prepareGame:(NSString *)folder name:(NSString *)name {
    NSLog(@"NxNative: preparing %@, %lld bytes free", folder, free_bytes(folder));
    [self page:@[[NSString stringWithFormat:tr(@"Preparing %@. A large game takes many minutes; keep this window open.", @"Подготавливаю %@. Большая игра займёт много минут, не закрывайте это окно."), name], tr(@"Starting…", @"Начинаю…")]
        unpack:nil bar:YES buttons:@[@[tr(@"Stop", @"Остановить"), @"stopUnpacking:"]]];
    NSString *why = nil;
    NxJob *job = [NxJob new];
    job.call = unpack_call("nxt_prepare", &why);
    job.args = [@[folder, join(NSBundle.mainBundle.bundlePath, @"Contents/Resources/engine/nxnative-game"), g_russian ? @"ru" : @"en-US", app_version()] componentsJoinedByString:@"\n"];
    self.since = [NSDate date];
    __weak AppDelegate *me = self;
    job.done = ^(NxJob *j) { [me prepared:j name:name]; };
    self.busy = YES;
    if (job.call && start_job(job)) {
        self.timer = [NSTimer scheduledTimerWithTimeInterval:0.5 target:self selector:@selector(progress:) userInfo:nil repeats:YES];
        return;
    }
    job.result = -1;
    job.text = why ?: tr(@"no thread could be started", @"не удалось запустить поток");
    job.done(job);
}

- (void)prepared:(NxJob *)job name:(NSString *)name {
    self.busy = NO;
    [self.timer invalidate];
    self.timer = nil;
    const double took = -self.since.timeIntervalSinceNow;
    NSLog(@"NxNative: preparing ended after %.0f s: %d %@", took, job.result, job.text);
    if (job.result) {
        NSString *reason = job.result == 6 || job.result == 7 ? failure_text(job.result, @"") : job.text;
        [self page:@[[NSString stringWithFormat:tr(@"%@ was not prepared: %@", @"%@ не подготовлена: %@"), name, reason]] unpack:nil bar:NO buttons:@[@[tr(@"Back", @"Назад"), @"reload:"]]];
        return;
    }
    NSMutableArray *lines = [NSMutableArray arrayWithObject:[NSString stringWithFormat:tr(@"%@ is ready, it took %.0f s.", @"%@ готова, это заняло %.0f с."), name, took]];
    if ([job.text hasSuffix:@"\nuntried"]) [lines addObject:tr(@"nxnative was not tried with this version of the game: it may not work.", @"Именно эту версию игры nxnative не проверял: она может не заработать.")];
    if ([job.text rangeOfString:@"\nodd"].location != NSNotFound)
        [lines addObject:tr(@"Some of its files were damaged before the NUP file was made: parts of the game may be missing.", @"Часть файлов игры была повреждена ещё до создания файла NUP: чего-то в игре может не хватать.")];
    [lines addObject:tr(@"Its shaders are translated while it runs: the first loading is long and new places stutter, later starts are faster.", @"Шейдеры переводятся во время игры: первая загрузка долгая и в новых местах будут подтормаживания, дальше быстрее.")];
    [self page:lines unpack:nil bar:NO buttons:@[@[tr(@"To the games", @"К играм"), @"reload:"]]];
}

// ---- a game's settings ----

- (void)openSettings:(NSButton *)b {
    const NSInteger i = b.tag;
    if (self.busy || self.starting || i < 0 || (NSUInteger)i >= self.games.count) return;
    NxGame *g = self.games[(NSUInteger)i];
    [self page:@[[NSString stringWithFormat:tr(@"Reading the settings of %@…", @"Читаю настройки: %@…"), g.name]] unpack:nil bar:NO buttons:@[]];
    NSString *why = nil;
    NxJob *job = [NxJob new];
    job.call = unpack_call("nxt_settings", &why);
    job.args = [@[g.path, g_russian ? @"ru" : @"en"] componentsJoinedByString:@"\n"];
    __weak AppDelegate *me = self;
    job.done = ^(NxJob *j) { [me gotSettings:j of:g]; };
    self.busy = YES;
    if (job.call && start_job(job)) return;
    job.result = -1;
    job.text = why ?: tr(@"no thread could be started", @"не удалось запустить поток");
    job.done(job);
}

- (void)gotSettings:(NxJob *)job of:(NxGame *)g {
    self.busy = NO;
    NSMutableArray *rows = [NSMutableArray array];
    if (!job.result)
        for (NSString *line in [job.text componentsSeparatedByString:@"\n"]) {
            NSArray<NSString *> *f = [line componentsSeparatedByString:@"\t"];
            if (f.count > S_VALUES) [rows addObject:f];
        }
    NSLog(@"NxNative: %@ has %lu settings%@", g.titleID, (unsigned long)rows.count, job.result ? [@": " stringByAppendingString:job.text] : @"");
    if (!rows.count) {
        [self page:@[[NSString stringWithFormat:tr(@"The settings of %@ could not be read: %@", @"Не удалось прочитать настройки %@: %@"), g.name, job.text.length ? job.text : @"?"]]
            unpack:nil bar:NO buttons:@[@[tr(@"Back", @"Назад"), @"reload:"]]];
        return;
    }
    self.setGame = g;
    self.settings = rows;
    self.choices = [NSMutableDictionary dictionary];
    for (NSString *line in [choices_of(g) ?: @"" componentsSeparatedByString:@"\n"]) {
        // Only what the game still offers: an update of the game or of nxnative can take a value away
        for (NSArray<NSString *> *f in rows)
            if ([f[S_VAR] isEqualToString:before_eq(line)])
                for (NSUInteger k = S_VALUES; k < f.count; k++) if ([before_eq(f[k]) isEqualToString:after_eq(line)]) self.choices[f[S_VAR]] = after_eq(line);
    }
    [self showSettings:nil];
}

// The value the game would start with
- (NSString *)valueOf:(NSArray<NSString *> *)f { return f[S_FIXED].length ? f[S_FIXED] : self.choices[f[S_VAR]] ?: f[S_DEFAULT]; }

- (BOOL)isShown:(NSArray<NSString *> *)f {
    if (!f[S_NEEDS].length) return YES;
    for (NSArray<NSString *> *parent in self.settings)
        if ([parent[S_VAR] isEqualToString:before_eq(f[S_NEEDS])]) return [[self valueOf:parent] isEqualToString:after_eq(f[S_NEEDS])];
    return YES;   // as docs/frontends.md has it: a row whose parent this game does not have
}

// A row each, under the headings of nxnative's list. A long page scrolls: Machlator does that itself
- (void)showSettings:(NSString *)note {
    const CGFloat w = 720, row = 44, small = 28, pad = 16;
    NSString *kept = tr(@"set by a line of the game's env.txt", @"задано строкой в env.txt игры"), *section = @"";
    CGFloat h = pad * 2 + row * 3;
    for (NSArray<NSString *> *f in self.settings) {
        if (![self isShown:f]) continue;
        if (![section isEqualToString:f[S_SECTION]]) { h += row; section = f[S_SECTION]; }
        h += row + (f[S_NOTE].length || f[S_FIXED].length ? small : 0);
    }
    NSView *v = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, w, h)];
    CGFloat y = h - pad - row;
    [self label:[NSString stringWithFormat:tr(@"Settings: %@", @"Настройки: %@"), self.setGame.name] at:NSMakeRect(pad, y, w - 2 * pad, row - 12) in:v].font = [NSFont boldSystemFontOfSize:17];
    y -= row;
    section = @"";
    for (NSUInteger i = 0; i < self.settings.count; i++) {
        NSArray<NSString *> *f = self.settings[i];
        if (![self isShown:f]) continue;
        if (![section isEqualToString:f[S_SECTION]]) {
            section = f[S_SECTION];
            [self label:section at:NSMakeRect(pad, y, w - 2 * pad, row - 12) in:v].font = [NSFont boldSystemFontOfSize:15];
            y -= row;
        }
        NSString *value = [self valueOf:f];
        NSControl *c = nil;
        if ([f[S_KIND] isEqualToString:@"toggle"]) {
            NSButton *box = [NSButton checkboxWithTitle:f[S_LABEL] target:self action:@selector(settingChanged:)];
            box.frame = NSMakeRect(pad, y, w - 2 * pad, row - 12);
            box.state = [value isEqualToString:before_eq(f[S_VALUES])] ? NSControlStateValueOn : NSControlStateValueOff;
            c = box;
        } else {
            [self label:f[S_LABEL] at:NSMakeRect(pad, y, 360, row - 12) in:v];
            NSPopUpButton *list = [[NSPopUpButton alloc] initWithFrame:NSMakeRect(w - pad - 312, y, 312, row - 12) pullsDown:NO];
            for (NSUInteger k = S_VALUES; k < f.count; k++) {
                [list addItemWithTitle:after_eq(f[k])];
                if ([before_eq(f[k]) isEqualToString:value]) [list selectItemAtIndex:(NSInteger)(k - S_VALUES)];
            }
            list.target = self;
            list.action = @selector(settingChanged:);
            c = list;
        }
        c.tag = (NSInteger)i;
        c.enabled = !f[S_FIXED].length;
        [v addSubview:c];
        y -= row;
        if (f[S_NOTE].length || f[S_FIXED].length) {
            y += row - small;
            [self label:f[S_FIXED].length ? kept : f[S_NOTE] at:NSMakeRect(pad, y, w - 2 * pad, small - 6) in:v].font = [NSFont systemFontOfSize:11];
            y -= row;
        }
    }
    self.status = [self label:note ?: tr(@"Changes count from the game's next start.", @"Изменения действуют со следующего запуска игры.") at:NSMakeRect(pad, y, w - 2 * pad, row - 12) in:v];
    y -= row;
    [self button:tr(@"Back", @"Назад") action:@selector(reload:) at:NSMakeRect(pad, y, 180, row - 12) in:v];
    [self button:tr(@"As the game has it", @"Сбросить всё") action:@selector(resetSettings:) at:NSMakeRect(pad + 196, y, 180, row - 12) in:v].enabled = self.choices.count > 0;
    self.window.contentView = v;
}

- (void)settingChanged:(NSControl *)c {
    const NSInteger i = c.tag;
    if (i < 0 || (NSUInteger)i >= self.settings.count) return;
    NSArray<NSString *> *f = self.settings[(NSUInteger)i];
    NSUInteger at = S_VALUES;
    if ([f[S_KIND] isEqualToString:@"toggle"]) at += ((NSButton *)c).state == NSControlStateValueOn ? 0 : 1;
    else {
        const NSInteger k = ((NSPopUpButton *)c).indexOfSelectedItem;
        if (k < 0) return;
        at += (NSUInteger)k;
    }
    if (f[S_FIXED].length || at >= f.count) return;
    NSString *value = before_eq(f[at]);
    const NSUInteger before = self.choices.count;
    if ([value isEqualToString:f[S_DEFAULT]]) [self.choices removeObjectForKey:f[S_VAR]]; else self.choices[f[S_VAR]] = value;
    NSString *trouble = [self keepSettings];
    BOOL again = trouble || !before != !self.choices.count;   // the page anew only when it looks different: another row, or the reset button
    for (NSArray<NSString *> *other in self.settings) if ([before_eq(other[S_NEEDS]) isEqualToString:f[S_VAR]]) again = YES;
    if (again) [self showSettings:trouble];
}

- (void)resetSettings:(id)sender {
    (void)sender;
    [self.choices removeAllObjects];
    [self showSettings:[self keepSettings]];
}

// Into the game's env.txt; nil, or what went wrong
- (NSString *)keepSettings {
    NSMutableArray<NSString *> *lines = [NSMutableArray array];
    for (NSArray<NSString *> *f in self.settings) if (self.choices[f[S_VAR]]) [lines addObject:[NSString stringWithFormat:@"%@=%@", f[S_VAR], self.choices[f[S_VAR]]]];
    NSLog(@"NxNative: settings of %@: %@", self.setGame.titleID, lines.count ? [lines componentsJoinedByString:@" "] : @"the game's own");
    return give_choices(self.setGame, [lines componentsJoinedByString:@"\n"]) ? nil : tr(@"The game's folder cannot be written to: the choice will not count.", @"В папку игры не удаётся записать: выбор не подействует.");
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
    if (!why && !give_choices(g, choices_of(g))) why = tr(@"its folder cannot be written to", @"в её папку не удаётся записать");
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
            BOOL ok = unpack_call("nxu_scan", &why) && unpack_call("nxu_unpack", &why);
            nxu_call prepare = ok ? unpack_call("nxt_prepare", &why) : NULL, settings = ok ? unpack_call("nxt_settings", &why) : NULL, nup = ok ? unpack_call("nxt_nup_scan", &why) : NULL;
            char out[512] = "";
            if (ok) ok = prepare && settings && nup && unpack_call("nxt_nup_unpack", &why) && prepare("/nowhere\n-\nen-US", out, sizeof out, NULL) == 1 && settings("/nowhere\nen", out, sizeof out, NULL) == 1
                       && nup("/nowhere", out, sizeof out, NULL) == 2;   // Python started and its own code answered; the last one: with its zstd and LZ4 there
            printf("%s\n", ok ? "both libraries are there" : why ? why.UTF8String : out);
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
