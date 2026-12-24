// Unreal console variables found by their registered names, and the texture streaming pool the profile's ue_texture_pool raises.
// The rewriter finds each TAutoConsoleVariable the host may write in main (dm/tools/ue_cvar.py: its static constructor's registration, in any Unreal 4 / 5 build) and names it in main's
// fixups (UE_CVAR:<name>); the object holds at +0x10 the pointer to the variable's value, the game thread's copy, then the render thread's. Called on every present (hle_nvn.c)
#include "hle.h"
#include <mach/mach.h>
#include <TargetConditionals.h>

static int rd(uint64_t a, void *out, size_t n) { vm_size_t got = 0; return a >= 0x1000 && vm_read_overwrite(mach_task_self(), (vm_address_t)a, n, (vm_address_t)out, &got) == KERN_SUCCESS && got == n; }

// main's offset of the TAutoConsoleVariable registered under `name`, 0 if the rewriter found none (not an Unreal main, not one of ue_cvar.py's NAMES, or registered at two objects)
uint64_t dm_ue_cvar(const char *name) {
    for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "main"))
        for (int k = 0; k < g_mod[i].n_ue_cvar; k++) if (!strcmp(g_mod[i].ue_cvar[k].name, name)) return g_mod[i].ue_cvar[k].off;
    return 0;
}

static void quality_tick(void);
// ue_texture_pool: r.Streaming.PoolSize, the megabytes Unreal's texture streamer keeps resident; past it the streamer drops the top mips of the textures in view. The game's
// device profile sets it (DRAGON QUEST VII Reimagined: 200 on the Switch, 1000 on Windows) and the streaming manager reads it again whenever it changes. The host raises a smaller
// value the game sets to the target, whenever the game sets it back; a larger one, or -1 (no pool size: the engine sizes its pool otherwise), stays. The profile key applies on the
// Mac; on iOS only DM_UE_TEXTURE_POOL turns it on (Documents/env.txt), until an iPhone run shows the memory fits. DM_UE_TEXTURE_POOL=0 leaves the game's value
void dm_ue_cvar_tick(void) {
    static int state = -1, target, nlog; static uint64_t obj_off; static const char *src;
    quality_tick();
    if (!state) return;
    if (state < 0) {
        state = 0;
        const char *e = getenv("DM_UE_TEXTURE_POOL");
        target = e ? atoi(e) : TARGET_OS_IPHONE ? 0 : DM_GAME_UE_TEXTURE_POOL; src = e ? "DM_UE_TEXTURE_POOL" : "game profile ue_texture_pool";
        if (target <= 0) { if (DM_GAME_UE_TEXTURE_POOL) LOG("main: Unreal r.Streaming.PoolSize left as the game sets it (%s)", e ? src : "iOS without DM_UE_TEXTURE_POOL"); return; }
        obj_off = dm_ue_cvar("r.Streaming.PoolSize");
        if (!obj_off) { LOG("[RED] main: Unreal r.Streaming.PoolSize not found in main by the rewriter (ue_cvar.py; %s %d MB not applied)", src, target); return; }
        LOG("main: Unreal r.Streaming.PoolSize at main+%#llx, raised to %d MB (%s)", (unsigned long long)obj_off, target, src);
        state = 1;
    }
    uint8_t *base = NULL;
    for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "main")) base = g_mod[i].base;
    uint64_t val;
    if (!base || !rd((uint64_t)(uintptr_t)(base + obj_off + 0x10), &val, sizeof val) || !val) return;   // not created yet
    for (int c = 0; c < 2; c++) {
        int32_t cur, *p = (int32_t *)(uintptr_t)(val + 4 * (uint64_t)c);
        if (!rd((uint64_t)(uintptr_t)p, &cur, sizeof cur) || cur <= 0 || cur >= target) continue;
        dm_guest_write_prepare(p, sizeof *p); __atomic_store_n(p, target, __ATOMIC_RELAXED);
        if (nlog < 8) { nlog++; LOG("main: Unreal r.Streaming.PoolSize (%s thread) %d → %d MB (%s)", c ? "render" : "game", cur, target, src); }
    }
}

