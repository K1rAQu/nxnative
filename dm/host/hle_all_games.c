// One host for every game (machlator/profile_table.py): which profile this run uses. Empty in a host built for one game.
#define DM_GAME_TABLE_IMPL
#include "dm.h"
#ifdef DM_GAME_ALL
#include <CoreFoundation/CoreFoundation.h>
#include <crt_externs.h>
#include <stdatomic.h>
#include <strings.h>

static const dm_game_t *find_title(const char *title) {
    for (size_t i = 0; i < sizeof dm_games / sizeof *dm_games; i++) if (!strcasecmp(dm_games[i].id, title)) return &dm_games[i];
    return NULL;
}

// The game's title ID: DM_TITLE, else the DMTitleID the packer wrote into the app this host lies in
static int title_of_run(char *out, size_t n) {
    const char *e = getenv("DM_TITLE");
    if (e && *e) { snprintf(out, n, "%s", e); return 1; }
    CFBundleRef b = CFBundleGetMainBundle();
    CFTypeRef t = b ? CFBundleGetValueForInfoDictionaryKey(b, CFSTR("DMTitleID")) : NULL;
    return t && CFGetTypeID(t) == CFStringGetTypeID() && CFStringGetCString((CFStringRef)t, out, (CFIndex)n, kCFStringEncodingUTF8) && *out;
}

// Threads may ask at once; each finds the same entry
const dm_game_t *dm_game_cur(void) {
    static const dm_game_t *_Atomic cur;
    const dm_game_t *g = atomic_load_explicit(&cur, memory_order_acquire);
    if (g) return g;
    char title[64] = "";
    if (title_of_run(title, sizeof title)) {
        g = find_title(title);
        if (!g) die("no profile for title %s among this host's %zu games", title, sizeof dm_games / sizeof *dm_games);
        LOG("profile: %s (%s), one of this host's %zu games", g->id, g->name, sizeof dm_games / sizeof *dm_games);
    } else {
        // The build's own check of the host names no game (dm/host/Makefile: dmhost --check-tables)
        char **argv = *_NSGetArgv();
        if (*_NSGetArgc() != 2 || strcmp(argv[1], "--check-tables")) die("this host runs every game: name one with DM_TITLE=<title ID>, or start it from the game's app");
        g = &dm_games[0];
    }
    atomic_store_explicit(&cur, g, memory_order_release);
    return g;
}
#endif
