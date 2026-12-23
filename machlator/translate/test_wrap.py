"""nx_wrap_signed (lib/spirv_cross_lib.cpp) against dm/gfx/tools/dmsh_wrap.py: the same bytes for made-up modules, and for the .spv files or folders named after the library.

test_wrap.py <libspirv_cross_nx> [file or folder ...]"""
import ctypes, random, struct, sys
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2] / 'dm/gfx/tools')]
import dmsh_wrap

cross = ctypes.CDLL(sys.argv[1])
cross.nx_free.argtypes = [ctypes.c_void_p]; cross.nx_free.restype = None
cross.nx_wrap_signed.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t)]


def library(data):   # → the module, or None for one it does not take
    out, n = ctypes.c_void_p(), ctypes.c_size_t()
    r = cross.nx_wrap_signed(data, len(data) // 4, ctypes.byref(out), ctypes.byref(n))
    if r < 0: return None
    if not r: return data
    try: return ctypes.string_at(out.value, n.value * 4)
    finally: cross.nx_free(out)


def script(data):
    try: return dmsh_wrap.wrap_signed_integers(data)
    except ValueError: return None


def made_up(r):
    w, ident = [], 1
    def put(op, *a): w.extend([(len(a) + 1) << 16 | op, *a])
    types = []
    for width, sign in r.sample([(32, 1), (32, 0), (16, 1), (16, 0), (64, 1), (64, 0), (8, 1)], r.randint(1, 6)):
        put(21, ident, width, sign); types.append(ident); ident += 1
        for count in r.sample([2, 3, 4], r.randint(0, 2)): put(23, ident, types[-1], count); types.append(ident); ident += 1; types[-1], types[-2] = types[-2], types[-1]
    if r.random() < 0.95: put(54, 90, 91, 0, 92)
    for _ in range(r.randint(0, 60)):
        op = r.choice([128, 130, 132, 196, 126, 129, 61, 194, 54])
        a = [r.choice(types), 100 + r.randrange(200), 100 + r.randrange(200)]
        put(op, *a, *([] if op in (126, 61) else [100 + r.randrange(200)]))
    if r.random() < 0.03 and w: w[-1] = r.choice([0, 0xffff0001])
    return struct.pack(f'<{len(w) + 5}I', 0x07230203, 0x10500, 0, 400, 0, *w)


r = random.Random(7); changed = refused = 0
for i in range(20000):
    data = made_up(r); a, b = library(data), script(data)
    if a is None and b is not None:   # the library may leave a module to the script, never the other way round
        refused += 1; continue
    assert a == b, f'module {i} differs'
    changed += a != data
files = [f for p in map(Path, sys.argv[2:]) for f in (sorted(p.rglob('*.spv')) if p.is_dir() else [p])]
for f in files: assert library(f.read_bytes()) == script(f.read_bytes()), f'{f} differs'
assert refused < 200, refused
print(f'20000 made-up modules ({changed} changed, {refused} left to the script) and {len(files)} files: the same')