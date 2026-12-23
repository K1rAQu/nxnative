"""A game's shaders translated on the device: what dm/gfx/tools/dmsh_live.py does for one stage, inside a process that cannot start another one.

dmsh_build.py stays as it is. Its definitions (all of it up to where it plans a build) are run once for a game, and its job_for and finish are then called for each shader; the programs it
starts, dmsh_xlate and spirv-cross, are libraries here (Programs). The output is what the engine's runtime path reads (dm/gfx/nvn/nvn_live.inc): <key>_b.json and the Metal sources
<key>_b*.runtime.metal in a folder per shader.

NVN2's stages (Switch 2, Ampere code) go the same way, vertex to compute, task and mesh. What a stage needs besides its own bytes is what the pixel shaders drawn with it read: the engine
gives the program headers of the pixel stages it was seen with (the file pixels), and a vertex or mesh shader writes what they read and it does not (Shaders.partners).

Not covered, as in dmsh_live.py: what needs the whole library (an NVN1 vertex shader's padding, mesh libraries for geometry shaders). Ray tracing modules, which the packer links into
one library (dmsh_rt.py), are refused; the engine skips their dispatches.
"""
import ctypes, json, os, re, shutil, struct, subprocess, sys, tempfile, threading, traceback
from pathlib import Path

ROOT = Path(os.environ.get('NX_SOURCES') or Path(__file__).resolve().parents[2])   # the repository, or its copy in the app
TOOLS = ROOT / 'dm/gfx/tools'
END = '\nkeys = build_keys('   # dmsh_build.py: the definitions end here and a build begins
STAGES = ('vs', 'ps', 'cs', 'gs', 'hs', 'ds', 'ts', 'ms')
SPH2 = 0x80   # bytes of an NVN2 program header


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


CAST = re.compile(r'as_type<u?int\d?>\((?=\s*(in\.)?(\w+))')   # a cast may hold another
LOCAL = re.compile(r'\b(?:float\d?|uint\d?|int\d?)\s+([A-Za-z_]\w*)\s*=\s*in\.(\w+)')


def float_int_uses(strip):
    """dmsh_vin._float_int_uses, which searches the whole shader again for every input (a quarter of all the time a game's shaders took), in one pass. strip: the script's _FMNMX_RE"""
    def uses(members, body):
        scan = strip.sub('', body)
        inputs, names = set(), set()
        for m in CAST.finditer(scan):
            at = m.start()
            if at and (scan[at - 1].isalnum() or scan[at - 1] == '_'): continue
            if m[1]: inputs.add(m[2])
            names.add('in' if m[1] else m[2])
        inputs.update(n for v, n in LOCAL.findall(scan) if v in names)
        return [x for x in members if x[0] == 'float4' and x[1] in inputs]
    return uses


