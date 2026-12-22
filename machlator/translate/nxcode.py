"""A game's code modules rewritten on the device: the rewrite stage of scripts/build_ipa_from_nsp.py inside a process that cannot start another one.

dm/tools/patch_nso.py and dm/tools/nro_collect.py stay as they are. Each is a command-line program; run_tool runs it here with its own arguments, environment and output, one after another,
and answers what it would ask of the system: a pool of workers (its jobs run in this process) and a start over with another DM_PATCH_FRONT (it is run again).
"""
import contextlib, gc, io, multiprocessing, os, runpy, signal, sys, threading, traceback
from pathlib import Path
import nxcapstone, nxwatch

ROOT = Path(os.environ.get('NX_SOURCES') or Path(__file__).resolve().parents[2])   # the repository, or its copy in the app
EXTS = ('patched.bin', 'fixups.tsv', 'gates.tsv', 'cuts.tsv', 'obs.tsv', 'changed.tsv')   # what every rewritten module has (build_ipa_from_nsp.py missing_rewrite_outputs)
_running = threading.Lock()   # sys.argv, the environment and the output are the process's


class Refused(Exception):
    """A game or a module that cannot be rewritten here, in words for the player"""


class StartOver(BaseException):   # not an Exception: a tool's own handlers must not take it
    def __init__(self, env): self.env = env


class HerePool:
    """multiprocessing.Pool, its jobs done by the caller"""
    def __init__(self, processes=None, initializer=None, initargs=(), **_):
        if initializer: initializer(*initargs)
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def imap_unordered(self, fn, jobs, chunksize=1): return map(fn, jobs)
    imap = imap_unordered
    def map(self, fn, jobs, chunksize=None): return [fn(j) for j in jobs]
    def starmap(self, fn, jobs, chunksize=None): return [fn(*j) for j in jobs]
    def close(self): pass
    join = terminate = close


class Lines(io.TextIOBase):
    """A tool's output: kept in its log, its last lines at hand for a failure"""
    def __init__(self, f): self.f, self.tail = f, ''
    def writable(self): return True
    def write(self, s):
        self.f.write(s); self.tail = (self.tail + s)[-4000:]
        return len(s)
    def flush(self):
        if not self.f.closed: self.f.flush()


