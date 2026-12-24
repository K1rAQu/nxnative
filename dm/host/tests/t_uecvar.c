// Unreal console variables named in main's fixups (dm_ue_cvar: the rewriter's ue_cvar.py finds them; dm/tools/tests/test_ue_cvar.py tests the search) and the texture pool raise
// (dm_ue_cvar_tick): the values the host raises, keeps and leaves, and a main without the variable
#include "../hle_uecvar.c"
#include <assert.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

static module_t test_modules[1];
module_t *g_mod = test_modules;
int g_nmod;
static int writes;
void dm_guest_write_prepare(void *p, size_t n) { (void)p; assert(n == 4); writes++; }

enum { SIZE = 0x30000 };
static void cvar(const char *name, uint64_t off) { strcpy(g_mod[0].ue_cvar[g_mod[0].n_ue_cvar].name, name); g_mod[0].ue_cvar[g_mod[0].n_ue_cvar++].off = off; }

static void check(int which) {
    uint8_t *base = mmap(NULL, SIZE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0); assert(base != MAP_FAILED);
    g_nmod = 1; strcpy(g_mod[0].name, "main"); g_mod[0].base = base; g_mod[0].size = SIZE;
    uint64_t obj = 0x205c8;
    cvar("t.MaxFPS", 0x20100);
    if (which != 1) cvar("r.Streaming.PoolSize", obj);                  // 1: the rewriter found no such variable (not registered, or registered twice)
    int32_t vals[2] = {200, 200};
    *(uintptr_t *)(base + obj + 0x10) = (uintptr_t)vals;
    setenv("DM_UE_TEXTURE_POOL", which == 2 ? "0" : "1000", 1);
    if (which == 1) { assert(!dm_ue_cvar("r.Streaming.PoolSize")); dm_ue_cvar_tick(); assert(vals[0] == 200 && writes == 0); return; }
    if (which == 2) { dm_ue_cvar_tick(); assert(vals[0] == 200 && vals[1] == 200 && writes == 0); return; }
    assert(dm_ue_cvar("r.Streaming.PoolSize") == obj && dm_ue_cvar("t.MaxFPS") == 0x20100);
    assert(!dm_ue_cvar("r.Streaming.LimitPoolSizeToVRAM"));            // not named
    dm_ue_cvar_tick(); assert(vals[0] == 1000 && vals[1] == 1000 && writes == 2);
    dm_ue_cvar_tick(); assert(writes == 2);                            // already raised
    vals[0] = vals[1] = 200; dm_ue_cvar_tick(); assert(vals[0] == 1000 && writes == 4);   // the game set its device profile again
    vals[0] = 2000; vals[1] = -1; dm_ue_cvar_tick(); assert(vals[0] == 2000 && vals[1] == -1 && writes == 4);   // a larger pool and no pool size stay
    munmap(base, SIZE);
}

// The quality settings: what main.ue_vars.tsv names is lowered and held, what it does not name or what holds something else is left alone
static void quality(int which) {
    uint8_t *base = mmap(NULL, SIZE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0); assert(base != MAP_FAILED);
    char dir[] = "/tmp/t_uecvar.XXXXXX", path[64]; assert(mkdtemp(dir)); snprintf(path, sizeof path, "%s/main.ue_vars.tsv", dir);
    FILE *f = fopen(path, "w"); assert(f);
    fputs("# UE_VARS\t1\t196608\nr.ScreenPercentage\tvalue\t0x20100\nr.ShadowQuality\tvalue\t0x20200\nr.Shadow.RadiusThreshold\tref\t0x20300\nr.VolumetricFog\tref\t0x20304\nr.SSR.Quality\tref\t0x30000\n", f);
    fclose(f);
    g_nmod = 1; strcpy(g_mod[0].name, "main"); g_mod[0].dir = dir; g_mod[0].base = base; g_mod[0].size = g_mod[0].guest_size = SIZE; g_mod[0].data_off = 0x20000;
    float scale[2] = {100, 100}, *radius = (float *)(void *)(base + 0x20300); int32_t shadow[2] = {5, 5}, *fog = (int32_t *)(void *)(base + 0x20304);
    *radius = 0.01f; *fog = 1;
    if (which) {
        setenv("DM_UE_RESOLUTION", which == 1 ? "50" : "game", 1); setenv("DM_UE_SHADOWS", which == 1 ? "low" : "off", 1);
        setenv("DM_UE_FOG", "off", 1); setenv("DM_UE_REFLECTIONS", "off", 1); setenv("DM_UE_AO", "off", 1);   // reflections: past the module; ao: not found
    }
    dm_ue_cvar_tick(); assert(writes == (which ? 1 + (which == 1) : 0) && shadow[0] == 5);          // the two objects have no value yet
    *(uintptr_t *)(void *)(base + 0x20110) = (uintptr_t)scale; *(uintptr_t *)(void *)(base + 0x20210) = (uintptr_t)shadow;
    dm_ue_cvar_tick();
    if (!which) { assert(writes == 0 && *fog == 1 && scale[0] == 100 && shadow[0] == 5); goto end; }
    assert(*fog == 0);
    if (which == 2) { assert(scale[0] == 100 && shadow[0] == 0 && shadow[1] == 0 && *radius == 0.01f && writes == 3); goto end; }
    assert(scale[0] == 50 && scale[1] == 50 && shadow[0] == 2 && shadow[1] == 2 && *radius == 0.05f && writes == 6);
    dm_ue_cvar_tick(); assert(scale[0] == 50 && writes == 6);                                       // held, not halved again
    scale[0] = 80; shadow[0] = 1; *fog = 1; dm_ue_cvar_tick(); assert(scale[0] == 40 && shadow[0] == 1 && *fog == 0 && writes == 8);   // the game sets others
    scale[0] = 0; dm_ue_cvar_tick(); assert(scale[0] == 0 && writes == 8);                          // the engine's own choice
    shadow[0] = 0x3f800000; dm_ue_cvar_tick(); shadow[1] = 5; dm_ue_cvar_tick(); assert(shadow[0] == 0x3f800000 && shadow[1] == 5 && writes == 8);   // no quality: another thing
end:
    unlink(path); rmdir(dir); munmap(base, SIZE);
}

int main(void) {
    // Each process starts the one-time lookup with fresh state
    for (int i = 0; i < 6; i++) {
        pid_t p = fork(); assert(p >= 0);
        if (!p) { if (i < 3) check(i); else quality(i - 3); _exit(0); }
        int status; assert(waitpid(p, &status, 0) == p); assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
    }
    puts("Unreal console variables: named by the rewriter, the texture pool raised, kept and left as set, a missing variable left alone; the quality settings lower what they found");
}
