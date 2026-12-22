"""What preparing a game needs, tried step by step inside one process: Python, its compiled modules, threads, the .NET shader translator and spirv-cross as libraries.
main.m runs this file with NX_LOG (the log's path), NX_RES (the app's Resources) and NX_WORK (a folder to write in). Each step's name is in the log before the step starts, so a crash
names itself. The last line is RESULT: <passed> of <all>."""
import ctypes, hashlib, json, os, sys, time, traceback
from pathlib import Path

RES, WORK = Path(os.environ['NX_RES']), Path(os.environ['NX_WORK'])
LOG = open(os.environ['NX_LOG'], 'a', encoding='utf-8')
EXT = os.environ.get('NX_LIB_EXT', 'dylib')   # so: this file's own check on Linux
STEPS, LIBS = [], {}


def say(text):
    LOG.write(text + '\n'); LOG.flush()
    print('nxprobe: ' + text, file=sys.stderr, flush=True)

def step(name):
    def add(f): STEPS.append((name, f)); return f
    return add


@step('Python')
def python():
    return f'{sys.version.split()[0]}, {sys.platform}, {os.cpu_count()} processors'

@step('standard modules')
def modules():
    import bz2, concurrent.futures, lzma, mmap, sqlite3, struct, subprocess, tempfile, threading, zlib   # noqa: F401
    data = bytes(range(256)) * 4096
    for m in (zlib, bz2, lzma):
        if m.decompress(m.compress(data)) != data: raise ValueError(f'{m.__name__} does not give the data back')
    db = sqlite3.connect(WORK / 'probe.db')
    db.execute('create table if not exists t (k text primary key, v blob)')
    db.execute('insert or replace into t values (?, ?)', ('a', data)); db.commit()
    if db.execute('select v from t').fetchone()[0] != data: raise ValueError('sqlite3 does not give the data back')
    db.close()
    return 'zlib, bz2, lzma, sqlite3'

@step('files')
def files():
    import mmap
    a, b = WORK / 'a.bin', WORK / 'b.bin'
    data = os.urandom(1 << 20) * 32
    t = time.perf_counter()
    a.write_bytes(data); os.replace(a, b)
    with open(b, 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        if hashlib.sha256(m).digest() != hashlib.sha256(data).digest(): raise ValueError('a mapped file reads back different')
    b.unlink()
    return f'32 MB written, mapped and hashed in {time.perf_counter() - t:.2f} s'

@step('speed of Python')
def speed():
    t = time.perf_counter(); x = 0
    for i in range(3_000_000): x = (x * 31 + i) & 0xffffffff
    return f'3 million steps in {time.perf_counter() - t:.2f} s'

@step('threads')
def threads():
    from concurrent.futures import ThreadPoolExecutor
    block = bytes(16 << 20)
    def job(i): return hashlib.sha256(block + bytes([i])).hexdigest()
    t = time.perf_counter(); one = [job(i) for i in range(4)]; t1 = time.perf_counter() - t
    t = time.perf_counter()
    with ThreadPoolExecutor(4) as ex: four = list(ex.map(job, range(4)))
    if one != four: raise ValueError('threads give other results')
    return f'4 jobs: {t1:.2f} s one after another, {time.perf_counter() - t:.2f} s in 4 threads'

@step('compiled module (lz4)')
def lz4():
    import lz4.block
    data = b'nxnative' * 100000
    if lz4.block.decompress(lz4.block.compress(data)) != data: raise ValueError('lz4 does not give the data back')
    return lz4.__version__

@step('compiled module (zstd)')
def zstd():
    from compression import zstd   # Python 3.14: what a NUP's files are packed with (scripts/pack_nup.py)
    data = bytes(range(256)) * 65536
    if zstd.decompress(zstd.compress(data)) != data: raise ValueError('zstd does not give the data back')
    return '.'.join(map(str, zstd.zstd_version_info))

@step('disassembler (capstone)')
def capstone():
    import capstone
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM); md.detail = True
    got = [f'{i.mnemonic} {i.op_str}'.strip() for i in md.disasm(bytes.fromhex('fd7bbfa9' '200080d2' 'c0035fd6'), 0x1000)]
    if got != ['stp x29, x30, [sp, #-0x10]!', 'mov x0, #1', 'ret']: raise ValueError(f'wrong instructions: {got}')
    return capstone.__version__

@step('call back from C into Python')
def callback():
    kind = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int))
    a = (ctypes.c_int * 5)(5, 1, 4, 2, 3)
    qsort = ctypes.CDLL(None).qsort; qsort.restype = None
    qsort(a, ctypes.c_size_t(5), ctypes.c_size_t(4), kind(lambda x, y: x[0] - y[0]))
    if list(a) != [1, 2, 3, 4, 5]: raise ValueError(f'not sorted: {list(a)}')
    return 'called'

@step('.NET library: load')
def net_load():
    lib = LIBS['xlate'] = ctypes.CDLL(str(RES / f'lib/libdmsh_xlate.{EXT}'))
    lib.nx_xlate.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    return 'loaded'

