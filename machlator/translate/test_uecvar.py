"""nxuecvar.py on made-up code, no game files: both forms of a registration, what must not be taken for one, main.ue_vars.tsv, and the lists that have to agree (the finder's, the engine's in
dm/host/hle_uecvar.c, the conditions in dm/games/settings.tsv).  test_uecvar.py"""
import re, struct, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent; REPO = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(REPO / 'dm/games'), str(REPO / 'dm/tools')]
import nxsettings, nxuecvar, settings
from nso_asm import ADRP, ADDI, B, BLR, LDRX, STRX

RET = 0xd65f03c0
TEXT, RO, DATA, END = 0x8000, 0x8000, 0xa000, 0xe000
NAME, HELP, GLOBAL, OBJ = 0x8101, 0x8200, 0xc344, 0xa5c8


def mov(d, s): return 0xAA0003E0 | s << 16 | d
def movz(d, v): return 0x52800000 | v << 5 | d
def bl(a, to): return B(a, to) | 0x80000000
def address(a, r, x): return [ADRP(r, a, x), ADDI(r, r, x & 0xfff)]


def ref_blr(a, name=NAME, to=GLOBAL, late=True, clobber=False):
    """x8 = the manager's table; name, global, help, flags; blr; str x0, [object, #8]"""
    w = [LDRX(8, 0)]
    parts = [(1, name), (2, to), (3, HELP)] if late else [(2, to), (3, HELP), (1, name)]
    for r, x in parts: w += address(a + 4 * len(w), r, x)
    if clobber: w += [movz(2, 1)]
    w += [movz(4, 32), BLR(8)]
    w += address(a + 4 * len(w), 9, OBJ)
    return w + [STRX(0, 9, 1), RET]


def ref_ctor(a):
    """the constructor out of line: x0 the object, and otherwise the same"""
    w = address(a, 0, OBJ)
    for r, x in ((1, NAME), (2, GLOBAL), (3, HELP)): w += address(a + 4 * len(w), r, x)
    return w + [movz(4, 32), bl(a + 4 * len(w) + 4, 0x6000), RET]


def value_blr(a, name=NAME, obj=OBJ):
    """a TAutoConsoleVariable: the default in w2, and the value's pointer stored at +0x10"""
    w = [LDRX(8, 0)] + address(a + 4, 1, name) + [movz(2, 5), BLR(8)]
    w += address(a + 4 * len(w), 19, obj)
    return w + [LDRX(8, 0), BLR(8), STRX(0, 19, 2), RET]


def value_help(a):
    """the same with a default in s0: x2 is the help text"""
    w = [LDRX(8, 0)] + address(a + 4, 1, NAME); w += address(a + 4 * len(w), 2, HELP) + [BLR(8)]
    w += address(a + 4 * len(w), 19, OBJ)
    return w + [LDRX(8, 0), BLR(8), STRX(0, 19, 2), RET]


def lookup(a): return [LDRX(8, 0)] + address(a + 4, 1, NAME) + [movz(2, 0), BLR(8), RET]


def image(*seqs, name='r.VolumetricFog', wide=1):
    img = bytearray(END); raw = name.encode({1: 'utf-8', 2: 'utf-16-le'}[wide]) + b'\0' * wide
    img[NAME:NAME + len(raw)] = raw; img[HELP:HELP + 5] = b'help\0'; struct.pack_into('<I', img, 0x6000, RET)
    at = 0x1000
    for s in seqs:
        w = s(at); struct.pack_into(f'<{len(w)}I', img, at, *w); at += 4 * len(w) + 0x40
    return bytes(img)


def find(img, name='r.VolumetricFog'): return nxuecvar.find(img, TEXT, RO, DATA, name)


def forms():
    for s in (ref_blr, lambda a: ref_blr(a, late=False), ref_ctor): assert find(image(s)) == ('ref', GLOBAL), s
    assert find(image(ref_blr, lookup)) == ('ref', GLOBAL)   # who only asks for it does not matter
    for s in (value_blr, value_help): assert find(image(s)) == ('value', OBJ), s
    for img, why in ((image(lookup), 'a lookup'), (image(lambda a: ref_blr(a, clobber=True)), 'x2 written again'), (image(lambda a: ref_blr(a, to=HELP)), 'an address among the constants'),
                     (image(ref_blr, lambda a: ref_blr(a, to=GLOBAL + 8)), 'two globals'), (image(ref_blr, name='r.VolumetricFogX'), 'a longer name')):
        kind, reason = find(img); assert kind is None and reason, why
    even = image(lambda a: ref_blr(a, name=0x8300))
    raw = 'r.VolumetricFog'.encode('utf-16-le') + b'\0\0'
    assert find(even[:0x8300] + raw + even[0x8300 + len(raw):]) == ('ref', GLOBAL)