// The player's settings that make an Unreal game draw less (DM_UE_*, the rows of dm/games/settings.tsv shown with ue:<name>; none of them set: nothing is read or written).
// Each lowers Unreal's own quality variables and never raises the picture's cost: a value the game sets again, larger, is lowered again on the next present; one that is already
// lower stays. Which variables this main has, and where, is in main.ue_vars.tsv beside its fixups (machlator/translate/nxuecvar.py looks them up by their registered names):
// "value" a TAutoConsoleVariable, whose two values the pointer at +0x10 leads to, "ref" the engine's own global. One the file does not name is left alone, with a line in the
// log, and so is one that holds something the variable cannot hold (Q_LIMIT_*): the name then stands for another thing in this game
enum { Q_CAP, Q_FLOOR, Q_ZERO, Q_SCALE };   // at most v; at least v; 0 in place of anything else; the game's value times the setting's per cent
enum { Q_INT, Q_FLOAT };
typedef struct { const char *env, *pick, *name; uint8_t type, op; float v; } quality_rule;   // pick: the setting's value the rule belongs to, NULL: a per cent
static const quality_rule quality_rules[] = {
    {"DM_UE_RESOLUTION", NULL, "r.ScreenPercentage", Q_FLOAT, Q_SCALE, 0},
    {"DM_UE_SHADOWS", "low", "r.ShadowQuality", Q_INT, Q_CAP, 2},
    {"DM_UE_SHADOWS", "low", "r.Shadow.DistanceScale", Q_FLOAT, Q_CAP, 0.7f},
    {"DM_UE_SHADOWS", "low", "r.Shadow.RadiusThreshold", Q_FLOAT, Q_FLOOR, 0.05f},   // casters smaller than this part of the screen throw none
    {"DM_UE_SHADOWS", "low", "r.Shadow.CSM.MaxCascades", Q_INT, Q_CAP, 2},
    {"DM_UE_SHADOWS", "off", "r.ShadowQuality", Q_INT, Q_ZERO, 0},
    {"DM_UE_FOG", "off", "r.VolumetricFog", Q_INT, Q_ZERO, 0},
    {"DM_UE_TRANSLUCENCY", "low", "r.TranslucencyVolumeBlur", Q_INT, Q_ZERO, 0},
    {"DM_UE_TRANSLUCENCY", "off", "r.TranslucentLightingVolume", Q_INT, Q_ZERO, 0},   // the volume lamps are drawn into, one pass a lamp, for smoke and glass to read
    {"DM_UE_AO", "off", "r.AmbientOcclusionLevels", Q_INT, Q_ZERO, 0},   // the engine's own -1: as many as it finds right
    {"DM_UE_REFLECTIONS", "off", "r.SSR.Quality", Q_INT, Q_ZERO, 0},
    {"DM_UE_EFFECTS", "off", "r.MotionBlurQuality", Q_INT, Q_ZERO, 0},
    {"DM_UE_EFFECTS", "off", "r.DepthOfFieldQuality", Q_INT, Q_ZERO, 0},
    {"DM_UE_EFFECTS", "off", "r.LensFlareQuality", Q_INT, Q_ZERO, 0},
    {"DM_UE_EFFECTS", "off", "r.SceneColorFringeQuality", Q_INT, Q_ZERO, 0},
    {"DM_UE_EFFECTS", "off", "r.LightShaftQuality", Q_INT, Q_ZERO, 0},
};
#define Q_RULES (int)(sizeof quality_rules / sizeof *quality_rules)
#define Q_LIMIT_INT 100
#define Q_LIMIT_FLOAT 1000.0f
typedef struct { const quality_rule *r; uint64_t off; float v; int ref, nlog; int32_t wrote[2]; uint8_t written[2]; } quality_var;

static const module_t *main_module(void) {
    for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "main")) return &g_mod[i];
    return NULL;
}

static const char *quality_pick(const char *env) {   // the setting's value, NULL when the game's own quality stays
    const char *e = getenv(env);
    return e && *e && strcmp(e, "game") ? e : NULL;
}

static int quality_find(const module_t *m, const char *name, uint64_t *off, int *ref) {   // a row of main.ue_vars.tsv: name, value or ref, main's offset
    char path[1024], line[256], key[64], kind[16]; unsigned long long at; int found = 0;
    snprintf(path, sizeof path, "%s/main.ue_vars.tsv", m->dir ? m->dir : ".");
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    while (!found && fgets(line, sizeof line, f)) {
        if (line[0] == '#' || sscanf(line, "%63s %15s %llx", key, kind, &at) != 3 || strcmp(key, name)) continue;
        *ref = !strcmp(kind, "ref");
        const uint64_t need = *ref ? 4 : 0x18;
        found = (*ref || !strcmp(kind, "value")) && at >= m->data_off && at % 4 == 0 && at + need <= m->guest_size;
        *off = at;
    }
    fclose(f);
    return found;
}

