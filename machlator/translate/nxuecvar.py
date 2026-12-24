"""The console variables of Unreal's picture quality that a game's main registers, for the settings of NxNative's window (dm/games/settings.tsv, the rows shown with ue:<name>).

Nothing here knows a game or an address: a variable is looked for by the name Unreal registers it under, in the main the game brings, and only what is found is written down, in main.ue_vars.tsv beside
main.fixups.tsv. A row whose variables are not in that file is not shown, and the engine (dm/host/hle_uecvar.c, quality_tick) leaves alone what the file does not name. Two forms are found:
  value  a TAutoConsoleVariable: dm/tools/ue_cvar.py finds the object, which holds the pointer to its two values at +0x10
  ref    an FAutoConsoleVariableRef: the registration is given the address of the engine's own global (x1 the name, x2 the global), which is the value itself
Both are strict: a name registered at two places, or by code that reads otherwise, is not found.
A game prepared before this file existed is looked through when its settings are opened: main.patched.bin keeps the game's own image, at its own offsets, at its start.
nxuecvar.py <game's dm folder>... lists what each has
"""
import os, struct, sys
from pathlib import Path

ROOT = Path(os.environ.get('NX_SOURCES') or Path(__file__).resolve().parents[2])
FILE = 'main.ue_vars.tsv'
VERSION = 1   # another list or another way of looking: the file is made again
# What hle_uecvar.c can lower (its table quality_rules has the same names; test_uecvar.py compares them)
NAMES = ('r.ScreenPercentage', 'r.ShadowQuality', 'r.Shadow.DistanceScale', 'r.Shadow.RadiusThreshold', 'r.Shadow.CSM.MaxCascades', 'r.VolumetricFog', 'r.TranslucentLightingVolume', 'r.TranslucencyVolumeBlur', 'r.AmbientOcclusionLevels', 'r.SSR.Quality',
         'r.MotionBlurQuality', 'r.DepthOfFieldQuality', 'r.LensFlareQuality', 'r.SceneColorFringeQuality', 'r.LightShaftQuality')


def tools():
    p = str(ROOT / 'dm/tools')
    if p not in sys.path: sys.path.insert(0, p)
    import nso_code, ue_cvar
    return nso_code, ue_cvar


def ref_at(word, text_end, data_off, j):
    """The global registered by reference under the name whose address the instruction at j completes (add x1, xN, #lo), or None. The first call after it, with the name still in x1, decides: x2 is then an
    address in the data segment made by adrp + add. Unreal's other calls with a name in x1 have something else there: a number or a flag, a default's address on the stack, a help text among the constants"""
    _, u = tools()
    a = u.add_imm(word(j))
    if not a or a[0] != 1: return None
    val, name = {}, False   # val: register -> the address made by adrp + add (or copied by mov) it holds
    for t in range(max(0, j - 64), min(text_end, j + 64), 4):
        w = word(t)
        call = (w & 0xFC000000) == 0x94000000 or (w & 0xFFFFFC1F) == 0xD63F0000   # bl, blr
        leaves = (w & 0xFC000000) == 0x14000000 or w == u.RET or (w & 0xFFFFFC1F) == 0xD61F0000   # b, ret, br
        if call or leaves:
            if t > j:
                x = val.get(2)
                return x if call and name and x is not None and x >= data_off and x % 4 == 0 else None
            for r in range(19) if call else list(val): val.pop(r, None)
            continue
        if t > j and u.branch_target(w, t) is not None: return None   # a way around the call
        a, v = u.add_imm(w), None
        if u.is_adrp(w): v = u.adrp_page(w, t)
        elif a and a[1] in val: v = val[a[1]] + a[2]
        elif a and a[0] == 2 and 19 <= a[1] <= 28:   # a page made far before, for many variables
            b = u.base_of(word, text_end, a[1], t)
            if b is not None: v = b + a[2]
        elif (w & 0xFFE0FFE0) == 0xAA0003E0: v = val.get((w >> 16) & 31)   # mov xD, xS
        for r in [r for r in val if r != w & 31 and u.writes(w, r)]: del val[r]
        d = w & 31
        if v is not None: val[d] = v
        elif d in val and u.writes(w, d): del val[d]
        if t == j: name = True
        elif u.writes(w, 1): name = False
    return None