def control_facts(stage, control, nvn2):
    """What shader_split.py reads for the answer table (write_packages): a compute shader's thread group and shared memory"""
    if stage != 'cs': return {}
    x, y, z, shared = struct.unpack_from('<4I', control, 0x58 if nvn2 else 0x748)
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
        import dmsh_chain, dmsh_pch, dmsh_vin, dmsh_wrap, tool_lock
        # The app's sources are those the engine beside them was built from: their digest was taken then (build_app.sh), and the libraries are no programs to hash
        dmsh_chain.version = lambda: chain
        dmsh_chain.xlate_source_sha = lambda *a: 'library'
        tool_lock.check_tools = lambda *a, **k: []
        dmsh_pch.spawn_run = programs.run
        dmsh_wrap.wrap_signed_integers = programs.wrapper(dmsh_wrap.wrap_signed_integers)
        dmsh_vin._float_int_uses = float_int_uses(dmsh_vin._FMNMX_RE)
        self.ns = self.definitions(programs)
        import shader_split
        self.split = shader_split
        self.reads, self.mesh = {}, None   # of the shader being translated (partners)
        self.ns['partner_inputs'] = lambda key: set(self.reads)
        self.ns['partner_reads'] = lambda key: self.mesh_reads()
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

    def partners(self, pixels):
        """{location: component mask} the NVN2 pixel shaders read whose program headers follow one another in pixels"""
        got = {}
        for o in range(0, len(pixels) - SPH2 + 1, SPH2):
            for n, mask in self.ns['dmsh_meshstage'].pixel_reads(pixels[o:o + SPH2]).items(): got[n] = got.get(n, 0) | mask
        return got

    def mesh_reads(self):
        """dmsh_build.py partner_reads for a mesh shader that may be drawn with other pixel shaders later: all of its own outputs whole, and what the known pixel shaders read besides. Where
        that is past Metal's 32 KB of declared outputs, only what it writes and what they read"""
        tool, i = self.ns['dmsh_meshstage'], self.mesh
        if not i or i['kind'] != 'ms': return None
        vertex, prim = ({n: c for n, c in tool._members(i[k]).items() if isinstance(n, int)} for k in ('vertex', 'primitive'))
        whole = {n: 0xf for n in (*vertex, *prim, *self.reads)}
        words = i['max_v'] * (5 + 4 * len(self.reads.keys() - vertex.keys() - prim.keys()) + sum(tool._width(c, 0xf) for c in vertex.values()))
        words += i['max_p'] * (1 + sum(tool._width(c, 0xf) for c in prim.values()))
        return whole if 4 * words <= tool.METAL_MAX_SHARED else dict(self.reads)

    def translate(self, key, control, code, out, pixels=b''):
        """One shader's files into the folder out (made whole or not at all) → its stage's name. ValueError with the reason when it cannot be translated. pixels: see partners"""
        split, ns = self.split, self.ns
        nvn2 = split.nvn2_ctl(control)
        stage = split.glslc_stage(control, code)
        if stage == 'rt': raise ValueError('a ray tracing module, which is not translated on the device')
        if stage not in STAGES: raise ValueError('a stage of an unknown kind')
        if reason := split.check(key, stage, control, code): raise ValueError(reason)
        if split.skey(control, code) != key: raise ValueError('its bytes differ from its key')
        name = stage + '_live.bin'
        record = struct.pack('<8s8s24xII8x', b'BTCDBTCD', bytes.fromhex(key), len(control), len(code)) + code + control
        out = Path(out)
        with self.lock:   # the build's tables and its folder for the outputs are one for all
            folder = Path(tempfile.mkdtemp(prefix='stage_', dir=self.work))
            ready = folder / 'out'; ready.mkdir()
            ns['loc'][key], ns['pc_of'][key] = (name, 0), '/live'
            facts = {**control_facts(stage, control, nvn2), **self.manual.get(key, {})}
            if facts: ns['FACTS'][key] = facts
            ns['STAGE_DIR']['mac'] = str(ready); ns['w'] = str(folder)
            try:
                job, c1 = ns['job_for'](key, name, record, str(folder))
                self.reads, self.mesh = self.partners(pixels) if nvn2 else {}, job.get('mesh_stage')
                if self.reads: ns['PAIRS'][key] = {'live'}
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
                for t in ('loc', 'pc_of', 'FACTS', 'PAIRS'): ns[t].pop(key, None)
                shutil.rmtree(folder, ignore_errors=True)
        return split.STAGE_NAME[stage]


def request(shaders, cache, folder, key):
    """The engine's request (nvn_live.inc: the files control and code in a folder, and pixels where it knows some) answered with result.json beside them → 0, or 1 with the reason on stderr"""
    folder = Path(folder)
    try:
        out = Path(cache) / 'source' / shaders.chain / key
        known = out / 'stage'
        stage = known.read_text() if known.is_file() else ''
        if stage not in shaders.split.STAGE_NAME.values():   # none, or one cut short
            pixels = folder / 'pixels'
            stage = shaders.translate(key, (folder / 'control').read_bytes(), (folder / 'code').read_bytes(), out, pixels.read_bytes() if pixels.is_file() else b'')
            known.write_text(stage)
        (folder / 'result.json').write_text(json.dumps({'stage': stage, 'directory': str(out)}))
        return 0
    except SystemExit as e: print(f'[RED] shader {key}: {e}', file=sys.stderr, flush=True)
    except (OSError, ValueError, KeyError, IndexError, struct.error, subprocess.SubprocessError) as e:
        print(f'[RED] shader {key}: {type(e).__name__}: {e}', file=sys.stderr, flush=True)
    except Exception: print(f'[RED] shader {key}:\n{traceback.format_exc()}', file=sys.stderr, flush=True)
    return 1
