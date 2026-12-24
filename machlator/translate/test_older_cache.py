"""A game's shaders after an update of NxNative: the compile cache of an earlier translation chain lies in the game's folder, and Python is the app's own, without the modules stage.py leaves out.

    test_older_cache.py <folder with libdmsh_xlate and libspirv_cross_nx> [<the app's Contents/Resources/translate>]

With the second the app's own library of Python and its copy of the sources are used, as host.c does. Elsewhere than on macOS urllib.request, which needs _scproxy there, is refused too."""
import sys

if len(sys.argv) > 1 and sys.argv[1] == '--as-the-app' and sys.argv[2]:   # before anything else is imported
    app = sys.argv[2]
    sys.path[:] = [f'{app}/src/machlator/translate', f'{app}/python/lib/python3.14', f'{app}/python/lib/python3.14/lib-dynload', f'{app}/python/packages']

import fnmatch, os, re, shutil, subprocess, tempfile, time   # noqa: E401, E402
from pathlib import Path   # noqa: E402

HERE = Path(__file__).resolve().parent
OLD = '0123456789ab'   # an earlier chain
GAME = '0400000000010000'   # any Switch 2 game's profile


class LeftOut:
    """No module that is not in the app"""
    def __init__(self, names): self.names = names

    def find_spec(self, name, path=None, target=None):
        if any(fnmatch.fnmatch(name, n) for n in self.names): raise ModuleNotFoundError(f'No module named {name!r}', name=name)


def ask(nxmain, libraries, work, chain, table, key_of):
    """The engine's requests, as host.c hands them on → how many were answered"""
    done = 0
    for name, (control, code, _) in table.items():
        folder = Path(tempfile.mkdtemp(dir=work)); key = key_of(control, code)
        (folder / 'control').write_bytes(control); (folder / 'code').write_bytes(code)
        done += nxmain.shader(str(libraries), str(work / GAME), str(work / 'cache'), chain, str(folder), key, 0) == 0 and (folder / 'result.json').is_file()
    return done


def as_the_app(app, libraries, work, chain):
    names = sys.argv[6].split(',')
    if sys.platform != 'darwin': names.append('urllib.request')
    sys.meta_path.insert(0, LeftOut(names))
    if not app: sys.path.insert(0, str(HERE))
    root = Path(app) / 'src' if app else HERE.parents[1]
    os.environ['NX_SOURCES'] = str(root)
    import nxmain
    if chain == 'none':   # a translator that does not start: thousands of requests must not start it thousands of times
        import nxshaders
        tries, began = [], time.monotonic()
        def fails(*a): tries.append(a); raise OSError('made up by this test')
        nxshaders.Programs = fails
        answers = [nxmain.shader(str(libraries), '', str(work), 'x', '', '', 0) for _ in range(5000)]
        took = time.monotonic() - began
        sys.exit(f'{len(tries)} tries, {took:.1f} s, answers {set(answers)}' if len(tries) != 1 or took > 5 or set(answers) != {1} else 0)
    sys.path.append(str(HERE)); sys.path.append(str(root / 'dm/gfx/tools')); sys.path.append(str(root / 'dm/tools'))
    import test_nvn2
    table = {n: v for n, v in test_nvn2.shaders().items() if n in ('vs_alone', 'ps_early')}
    os.environ['DM_GAME'] = str(work / GAME)   # for the keys; Shaders names its own copy of the profile
    import shader_split
    got = ask(nxmain, libraries, work, chain, table, shader_split.skey)
    print(f'{chain}: {got} of {len(table)} shaders')
    sys.exit(got != len(table))


def main():
    libraries, app = Path(sys.argv[1]).resolve(), str(Path(sys.argv[2]).resolve()) if len(sys.argv) > 2 else ''
    source = (HERE / 'stage.py').read_text(encoding='utf-8')
    names = [n.split('.')[0] for n in re.findall(r"'([^']+)'", re.search(r'PYTHON_OUT = \((.*)\)', source)[1]) if n not in ('test', 'config-*', '__pycache__', 'site-packages')]
    now = re.search(r'"(\w+)"', (HERE.parents[1] / 'dm/gfx/nvn/dmsh_chain.h').read_text())[1]
    bad = []
    with tempfile.TemporaryDirectory(prefix='older_') as d:
        work = Path(d); (work / GAME).mkdir(); (work / 'cache').mkdir()
        (work / GAME / 'game.tsv').write_bytes((HERE.parents[1] / 'dm/games' / GAME / 'game.tsv').read_bytes())
        for n in ('shader_map.tsv', 'shader_facts.tsv', 'shader_pairs.tsv'): (work / GAME / n).write_bytes(b'')
        for step, chain in (('before the update', now), ('the first start after it', now), ('the next start', now), ('a translator that does not start', 'none')):
            r = subprocess.run([sys.executable, '-I', '-S', '-B', str(Path(__file__).resolve()), '--as-the-app', app, str(libraries), str(work), chain, ','.join(names)], capture_output=True, text=True, timeout=300)
            print(f'{step}: {r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""} exit {r.returncode}')
            if r.returncode or 'cannot be read and is ignored' in r.stdout + r.stderr: bad.append(f'{step}: {r.stderr[-1500:]}')
            if step.startswith('before'):   # what this chain made becomes an earlier one's
                for p in list(work.rglob(f'cas-{now}.db*')): p.rename(p.with_name(p.name.replace(now, OLD)))
                shutil.rmtree(work / 'cache/source')
        files = sorted(p.name for p in work.rglob('cas-*.db'))
        if files != sorted((f'cas-{OLD}.db', f'cas-{now}.db')): bad.append(f'the caches: {files}')
    for b in bad: print('BAD', b)
    return bool(bad)


if __name__ == '__main__':
    if sys.argv[1] == '--as-the-app': as_the_app(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), sys.argv[5])
    sys.exit(main())
