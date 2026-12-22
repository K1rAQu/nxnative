// The program of a game NxNative made ready on the device: the environment dm/mac/launcher.c gives the engine, then the engine in this one's place (Machlator starts no second process).
// It has no settings window. env.txt beside the save sets any variable, as with nxnative's own launcher.
//
// Contents/Resources/nxnative.txt names NxNative's own Contents folder: the shader translator stays there. NxNative writes it at every start of the game.
#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

extern char **environ;

static void mkdirs(char *p) {
    for (char *s = p + 1; *s; s++) if (*s == '/') { *s = 0; mkdir(p, 0755); *s = '/'; }
    mkdir(p, 0755);
}

static int there(const char *p) { struct stat st; return !stat(p, &st); }

static void set_path(const char *key, const char *folder, const char *rest, int must) {
    char p[PATH_MAX];
    if (snprintf(p, sizeof p, "%s/%s", folder, rest) >= (int)sizeof p) return;
    if (!must || there(p)) setenv(key, p, 0);
}

// The first line of a file, without its end
static int first_line(const char *folder, const char *name, char *out, size_t size) {
    char p[PATH_MAX]; snprintf(p, sizeof p, "%s/%s", folder, name);
    FILE *f = fopen(p, "r");
    out[0] = 0;
    if (!f) return 0;
    if (!fgets(out, (int)size, f)) out[0] = 0;
    fclose(f);
    out[strcspn(out, "\r\n")] = 0;
    return out[0] != 0;
}

static void env_file(const char *folder) {   // KEY=VALUE lines; # starts a comment, and what is set already stays
    char p[PATH_MAX], line[4096]; snprintf(p, sizeof p, "%s/env.txt", folder);
    FILE *f = fopen(p, "r");
    if (!f) return;
    while (fgets(line, sizeof line, f)) {
        line[strcspn(line, "\r\n")] = 0;
        char *eq = strchr(line, '=');
        if (line[0] == '#' || !eq || eq == line) continue;
        *eq = 0;
        if (!getenv(line)) fprintf(stderr, "launcher: %s=%s\n", line, eq + 1);
        setenv(line, eq + 1, 0);
    }
    fclose(f);
}

int main(void) {
    char self[PATH_MAX], c[PATH_MAX], res[PATH_MAX + 32], dm[PATH_MAX + 40], host[PATH_MAX + 32], sup[PATH_MAX], app[PATH_MAX], title[64], lang[32];
    uint32_t n = sizeof self;
    if (_NSGetExecutablePath(self, &n) || !realpath(self, c)) return 1;
    for (int i = 0; i < 2; i++) { char *s = strrchr(c, '/'); if (!s) return 1; *s = 0; }   // .../Contents
    snprintf(res, sizeof res, "%s/Resources", c); snprintf(dm, sizeof dm, "%s/dm", res); snprintf(host, sizeof host, "%s/MacOS/dmhost", c);
    const char *home = getenv("HOME");
    if (!home || !*home || !first_line(dm, "title.txt", title, sizeof title) || strchr(title, '/')) { fprintf(stderr, "[RED] launcher: no home folder, or no title.txt in %s\n", dm); return 1; }
    if (snprintf(sup, sizeof sup, "%s/Library/Application Support/nxnative/%s", home, title) >= (int)sizeof sup) return 1;
    char sub[PATH_MAX + 16];
    snprintf(sub, sizeof sub, "%s/save", sup); mkdirs(sub);
    snprintf(sub, sizeof sub, "%s/temp", sup); mkdirs(sub);
    env_file(sup); env_file(dm);
    setenv("DM_TITLE", title, 0); setenv("DM_ROOT", sup, 0);
    set_path("DM_SAVE", sup, "save", 0); set_path("DM_TEMP", sup, "temp", 0); set_path("DM_NVN_MISSING_KEYS", sup, "shader_missing.txt", 0);
    set_path("DM_SYSTEM_DIR", home, "Library/Application Support/nxnative/system", 0);
    set_path("DM_ALBUM_DIR", home, "Pictures/nxnative", 0);
    set_path("DM_ROMFS", c, "PlugIns/GameData.bundle/Contents/Resources/romfs.img", 0);
    set_path("DM_MSL_DIR", c, "PlugIns/ShaderLibraries.bundle/Contents/Resources/msl", 0);
    set_path("DM_AOC_DIR", c, "PlugIns/AddOnContent.bundle/Contents/Resources/aoc", 1);
    set_path("DM_FONT_DIR", dm, "font", 0); set_path("DM_NVN_SHMAP", dm, "shader_map.tsv", 0);
    set_path("DM_CONTROL_NACP", res, "control.nacp", 1);
    if (first_line(dm, "language.txt", lang, sizeof lang)) setenv("DM_LANG", lang, 0);
    setenv("DM_WINDOW", "1", 0); setenv("DM_AUDIO", "1", 0);
    if (first_line(res, "nxnative.txt", app, sizeof app)) set_path("DM_NVN_RUNTIME_LIBRARY", app, "Frameworks/libnxtranslate.dylib", 1);
    if (!getenv("DM_NVN_RUNTIME_LIBRARY")) fprintf(stderr, "[RED] launcher: no shader translator (NxNative moved or removed: start the game from it)\n");
    char *argv[16] = {host, dm}; int argn = 2;
    static char names[8][64];
    char p[PATH_MAX + 64]; snprintf(p, sizeof p, "%s/modules.txt", dm);
    FILE *f = fopen(p, "r");
    while (f && argn < 10 && fgets(names[argn - 2], sizeof names[0], f)) {
        names[argn - 2][strcspn(names[argn - 2], "\r\n")] = 0;
        if (names[argn - 2][0]) { argv[argn] = names[argn - 2]; argn++; }
    }
    if (f) fclose(f);
    if (chdir(sup)) { fprintf(stderr, "[RED] launcher: cannot enter %s: %s\n", sup, strerror(errno)); return 1; }
    fprintf(stderr, "launcher: %s, %d modules, %s\n", title, argn - 2, host);
    fflush(NULL);
    execve(host, argv, environ);
    fprintf(stderr, "[RED] launcher: cannot start %s: %s\n", host, strerror(errno));
    return 1;
}
