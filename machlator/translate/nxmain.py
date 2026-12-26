"""What host.c calls: nup_scan and nup_unpack (a game's .nup file), prepare (an unpacked game made ready to start) and settings (what a game can be set to) in NxNative's own process, and
shader (one shader) in the engine's."""
import ctypes, os, shutil, sys, time, traceback
from pathlib import Path

DONE, FAILED, NOTHING, STOPPED, FULL = 0, 1, 2, 7, 6   # the unpacking library's codes (main.m failure_text)
S_CODE, S_PACK = 10, 11                    # its stages go up to 5


class Progress(ctypes.Structure):   # main.m nxu_progress
    _fields_ = [('stage', ctypes.c_int32), ('cancel', ctypes.c_int32), ('done', ctypes.c_int64), ('total', ctypes.c_int64), ('detail', ctypes.c_char * 256)]


class Stopped(BaseException): pass


def teller(address):
    """→ what a stage calls with how far it is; it ends the work when the player pressed Stop"""
    p = Progress.from_address(address) if address else Progress()
    def say(stage, detail, done, total):
        if p.cancel: raise Stopped()
        p.detail = detail.encode()[:255]; p.done, p.total, p.stage = done, total, stage
    return say


def nup(text, address, least, work):
    """A call about .nup files; text: the log, then lines of its own; work(nxnup, lines, say for the log, tell) → its text"""
    tell = teller(address)
    try:
        import nxnup
        import lz4.block   # pack_nup.py asks for it only at a file's first block
        if not nxnup.pack.zstd: return FAILED, 'Python has no zstd'
        log, *lines = [ln for ln in text.split('\n') if ln]
        if len(lines) < least: return NOTHING, 'no files'
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, 'a', encoding='utf-8') as f:
            def say(s): f.write(f'[nup] {s}\n'); f.flush()
            try: return DONE, work(nxnup, lines, say, tell)
            except nxnup.Fail as e: say(f'[RED] {e.code}: {e.text}'); return e.code, e.text
            except Stopped: say('stopped'); return STOPPED, ''
            except BaseException: say('[RED] ' + traceback.format_exc()); raise
    except Stopped: return STOPPED, ''
    except OSError as e: return (FULL, '') if e.errno == 28 else (FAILED, f'{e.strerror or e}')
    except MemoryError: return FAILED, 'not enough memory'
    except BaseException as e:
        traceback.print_exc()
        return FAILED, f'{type(e).__name__}: {e}'


def nup_scan(text, address):
    """text: lines of the log and the .nup files → nxnup.scan's lines"""
    return nup(text, address, 1, lambda m, files, say, tell: m.scan(files, Path(text.split('\n')[0]).parent, say, tell))


def nup_unpack(text, address):
    """text: lines of the log, the .nup file, the title ID, the folder for games and its free bytes → the build folder"""
    return nup(text, address, 4, lambda m, a, say, tell: str(m.unpack(a[0], int(a[1], 16), a[2], int(a[3]), say, tell)))


