"""What host.c calls: prepare (an unpacked game made ready to start) and settings (what a game can be set to) in NxNative's own process, and shader (one shader) in the engine's."""
import ctypes, os, shutil, sys, time, traceback
from pathlib import Path

DONE, FAILED, STOPPED, FULL = 0, 1, 7, 6   # the unpacking library's codes (main.m failure_text)
S_CODE, S_PACK = 10, 11                    # its stages go up to 5


class Progress(ctypes.Structure):   # main.m nxu_progress
    _fields_ = [('stage', ctypes.c_int32), ('cancel', ctypes.c_int32), ('done', ctypes.c_int64), ('total', ctypes.c_int64), ('detail', ctypes.c_char * 256)]


class Stopped(BaseException): pass


def prepare(text, address):
    """text: lines of the game's folder (<title ID>_build), the launcher's file and the language wanted; address: the progress → (code, text)"""
    import nxcode, nxpack
    p = Progress.from_address(address) if address else Progress()
    def say(stage, detail, done, total):   # detail while the code is rewritten: the step (nxwatch.STEPS) and the module
        if p.cancel: raise Stopped()
        p.detail = detail.encode()[:255]; p.done, p.total, p.stage = done, total, stage
    began = time.monotonic()
    try:
        build, launcher, want = text.split('\n')[:3]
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
        nxpack.write_marker(build, dict(info, state='ready', app=app.name))
        shutil.rmtree(code, ignore_errors=True)
        return DONE, str(app) + ('' if row else '\nuntried')
    except Stopped: return STOPPED, ''
    except nxcode.Refused as e: return FAILED, str(e)
    except OSError as e:
        traceback.print_exc()
        return (FULL, '') if e.errno == 28 else (FAILED, f'{e.strerror or e} {e.filename or ""}'.strip())
    except MemoryError: return FAILED, 'not enough memory'
    except BaseException as e:   # a SystemExit too: nothing here may end the app
        traceback.print_exc()
        return FAILED, f'{type(e).__name__}: {e}'


def settings(text, address):
    """text: lines of the game's app and the language of the texts → (code, nxsettings.rows' lines)"""
    try:
        import nxsettings
        app, language = text.split('\n')[:2]
        return DONE, nxsettings.rows(app, language)
    except ValueError as e: return FAILED, str(e)
    except BaseException as e:
        traceback.print_exc()
        return FAILED, f'{type(e).__name__}: {e}'


_shaders = None
_count = [0, 0.0]


def shader(library_folder, profile, cache, chain, folder, key, worker):
    """The engine's request (nxshaders.request) → 0 when it is answered. worker: which of host.c's threads this is, each with an interpreter and a folder of its own"""
    global _shaders
    import nxshaders
    try:
        if _shaders is None or _shaders.chain != chain:
            lib = Path(library_folder)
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