// What the rule makes of the value cur of copy c → 1 and *out when it is to be written, 0: it stays, -1: the variable cannot hold this
static int quality_value(quality_var *q, int c, int32_t cur, int32_t *out) {
    if (q->r->type == Q_INT) {
        if (cur < -1 || cur > Q_LIMIT_INT) return -1;
        const int32_t v = (int32_t)q->v;
        *out = q->r->op == Q_ZERO ? 0 : q->r->op == Q_CAP && cur > v ? v : q->r->op == Q_FLOOR && cur < v ? v : cur;
        return *out != cur;
    }
    float x, y; memcpy(&x, &cur, sizeof x);
    if (!(x >= -1.0f && x <= Q_LIMIT_FLOAT)) return -1;   // not a number either
    if (q->r->op == Q_SCALE) {
        if (x <= 0.0f || (q->written[c] && cur == q->wrote[c])) return 0;   // the engine's own choice; or what the host wrote
        y = x * q->v;
    } else y = q->r->op == Q_ZERO ? 0.0f : q->r->op == Q_CAP && x > q->v ? q->v : q->r->op == Q_FLOOR && x < q->v ? q->v : x;
    memcpy(out, &y, sizeof y);
    return y != x;
}

static void quality_tick(void) {
    static int state = -1, n; static quality_var vars[Q_RULES];
    if (!state) return;
    const module_t *m = main_module();
    if (!m || !m->base) return;
    if (state < 0) {
        state = 0;
        for (int i = 0; i < Q_RULES; i++) {
            const quality_rule *r = &quality_rules[i]; const char *pick = quality_pick(r->env);
            if (!pick || (r->pick && strcmp(pick, r->pick))) continue;
            quality_var *q = &vars[n]; memset(q, 0, sizeof *q); q->r = r; q->v = r->v;
            if (r->op == Q_SCALE) {
                const int percent = atoi(pick);
                if (percent < 25 || percent > 99) { LOG("main: %s=%s is no per cent from 25 to 99: %s stays as the game sets it", r->env, pick, r->name); continue; }
                q->v = percent / 100.0f;
            }
            if (!quality_find(m, r->name, &q->off, &q->ref)) { LOG("main: Unreal %s was not found in this game (main.ue_vars.tsv): %s=%s does without it", r->name, r->env, pick); continue; }
            LOG("main: Unreal %s at main+%#llx (%s), held by %s=%s", r->name, (unsigned long long)q->off, q->ref ? "a global" : "its variable", r->env, pick);
            n++;
        }
        state = n > 0;
        if (!state) return;
    }
    for (int i = 0; i < n; i++) {
        quality_var *q = &vars[i];
        if (!q->r) continue;
        uint64_t at = (uint64_t)(uintptr_t)(m->base + q->off);
        if (!q->ref && (!rd(at + 0x10, &at, sizeof at) || !at)) continue;   // not created yet
        for (int c = 0; c < (q->ref ? 1 : 2); c++) {
            int32_t cur, want, *p = (int32_t *)(uintptr_t)(at + 4 * (uint64_t)c);
            if (!rd((uint64_t)(uintptr_t)p, &cur, sizeof cur)) continue;
            const int what = quality_value(q, c, cur, &want);
            if (what < 0) { LOG("main: Unreal %s holds %#x, which it cannot: left alone from here on", q->r->name, (unsigned)cur); q->r = NULL; break; }
            if (!what) continue;
            dm_guest_write_prepare(p, sizeof *p); __atomic_store_n(p, want, __ATOMIC_RELAXED);
            q->wrote[c] = want; q->written[c] = 1;
            if (q->nlog >= 4) continue;
            q->nlog++;
            const char *who = q->ref ? "" : c ? " (render thread)" : " (game thread)";
            if (q->r->type == Q_INT) LOG("main: Unreal %s%s %d → %d (%s)", q->r->name, who, cur, want, q->r->env);
            else { float a, b; memcpy(&a, &cur, sizeof a); memcpy(&b, &want, sizeof b); LOG("main: Unreal %s%s %g → %g (%s)", q->r->name, who, (double)a, (double)b, q->r->env); }
        }
    }
}