def run_tool(script, args, log, env=None, tell=None):
    """script (a path in the repository) with the arguments args, its output in the file log. Refused with its last lines when it fails. tell: nxwatch.Watch's, for patch_nso.py"""
    path = ROOT / script
    folders = [str(path.parent), str(ROOT / 'dm/tools'), str(ROOT / 'dm/games'), str(ROOT / 'dm/gfx/tools')]
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    def restart(_, argv, environ):
        if [os.path.basename(a) for a in argv[1:2]] != [path.name]: raise OSError(f'{argv}: this device starts no other programs')
        raise StartOver(dict(environ))
    with _running, open(log, 'w', encoding='utf-8') as f:
        out, err = Lines(f), sys.stderr
        saved = dict(os.environ), sys.argv, sys.path[:], os.execve, signal.signal, multiprocessing.Pool
        os.environ.update({k: str(v) for k, v in (env or {}).items()}, DM_REWRITE_J='1')
        os.execve, multiprocessing.Pool = restart, HerePool
        signal.signal = lambda *_: signal.SIG_DFL   # only the main thread may set one, and nothing here sends a signal
        sys.path[:0] = folders
        try:
            with contextlib.redirect_stderr(out): nxcapstone.install()
            for _ in range(3):
                sys.argv = [str(path), *map(str, args)]
                try:
                    with nxwatch.Watch(path, tell, err) if tell else contextlib.nullcontext(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        runpy.run_path(str(path), run_name='__main__')
                    return
                except StartOver as again: os.environ.clear(); os.environ.update(again.env)
            raise Refused(f'{path.name} starts over without an end')
        except SystemExit as e:
            if e.code in (None, 0): return
            if isinstance(e.code, str): out.write(e.code + '\n')
        except Refused: raise
        except MemoryError: raise Refused('not enough memory') from None
        except Exception: out.write(traceback.format_exc())
        finally:
            os.environ.clear(); os.environ.update(saved[0])
            sys.argv, sys.path[:], os.execve, signal.signal, multiprocessing.Pool = saved[1:]
            gc.collect()   # a module's image and instruction tables, some hundred MB, hang in the cycle of the tool's own functions
        raise Refused(f'{path.name}: ' + (out.tail.strip().splitlines() or ['no reason given'])[-1][:400])


def profile(title):
    """The game's profile, Refused without one: a provisional one is made by booting the game in the Mac host"""
    sys.path[:0] = [p for p in (str(ROOT / 'dm/games'), str(ROOT / 'dm/tools')) if p not in sys.path]
    import game
    if not (ROOT / 'dm/games' / title / 'game.tsv').is_file(): raise Refused(f'nxnative has no profile of the game {title}')
    return game.load(title)


def build_id(path):
    with open(path, 'rb') as f: head = f.read(0x60)
    if head[:4] != b'NSO0': raise Refused(f'{Path(path).name} is not a code module')
    return head[0x40:0x50].hex()


def aarch64(npdm):
    with open(npdm, 'rb') as f: d = f.read(16)
    return d[:4] == b'META' and bool(d[0xC] & 1)


def version_row(g, exefs):
    """The profile's version these modules are, or None for a build nxnative was not tried with"""
    main = build_id(Path(exefs) / 'main')
    return next((v for v, b in g.builds().items() if b.get('main') == main), None)


def rewrite(title, exefs, romfs, dlc, out, work, say=lambda text, done, total, step=0: None):
    """The modules in the folder exefs, and those the game loads itself from its files, rewritten into the folder out. romfs: its image; dlc: the add-on images → the module names main loads with"""
    g, exefs, out, work = profile(title), Path(exefs), Path(out), Path(work)
    if not aarch64(exefs / 'main.npdm'): raise Refused('a 32-bit game: only 64-bit ones are translated on the device so far')
    if g.get('programs', ''): raise Refused('a game of several programs: these are not translated on the device so far')
    mods = g.modules_in(exefs)
    if 'main' not in mods: raise Refused('the game has no main code module')
    env = {'DM_GAME': title}
    nros = work / 'nro'
    src = {m: exefs / m for m in mods}
    out.mkdir(parents=True, exist_ok=True)
    if nrr(romfs):
        say('nro', 0, 1)
        args = [romfs, nros, '--missing-ok']
        for d in dlc: args += ['--extra', d]
        run_tool('dm/tools/nro_collect.py', args, work / 'nro_collect.log', env)
        if (nros / 'missing.tsv').is_file():
            optional = set(g.words('nro_optional', ''))
            if any(ln.split('\t')[0] not in optional for ln in (nros / 'missing.tsv').read_text().splitlines() if ln):
                raise Refused('the game unpacks a part of its code while it runs: this is not translated on the device so far')
        rows = (nros / 'nro.tsv').read_text(encoding='utf-8')
        src |= {n: nros / f'{n}.nro' for n in (ln.split('\t')[0] for ln in rows.splitlines() if ln and not ln.startswith(('#', 'refused\t')))}
        (out / 'nro.tsv').write_text(rows, encoding='utf-8')
    total = sum(p.stat().st_size for p in src.values()); done = 0   # say: bytes of the modules, counted on within one by the share of its time
    for m, p in src.items():
        say(m, done, total)
        if not all((out / f'{m}.{e}').is_file() for e in EXTS):
            part = work / 'part'
            run_tool('dm/tools/patch_nso.py', [p, part, m], work / f'rewrite_{m}.log', env, lambda step, share: say(m, done + int(share * p.stat().st_size), total, step))
            lack = [e for e in EXTS if not (part / f'{m}.{e}').is_file()]
            if lack: raise Refused(f'{m}: the rewriter wrote no {", ".join(lack)}')
            for f in part.glob(f'{m}.*'): os.replace(f, out / f.name)
        done += p.stat().st_size
    say('', total, total)
    return mods


def nrr(image):
    """Whether the game registers modules of its own (.nrr files among its files)"""
    import romfs
    return any(True for _ in romfs.Path(str(image)).rglob('*.nrr'))