def prepare(text, address):
    """text: lines of the game's folder (<title ID>_build), the launcher's file, the language wanted and NxNative's version; address: the progress → (code, text)"""
    import nxcode, nxpack
    say = teller(address)   # its detail while the code is rewritten: the step (nxwatch.STEPS) and the module
    began = time.monotonic()
    try:
        build, launcher, want, version = (text.split('\n') + [''])[:4]
        build = Path(build); info = nxpack.read_marker(build)
        if info.get('state') not in ('unpacked', 'ready'): return FAILED, 'the game is not unpacked whole'
        extract = build / 'extract' / f'v{info["version"]}'
        romfs, aoc = nxpack.find(build, info)
        if not romfs: return FAILED, 'the game\'s files are missing: add it again'
        work = build / 'translate'; code = work / 'code'
        shutil.rmtree(code, ignore_errors=True)
        dlc = sorted(aoc.glob('*.img')) if aoc else []
        g = nxcode.profile(info['title'])
        row = nxcode.version_row(g, extract / 'ExeFS')
        print(f'[translate] {info["title"]} {info.get("display")}: ' + (f'the profile\'s version {row}' if row else 'a version nxnative was not tried with'), file=sys.stderr, flush=True)
        mods = nxcode.rewrite(info['title'], extract / 'ExeFS', romfs, dlc, code, work, lambda m, done, total, step=0: say(S_CODE, f'{step} {m}', done, total))
        print(f'[translate] {" ".join(mods)} rewritten in {time.monotonic() - began:.0f} s', file=sys.stderr, flush=True)
        say(S_PACK, '', 0, 1)
        nxpack.write_marker(build, dict(info, state='unpacked'))   # an app made before gives its files to the new one: until that is whole there is none
        app = nxpack.pack(build, info, code, mods, g.dir, launcher, want)
        try: for_machlator(app, version)
        except Exception: traceback.print_exc()   # the game starts without them; the window tries again
        nxpack.write_marker(build, dict(info, state='ready', app=app.name))
        shutil.rmtree(code, ignore_errors=True)
        return DONE, str(app) + ('' if info.get('odd', '0') == '0' else '\nodd') + ('' if row else '\nuntried')
    except Stopped: return STOPPED, ''
    except nxcode.Refused as e: return FAILED, str(e)
    except OSError as e:
        traceback.print_exc()
        return (FULL, '') if e.errno == 28 else (FAILED, f'{e.strerror or e} {e.filename or ""}'.strip())
    except MemoryError: return FAILED, 'not enough memory'
    except BaseException as e:   # a SystemExit too: nothing here may end the app
        traceback.print_exc()
        return FAILED, f'{type(e).__name__}: {e}'


def for_machlator(app, version):
    """What Machlator's library shows of a game: its icon and its list of settings"""
    import nxpack, nxsettings
    nxpack.give_icon(app)
    nxsettings.write_lists(app, version)


def settings(text, address):
    """text: lines of the game's app and the language of the texts → (code, nxsettings.rows' lines). With a third line, NxNative's version: for_machlator, and no lines"""
    try:
        import nxsettings
        app, language, *version = text.split('\n')
        if version: for_machlator(app, version[0]); return DONE, ''
        return DONE, nxsettings.rows(app, language)
    except ValueError as e: return FAILED, str(e)
    except BaseException as e:
        traceback.print_exc()
        return FAILED, f'{type(e).__name__}: {e}'


_shaders = None
_broken = -1e9   # when the translator last could not be started
AGAIN = 10         # seconds until the next try: a game asks for thousands of shaders, and each try costs a tenth of a second of a core
_count = [0, 0.0]


def shader(library_folder, profile, cache, chain, folder, key, worker):
    """The engine's request (nxshaders.request) → 0 when it is answered. worker: which of host.c's threads this is, each with an interpreter and a folder of its own"""
    global _shaders, _broken
    try:
        import nxshaders
        if _shaders is None or _shaders.chain != chain:
            if time.monotonic() - _broken < AGAIN: return 1
            lib = Path(library_folder)
            _broken = time.monotonic()
            _shaders = nxshaders.Shaders(nxshaders.Programs(lib / f'libdmsh_xlate{SUFFIX}', lib / f'libspirv_cross_nx{SUFFIX}'), profile, Path(cache) / f'work{worker or ""}', chain)
        t = time.monotonic()
        r = nxshaders.request(_shaders, cache, folder, key)
        _count[0] += 1; _count[1] += time.monotonic() - t
        if _count[0] % 50 == 0: print(f'[translate] worker {worker}: {_count[0]} shaders, {_count[1]:.1f} s in all', file=sys.stderr, flush=True)
        return r
    except BaseException:
        traceback.print_exc()
        return 1


SUFFIX = '.dylib' if sys.platform == 'darwin' else '.so'