@step('.NET library: first call')
def net_call():
    buf = ctypes.create_string_buffer(65)
    LIBS['xlate'].nx_xlate_source_sha(buf, 65)
    want = json.loads((RES / 'shaders/build.json').read_text())['xlate_source']
    if buf.value.decode() != want: raise ValueError(f'source digest {buf.value!r}, built from {want}')
    return want

@step('.NET library: exception')
def net_exception():
    got = LIBS['xlate'].nx_xlate_exception_test(20)
    if got != 42: raise ValueError(f'the answer is {got}')
    return 'thrown and caught'

@step('.NET library: SHA-256 and AES')
def net_crypto():
    speed = ctypes.c_double()
    got = LIBS['xlate'].nx_crypto_test(ctypes.byref(speed))
    if got: raise ValueError(f'check {got} failed')
    return f'right, {speed.value:.0f} MB/s'

def translate(out, repeat=1):
    out.mkdir(exist_ok=True)
    jobs = json.loads((RES / 'shaders/jobs.json').read_text())
    all_jobs = [dict(j, key=f'{j["key"]}.{r}' if r else j['key'], code=str(RES / 'shaders' / j['code'])) for r in range(repeat) for j in jobs]
    for j in all_jobs: (out / f'{j["key"]}.spv').unlink(missing_ok=True)   # no answer of an earlier run
    (out / 'jobs.json').write_text(json.dumps(all_jobs))
    t = time.perf_counter()
    code = LIBS['xlate'].nx_xlate(str(out / 'jobs.json').encode(), str(out).encode())
    t = time.perf_counter() - t
    if code: raise ValueError(f'the translator answered {code}')
    lost = [j['key'] for j in all_jobs if not (out / f'{j["key"]}.spv').is_file()]
    if lost: raise ValueError(f'{len(lost)} of {len(all_jobs)} shaders were not translated: {lost[:4]}')
    return len(all_jobs), t

@step('shader translation')
def translation():
    n, t = translate(WORK / 'spv')
    want = json.loads((RES / 'shaders/expected.json').read_text())
    other = [k for k, v in want.items() if hashlib.sha256((WORK / 'spv' / f'{k}.spv').read_bytes()).hexdigest() != v['spv']]
    if other: raise ValueError(f'{len(other)} of {n} differ from the Mac: {other[:4]}')
    return f'{n} shaders in {t:.2f} s, the same as on the Mac'

@step('spirv-cross library')
def cross():
    lib = ctypes.CDLL(str(RES / f'lib/libspirv_cross_nx.{EXT}'))
    lib.nx_spirv_to_msl.restype = ctypes.c_void_p
    lib.nx_spirv_to_msl.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    lib.nx_free.argtypes = [ctypes.c_void_p]; lib.nx_free.restype = None
    def msl(data):
        err = ctypes.c_void_p()
        p = lib.nx_spirv_to_msl(data, len(data) // 4, 1, ctypes.byref(err))
        q = p or err.value
        text = ctypes.string_at(q) if q else b'no answer'
        if q: lib.nx_free(q)
        return bool(p), text
    if msl(b'\0' * 64)[0]: raise ValueError('a broken module was taken')   # a C++ exception inside the library
    want = json.loads((RES / 'shaders/expected.json').read_text()); other = []
    t = time.perf_counter()
    for k, v in want.items():
        ok, text = msl((WORK / 'spv' / f'{k}.spv').read_bytes())
        if not ok: raise ValueError(f'{k}: {text.decode(errors="replace")}')
        if hashlib.sha256(text.rstrip(b'\n')).hexdigest() != v['msl']: other.append(k)
    if other: raise ValueError(f'{len(other)} of {len(want)} differ from the Mac: {other[:4]}')
    return f'{len(want)} shaders in {time.perf_counter() - t:.2f} s, the same as on the Mac'

@step('speed of the translation')
def translation_speed():
    n, t = translate(WORK / 'many', 10)
    return f'{n} small shaders in {t:.2f} s, {1000 * t / n:.1f} ms each, one thread'

@step('translation in 4 threads')
def translation_threads():
    from concurrent.futures import ThreadPoolExecutor
    t = time.perf_counter()
    with ThreadPoolExecutor(4) as ex: n = sum(r[0] for r in ex.map(lambda i: translate(WORK / f'thread{i}', 5), range(4)))
    t = time.perf_counter() - t
    return f'{n} small shaders in {t:.2f} s, {1000 * t / n:.1f} ms each'


def main():
    passed = 0
    for i, (name, f) in enumerate(STEPS, 2):   # step 1 is main.m's: Python's own start
        say(f'{i}. {name} ...')
        try:
            say(f'   OK: {f()}'); passed += 1
        except BaseException as e:
            say(f'   FAILED: {type(e).__name__}: {e}')
            print(traceback.format_exc(), file=sys.stderr, flush=True)
    say(f'RESULT: {passed + 1} of {len(STEPS) + 1}')
    return passed == len(STEPS)

NX_OK = main()
