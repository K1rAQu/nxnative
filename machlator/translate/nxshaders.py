"""A game's shaders translated on the device: what dm/gfx/tools/dmsh_live.py does for one stage, inside a process that cannot start another one.

dmsh_build.py stays as it is. Its definitions (all of it up to where it plans a build) are run once for a game, and its job_for and finish are then called for each shader; the programs it
starts, dmsh_xlate and spirv-cross, are libraries here (Programs). The output is what the engine's runtime path reads (dm/gfx/nvn/nvn_live.inc): <key>_b.json and the Metal sources
<key>_b*.runtime.metal in a folder per shader.

Not covered, as in dmsh_live.py: what needs the whole library (a vertex shader's padding for its pixel shaders, mesh libraries), and NVN2's stages.
"""
import ctypes, json, os, shutil, struct, subprocess, sys, tempfile, threading, traceback
from pathlib import Path

ROOT = Path(os.environ.get('NX_SOURCES') or Path(__file__).resolve().parents[2])   # the repository, or its copy in the app
TOOLS = ROOT / 'dm/gfx/tools'
END = '\nkeys = build_keys('   # dmsh_build.py: the definitions end here and a build begins
STAGES = ('vs', 'ps', 'cs', 'gs', 'hs', 'ds')


class Programs:
    """dmsh_xlate and spirv-cross as libraries, behind the calls that would start them (dmsh_pch.spawn_run and subprocess.run)."""
    def __init__(self, xlate, cross):
        self.xlate, self.cross = ctypes.CDLL(str(xlate)), ctypes.CDLL(str(cross))
        self.xlate.nx_xlate.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        self.xlate.nx_xlate_last_errors.argtypes = [ctypes.c_char_p, ctypes.c_int]
        for f in (self.cross.nx_spirv_to_msl, self.cross.nx_spirv_to_glsl):
            f.restype = ctypes.c_void_p
            f.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        self.cross.nx_free.argtypes = [ctypes.c_void_p]; self.cross.nx_free.restype = None
        self.cross.nx_wrap_signed.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t)]

    def wrapper(self, script):
        """dmsh_wrap.wrap_signed_integers through the library; what the library does not take goes to the script, whose errors are the ones reported"""
        def wrap(data):
            out, n = ctypes.c_void_p(), ctypes.c_size_t()
            r = self.cross.nx_wrap_signed(data, len(data) // 4, ctypes.byref(out), ctypes.byref(n)) if len(data) % 4 == 0 else -1
            if r < 0: return script(data)
            if not r: return data
            try: return ctypes.string_at(out.value, n.value * 4)
            finally: self.cross.nx_free(out)
        return wrap

    def convert(self, call, path, option):   # → (whether it was converted, the text or the reason)
        data = Path(path).read_bytes()
        error = ctypes.c_void_p()
        p = call(data, len(data) // 4, option, ctypes.byref(error))
        q = p or error.value
        text = ctypes.string_at(q).decode('utf-8', 'replace') if q else 'no answer'
        if q: self.cross.nx_free(q)
        return bool(p), text

    def run(self, args, **options):
        args = [os.fspath(a) for a in args]
        name = os.path.basename(args[0])
        if name == 'dmsh_xlate' and len(args) == 3:
            code = self.xlate.nx_xlate(args[1].encode(), args[2].encode())
            buf = ctypes.create_string_buffer(65536)
            self.xlate.nx_xlate_last_errors(buf, len(buf))
            r = subprocess.CompletedProcess(args, code, '', buf.value.decode('utf-8', 'replace'))
        elif name == 'spirv-cross': r = self.spirv_cross(args)
        else: raise OSError(f'{name}: this device starts no other programs')
        if options.get('check') and r.returncode: raise subprocess.CalledProcessError(r.returncode, args, r.stdout, r.stderr)
        return r

    def spirv_cross(self, args):
        rest, out, spv, glsl, pad = args[1:], None, None, False, False
        if rest == ['--version']: return subprocess.CompletedProcess(args, 0, 'library\n', '')
        i = 0
        while i < len(rest):
            a = rest[i]
            if a == '--output': out = rest[i + 1]; i += 1
            elif a == '--version': glsl = rest[i + 1] == '450'; i += 1
            elif a == '--msl-version':
                if rest[i + 1] != '30200': raise ValueError(f'spirv-cross library: Metal {rest[i + 1]}')
                i += 1
            elif a == '--msl-pad-fragment-output': pad = True
            elif a in ('--msl', '--msl-argument-buffers', '--msl-texture-buffer-native'): pass
            elif not a.startswith('-') and spv is None: spv = a
            else: raise ValueError(f'spirv-cross library: unknown option {a}')
            i += 1
        ok, text = self.convert(self.cross.nx_spirv_to_glsl if glsl else self.cross.nx_spirv_to_msl, spv, int(pad))
        if not ok: return subprocess.CompletedProcess(args, 1, '', text)
        if out: Path(out).write_text(text, encoding='utf-8'); text = ''
        return subprocess.CompletedProcess(args, 0, text, '')


def control_facts(stage, control):
    """What shader_split.py reads for the answer table: a compute shader's thread group and shared memory (NVN1)"""
    if stage != 'cs': return {}
    x, y, z, shared = struct.unpack_from('<4I', control, 0x748)
    return {'local': [x, y, z], 'shared': (shared + 15) // 16 * 16}


class Shaders:
    """The translation of one game's shaders. profile: a folder with its game.tsv; work: a folder to write in"""
    def __init__(self, programs, profile, work, chain):
        self.lock = threading.Lock()
        self.chain = chain
        self.work = Path(work); self.work.mkdir(parents=True, exist_ok=True)
        own = self.work / 'profile' / Path(profile).name
        shutil.rmtree(own, ignore_errors=True); own.mkdir(parents=True)
        for n in ('game.tsv', 'bf_want.tsv', 'shader_facts_manual.tsv'):
            if (Path(profile) / n).is_file(): shutil.copyfile(Path(profile) / n, own / n)
        for n in ('shader_map.tsv', 'shader_facts.tsv', 'shader_pairs.tsv'): (own / n).write_bytes(b'')   # not touch(): it sets the time first and makes no file when a system without utimensat says that worked
        os.putenv = os.unsetenv = lambda *a: None   # the tools read os.environ: the process's own environment is left alone, the game and the other workers use it meanwhile
        os.environ.update(DM_GAME=str(own), DMSH_SOURCE_ONLY='1', DMSH_TARGETS='mac', J='1', DMSH_PROCS='0', WORK=str(self.work))
        for n in ('IOSOUT', 'DMSH_CAS', 'DMSH_PREFILL', 'DMSH_PROGRESS', 'XLATE', 'SPIRV_CROSS'): os.environ.pop(n, None)
        for p in (TOOLS, ROOT / 'dm/tools', ROOT / 'dm/games'):
            if str(p) not in sys.path: sys.path.insert(0, str(p))
        import dmsh_chain, dmsh_pch, dmsh_wrap, tool_lock
        # The app's sources are those the engine beside them was built from: their digest was taken then (build_app.sh), and the libraries are no programs to hash
        dmsh_chain.version = lambda: chain
        dmsh_chain.xlate_source_sha = lambda *a: 'library'
        tool_lock.check_tools = lambda *a, **k: []
        dmsh_pch.spawn_run = programs.run
        dmsh_wrap.wrap_signed_integers = programs.wrapper(dmsh_wrap.wrap_signed_integers)
        self.ns = self.definitions(programs)
        import shader_split
        self.split = shader_split
        self.manual = {}
        if (own / 'shader_facts_manual.tsv').is_file():
            for ln in (own / 'shader_facts_manual.tsv').read_text(encoding='utf-8').splitlines():
                if ln.strip() and not ln.startswith('#'): k, v = ln.split('\t', 1); self.manual[k] = json.loads(v)

    def definitions(self, programs):
        path = TOOLS / 'dmsh_build.py'
        source = path.read_text(encoding='utf-8')
        if source.count(END) != 1: raise ValueError('dmsh_build.py has another shape: its build does not begin where it did')
        ns = {'__name__': 'nx_dmsh_build', '__file__': str(path), '__builtins__': __builtins__}
        argv, real = sys.argv, subprocess.run
        sys.argv = [str(path), str(self.work), str(self.work / 'library'), '0' * 16]   # a key: source-only builds want one, and no build is run
        subprocess.run = programs.run
        try: exec(compile(source.split(END)[0], str(path), 'exec'), ns)
        finally: sys.argv, subprocess.run = argv, real
        ns['MTL'] = ns['SourceOutputs']()
        return ns

    def translate(self, key, control, code, out):
        """One shader's files into the folder out (made whole or not at all) → its stage's name. ValueError with the reason when it cannot be translated"""
        split, ns = self.split, self.ns
        stage = split.glslc_stage(control, code)
        if stage not in STAGES or split.nvn2_ctl(control): raise ValueError(f'a {stage} stage of this kind is not translated on the device')
        if reason := split.check(key, stage, control, code): raise ValueError(reason)
        if split.skey(control, code) != key: raise ValueError('its bytes differ from its key')
        name = stage + '_live.bin'
        record = struct.pack('<8s8s24xII8x', b'BTCDBTCD', bytes.fromhex(key), len(control), len(code)) + code + control
        out = Path(out)
        with self.lock:   # the build's tables and its folder for the outputs are one for all
            folder = Path(tempfile.mkdtemp(prefix='stage_', dir=self.work))
            ready = folder / 'out'; ready.mkdir()
            ns['loc'][key], ns['pc_of'][key] = (name, 0), '/live'
            facts = {**control_facts(stage, control), **self.manual.get(key, {})}
            if facts: ns['FACTS'][key] = facts
            ns['STAGE_DIR']['mac'] = str(ready); ns['w'] = str(folder)
            try:
                job, c1 = ns['job_for'](key, name, record, str(folder))
                (folder / 'job.json').write_text(json.dumps([job]))
                r = ns['dmsh_pch'].spawn_run([ns['XLATE'], folder / 'job.json', folder], capture_output=True, text=True)
                if not (folder / f'{key}.spv').is_file(): raise ValueError(f'translation failed: {r.stderr.strip()[:300] or r.returncode}')
                state, reason, _ = ns['finish'](key, str(folder), job, c1)
                if state != 'ok': raise ValueError(f'{state}: {reason}')
                if not (ready / f'{key}_b.json').is_file(): raise ValueError('no reflection was written')
                for p in ready.iterdir():   # the sources of an offline compiler: the engine compiles the .runtime.metal beside them
                    if p.name.endswith('.metal') and not p.name.endswith('.runtime.metal'): p.unlink()
                out.parent.mkdir(parents=True, exist_ok=True)
                try: ready.rename(out)
                except OSError:
                    if not (out / f'{key}_b.json').is_file(): raise
            finally:
                for t in ('loc', 'pc_of', 'FACTS'): ns[t].pop(key, None)
                shutil.rmtree(folder, ignore_errors=True)
        return split.STAGE_NAME[stage]


def request(shaders, cache, folder, key):
    """The engine's request (nvn_live.inc: the files control and code in a folder) answered with result.json beside them → 0, or 1 with the reason on stderr"""
    folder = Path(folder)
    try:
        out = Path(cache) / 'source' / shaders.chain / key
        known = out / 'stage'
        stage = known.read_text() if known.is_file() else ''
        if stage not in shaders.split.STAGE_NAME.values():   # none, or one cut short
            stage = shaders.translate(key, (folder / 'control').read_bytes(), (folder / 'code').read_bytes(), out)
            known.write_text(stage)
        (folder / 'result.json').write_text(json.dumps({'stage': stage, 'directory': str(out)}))
        return 0
    except SystemExit as e: print(f'[RED] shader {key}: {e}', file=sys.stderr, flush=True)
    except (OSError, ValueError, KeyError, IndexError, struct.error, subprocess.SubprocessError) as e:
        print(f'[RED] shader {key}: {type(e).__name__}: {e}', file=sys.stderr, flush=True)
    except Exception: print(f'[RED] shader {key}:\n{traceback.format_exc()}', file=sys.stderr, flush=True)
    return 1