def game(folder, img):
    dm = Path(folder) / '0100F7E00C70E000.app/Contents/Resources/dm'; dm.mkdir(parents=True, exist_ok=True)
    (dm / 'title.txt').write_text('0100F7E00C70E000\n'); (dm / 'language.txt').write_text('en-US\n')
    (dm / 'main.fixups.tsv').write_text(f'# PATCH_OFF\t{END:#x}\n# TEXT_END\t{TEXT:#x}\n# RO_OFF\t{RO:#x}\n# DATA_OFF\t{DATA:#x}\n# UE_CVAR:t.MaxFPS\t0x1\n')
    if img is not None: (dm / 'main.patched.bin').write_bytes(img)
    return dm.parents[2], dm


def files():
    with tempfile.TemporaryDirectory() as t:
        app, dm = game(t, image(ref_blr)); out = dm / nxuecvar.FILE
        shown = {ln.split('\t')[0] for ln in nxsettings.rows(app, 'ru').split('\n')}
        assert out.read_text().splitlines() == [f'# UE_VARS\t{nxuecvar.VERSION}\t{END}', f'r.VolumetricFog\tref\t{GLOBAL:#x}']
        assert {v for v in shown if v.startswith('DM_UE_')} == {'DM_UE_FOG'}, shown
        out.write_text(out.read_text() + '# kept\n'); nxuecvar.ensure(dm); assert '# kept' in out.read_text(), 'looked through again'
        (dm / 'main.patched.bin').write_bytes(image(value_blr, name='r.SSR.Quality') + bytes(8)); nxuecvar.ensure(dm)   # another main
        assert out.read_text().splitlines()[1:] == [f'r.SSR.Quality\tvalue\t{OBJ:#x}']
    with tempfile.TemporaryDirectory() as t:   # no Unreal, and no main at all
        app, dm = game(t, image(lookup)); assert 'DM_UE_' not in nxsettings.rows(app, 'en') and len((dm / nxuecvar.FILE).read_text().splitlines()) == 1
    with tempfile.TemporaryDirectory() as t:
        app, dm = game(t, None); assert 'DM_UE_' not in nxsettings.rows(app, 'en') and not (dm / nxuecvar.FILE).exists()
        (dm / 'main.patched.bin').write_bytes(b'short'); nxuecvar.ensure(dm); assert not (dm / nxuecvar.FILE).exists()


def lists():
    host = (REPO / 'dm/host/hle_uecvar.c').read_text(encoding='utf-8')
    rules = re.findall(r'^    \{"(DM_UE_\w+)", (NULL|"\w+"), "([\w.]+)"', host, re.M)
    assert {n for _, _, n in rules} == set(nxuecvar.NAMES), 'the engine and the finder name different variables'
    table = {c[0]: c for _, c in settings.rows() if c[4].startswith('ue:')}
    assert set(table) == {e for e, _, _ in rules}, 'the engine and the settings name different switches'
    for env, c in table.items():
        assert set(c[4][3:].split('|')) == {n for e, _, n in rules if e == env}, env
        values = [v.split('=')[0] for v in c[2].split(',')]; assert values[0] == c[3] == 'game', env
        picks = {p.strip('"') for e, p, _ in rules if e == env}
        assert all(25 <= int(v) <= 99 for v in values[1:]) if picks == {'NULL'} else set(values[1:]) == picks, env


def speed():
    """A main of the size of a large game's, with every name in it: what opening the settings costs the first time"""
    size = 96 << 20; text = bytearray(struct.pack('<I', 0x91000000 | 8 << 10 | 1 << 5 | 1) * (size // 4)); ro = bytearray(16 << 20)
    for i, n in enumerate(nxuecvar.NAMES):
        ro[0x1000 * i + 0x101:0x1000 * i + 0x102 + len(n)] = n.encode() + b'\0'
        w = ref_blr(0x100000 * i, name=size + 0x1000 * i + 0x101, to=size + len(ro) + 16 * i); struct.pack_into(f'<{len(w)}I', text, 0x100000 * i, *w)
    img = bytes(text + ro); began = time.monotonic()
    for i, n in enumerate(nxuecvar.NAMES): assert nxuecvar.find(img, size, size, size + len(ro), n) == ('ref', size + len(ro) + 16 * i), n
    print(f'{len(nxuecvar.NAMES)} names in {len(img) >> 20} MB: {time.monotonic() - began:.1f} s')


if __name__ == '__main__': forms(); files(); lists(); speed(); print('Unreal variables: ok')