"""What the translating library reads, put into NxNative.app: Python, its two packages and nxnative's own sources.

  stage.py <Contents/Resources/translate> [<unpacked python folder> <folder of the unpacked packages>]

Without the last two only the sources are written (tests). A game's shader lists stay out (72 MB): on the device its shaders are translated when it asks for them.
"""
import fnmatch, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ('game.tsv', 'settings.tsv', 'patches.py', '*_defaults.tsv', 'bf_want.tsv', 'shader_facts_manual.tsv')
SOURCES = (('dm/tools', ('*.py',)),
           ('scripts', ('pack_nup.py',)),
           ('dm/games', ('*.py', '*.tsv')),
           ('dm/games/*', PROFILE),
           ('dm/gfx/tools', ('*.py', '*.metal', '*.lock')),
           ('dm/gfx/tools/dmsh_xlate', ('*.cs', '*.csproj')),   # read for digests only
           ('dm/gfx/nvn', ('dmsh_*.h',)),
           ('dm/mac', ('min_os.mk',)),
           ('machlator/translate', ('nx*.py',)))
# Of Python: the library without what an embedded one never opens
PYTHON_OUT = ('idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'test', 'site-packages', 'config-*', 'pydoc_data', 'lib2to3', '__pycache__', 'turtle.py', '_tkinter*', 'readline.*', '_curses*', '_dbm*', '_scproxy*', '_test*', '_ctypes_test*', '_xxtestfuzz*', 'xxlimited*')


def sources(dst):
    n = size = 0
    for folder, names in SOURCES:
        for d in sorted(ROOT.glob(folder)):
            if not d.is_dir(): continue
            for f in sorted(d.iterdir()):
                if not f.is_file() or not any(fnmatch.fnmatch(f.name, p) for p in names): continue
                out = dst / f.relative_to(ROOT); out.parent.mkdir(parents=True, exist_ok=True)
                data = f.read_bytes().replace(b'\r\n', b'\n')   # a Windows checkout: digests are of the files as they are in git
                out.write_bytes(data); n += 1; size += len(data)
    for need in ('dm/tools/patch_nso.py', 'dm/games/game.py', 'dm/games/settings.tsv', 'dm/gfx/tools/dmsh_build.py', 'dm/gfx/nvn/dmsh_chain.h', 'dm/gfx/nvn/dmsh_abi.h', 'dm/mac/min_os.mk', 'machlator/translate/nxmain.py', 'scripts/pack_nup.py'):
        if not (dst / need).is_file(): sys.exit(f'{need} is missing')
    sys.path.insert(0, str(ROOT / 'machlator/translate')); sys.dont_write_bytecode = True; import nxwatch
    try: nxwatch.places((dst / 'dm/tools/patch_nso.py').read_text(encoding='utf-8'))
    except ValueError as e: sys.exit(f'nxwatch.py: {e}')
    profiles, patches = len(list(dst.glob('dm/games/*/game.tsv'))), len(list(dst.glob('dm/games/*/patches.py')))
    if profiles < 700 or patches < 90: sys.exit(f'only {profiles} profiles and {patches} patch files: the checkout is not whole')
    print(f'sources: {n} files, {size >> 10} KB, {profiles} profiles, {patches} patch files')


def python(dst, src, packages):
    lib = next(p for p in (src / 'lib').glob('libpython3.*.dylib') if not p.is_symlink())
    std = next(p for p in (src / 'lib').glob('python3.*') if (p / 'os.py').is_file())
    (dst / 'python/lib').mkdir(parents=True)
    shutil.copyfile(lib, dst / 'python/lib' / lib.name)
    shutil.copytree(std, dst / 'python/lib' / std.name, ignore=shutil.ignore_patterns(*PYTHON_OUT))
    for p in ('capstone', 'lz4'):
        if not (packages / p).is_dir(): sys.exit(f'no package {p} in {packages}')
        shutil.copytree(packages / p, dst / 'python/packages' / p, ignore=shutil.ignore_patterns('__pycache__', 'include'))
    files = [f for f in (dst / 'python').rglob('*') if f.is_file()]
    print(f'python: {lib.name}, {len(files)} files, {sum(f.stat().st_size for f in files) >> 20} MB')


def main():
    dst = Path(sys.argv[1])
    if dst.exists(): sys.exit(f'{dst} is there already')
    sources(dst / 'src')
    if len(sys.argv) == 4: python(dst, Path(sys.argv[2]), Path(sys.argv[3]))


if __name__ == '__main__': main()