def references(img, text_end, ro_off, data_off, name):
    """Where the code makes the address of the name: the offsets of the add after an adrp of its page"""
    code, u = tools()
    word = lambda a: struct.unpack_from('<I', img, a)[0]
    for z, enc in ((1, 'utf-8'), (2, 'utf-16-le'), (4, 'utf-32-le')):
        pat = name.encode(enc) + b'\0' * z
        s = img.find(pat, ro_off, data_off)
        while s >= 0:
            if s % z == 0:
                for j in code.words_like(img, 0, text_end & ~3, 0xFFFFFC00, 0x91000000 | (s & 0xFFF) << 10):
                    a = u.add_imm(word(j))
                    if a and a[2] == s & 0xFFF and any(u.is_adrp(word(i)) and word(i) & 31 == a[1] and u.adrp_page(word(i), i) == s & ~0xFFF for i in range(max(0, j - 20), j, 4)): yield j
            s = img.find(pat, s + z, data_off)


def find(img, text_end, ro_off, data_off, name):
    """('value' or 'ref', offset in main), or (None, the reason)"""
    word = lambda a: struct.unpack_from('<I', img, a)[0]
    refs = {r for j in references(img, text_end, ro_off, data_off, name) if (r := ref_at(word, text_end, data_off, j)) is not None}
    if len(refs) > 1: return None, f'{name}: registered for {len(refs)} globals'
    if refs: return 'ref', refs.pop()   # before the other form: a constructor called with x0 the object looks the same to ue_cvar.py, and a reference's object has no value pointer
    o, why = tools()[1].find(img, text_end, ro_off, data_off, name)
    if o is None: return None, why
    if o < data_off or o % 8: return None, f'{name}: {o:#x} is no object in the data'
    return 'value', o


def layout(dm):
    """TEXT_END, RO_OFF and DATA_OFF of a rewritten main"""
    head = {}
    for ln in (dm / 'main.fixups.tsv').read_text(encoding='utf-8').splitlines():
        if not ln.startswith('# '): break
        k, _, v = ln[2:].partition('\t'); head[k] = v
    return [int(head[k], 16) for k in ('TEXT_END', 'RO_OFF', 'DATA_OFF')]


def ensure(dm):
    """main.ue_vars.tsv of a game's dm folder, made when it is missing or another version's. No file and no reason to fail: a main without an Unreal in it gets a file that names nothing"""
    dm = Path(dm); main, out = dm / 'main.patched.bin', dm / FILE
    try:
        if not main.is_file(): return   # a 32-bit game
        head = f'# UE_VARS\t{VERSION}\t{main.stat().st_size}\n'
        if out.is_file():
            with open(out, encoding='utf-8') as f:
                if f.readline() == head: return
        text_end, ro_off, data_off = layout(dm)
        with open(main, 'rb') as f: img = f.read(data_off)
        if not 0 < text_end <= ro_off < data_off == len(img): return
        lines = [head]
        for n in NAMES:
            kind, at = find(img, text_end, ro_off, data_off, n)
            if kind: lines.append(f'{n}\t{kind}\t{at:#x}\n')
            elif 'not registered' not in at: print(f'[settings] {at}', file=sys.stderr, flush=True)
        part = out.with_name(out.name + '.part')
        part.write_text(''.join(lines), encoding='utf-8', newline='\n')
        os.replace(part, out)
        print(f'[settings] Unreal quality variables found: {len(lines) - 1} of {len(NAMES)}', file=sys.stderr, flush=True)
    except (OSError, KeyError, ValueError, struct.error) as e: print(f'[settings] {dm}: Unreal quality variables not looked for: {type(e).__name__}: {e}', file=sys.stderr, flush=True)


if __name__ == '__main__':
    for d in sys.argv[1:]: ensure(d); print(d, (Path(d) / FILE).read_text(encoding='utf-8') if (Path(d) / FILE).is_file() else '-')
