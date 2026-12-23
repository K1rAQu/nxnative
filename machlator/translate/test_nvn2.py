"""nxshaders.py on NVN2 (Switch 2) shaders made up here: a control section and Ampere code for every stage, through the engine's request (the files control, code and pixels in a folder).

    test_nvn2.py <folder with libdmsh_xlate and libspirv_cross_nx> [--packer] [--keep folder]

--packer: the same shaders through dmsh_build.py itself, as the packer runs it for a source-only library (it needs the programs of dmsh_chain.py: XLATE, SPIRV_CROSS), and every file compared.
--keep: the sources written there, for a Metal compiler."""
import argparse, json, os, re, shutil, struct, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / 'dm/gfx/tools')]
import nxshaders   # noqa: E402

PROFILE = ROOT / 'dm/games/0400000000010000'   # any Switch 2 game's
RZ = 255


# ---- Ampere instructions, each waiting on every scoreboard ----
def op(code, rd=RZ, ra=RZ, *fields):
    v = code | 7 << 12 | rd << 16 | ra << 24 | (0x000fe20000000000 | 0x3f << 52) << 64
    for bit, value in fields: v |= value << bit
    return struct.pack('<QQ', v & (1 << 64) - 1, v >> 64)


def ald(rd, address, count=4, vertex=RZ, patch=0): return op(0x321, rd, RZ, (32, vertex), (40, address), (74, count - 1), (76, patch))
def ast(rb, address, count=4, ra=RZ, patch=0): return op(0x322, 0, ra, (32, rb), (40, address), (64, RZ), (74, count - 1), (76, patch))
def ipa(rd, address): return op(0x326, rd, RZ, (64, address >> 2))
def mov(rd, imm): return op(0x802, rd, 0, (32, imm), (72, 0xf))
def out(kind): return op(0x924, RZ, RZ, (78, kind))   # OUT: 1 emit, 2 cut
def s2r(rd, register): return op(0x919, rd, 0, (72, register))
def sts(rb, ra, offset): return op(0x388, 0, ra, (32, rb), (40, offset), (75, 1), (78, 3))   # [ra * 16 + offset], 32 bits
def lds(rd, ra, offset): return op(0x984, rd, ra, (40, offset), (75, 1), (78, 3))
def isberd(rd, ra, offset, mode): return op(0x923, rd, ra, (40, offset), (72, mode))
def isbewr(ra, offset, rb, mode): return op(0x927, 0, ra, (32, rb), (40, offset), (72, mode))


EXIT = struct.pack('<QQ', 0x000000000000794d, 0x000fea0003800000)
SUATOM = struct.pack('<QQ', 0x00000c0c030c7593, 0x002ea200001ee000)   # an append counter in a 1D image (test_dmsh_ampere_mem.py)
POSITION = 0x70


def generic(n): return 0x80 + 16 * n


# ---- Program headers (0x80 bytes, version 4) and control sections ----
def sph(kind, stage, inputs={}, outputs={}, position=0, words={}):
    """kind 1: vertex to geometry, 2: pixel. inputs / outputs: {generic attribute: mask}, or a pixel shader's input map bytes"""
    h = bytearray(0x80)
    struct.pack_into('<I', h, 0, kind | 4 << 5 | stage << 10)
    for n, v in inputs.items():
        if kind == 2: h[0x18 + n] = v
        else: h[0x18 + n // 2] |= v << 4 * (n % 2)
    for n, v in outputs.items(): h[0x36 + n // 2] |= v << 4 * (n % 2)
    if position: h[0x35] = position
    for n, v in words.items(): h[4 * n:4 * n + 4] = struct.pack('<I', v)
    return bytes(h)


def shader(code, stage=0, facts=(), c1=b'', after=b'', size=0xd8):
    """→ (control, code area). after: what follows the instructions inside their length (a mesh shader's second header)"""
    code += after
    area = code + bytes(-len(code) % 0x100)
    c = bytearray(size)
    struct.pack_into('<3I', c, 0, 0x98761234, 0xc9, 0x11)
    struct.pack_into('<I', c, 0x30, size)
    struct.pack_into('<I', c, 0x38, len(code)); struct.pack_into('<2I', c, 0x40, len(area), len(area) + len(c1))
    c[0x56] = stage
    for at, form, *values in facts: struct.pack_into('<' + form, c, at, *values)
    return bytes(c), area + c1


def shaders():
    """{name: (control, code, [names of the pixel shaders it is drawn with])}"""
    s = {}
    s['ps_color'] = *shader(sph(2, 5, {1: 0xaa}, words={18: 0xf}) + b''.join(ipa(i, generic(1) + 4 * i) for i in range(4)) + EXIT), []
    s['ps_wide'] = *shader(sph(2, 5, {1: 0xaa, 3: 0xaa, 5: 0x02}, words={18: 0xf}) + ipa(0, generic(1)) + ipa(1, generic(3) + 4) + ipa(2, generic(5)) + ipa(3, generic(3) + 12) + EXIT), []
    s['ps_early'] = *shader(sph(2, 5, {0: 0xaa}, words={18: 0xf}) + b''.join(ipa(i, generic(0) + 4 * i) for i in range(4)) + EXIT, facts=[(0x5b, 'B', 1)]), []
    vertex = sph(1, 1, {0: 0xf, 1: 0xf}, {1: 0xf}, 0xf0) + ald(0, generic(0)) + ald(4, generic(1)) + ast(0, POSITION) + ast(4, generic(1)) + EXIT
    s['vs_alone'] = *shader(vertex), []
    s['vs_c1'] = *shader(vertex + bytes(16), c1=struct.pack('<64f', *range(64))), []
    s['vs_same'] = *shader(vertex + bytes(32)), ['ps_color']                # nothing to add
    s['vs_pad'] = *shader(vertex + bytes(48)), ['ps_wide']                  # locations 3 and 5
    s['vs_pads'] = *shader(vertex + bytes(64)), ['ps_early', 'ps_wide']     # 0, 3 and 5
    table = struct.pack('<IHBB', 1, 16, 0, 1) + bytes([0x21, 0, 4, 0])      # one buffer: attribute 1 whole, 16 bytes a vertex
    s['vs_feedback'] = *shader(vertex + bytes(80), facts=[(0x54, 'B', 1), (0xc4, '2I', 0xcc, 0xcc + len(table)), (0xcc, f'{len(table)}s', table)]), []
    s['cs_image'] = *shader(SUATOM + EXIT, 5, [(0x58, '4I', 32, 1, 1, 0), (0xb1, '3B', 0, 0, 3), (0xb6, 'B', 3), (0xba, 'H', 0x40)]), []
    s['cs_shared'] = *shader(s2r(9, 0x21) + sts(9, 9, 8) + lds(3, 9, 24) + sts(3, 9, 40) + SUATOM + EXIT, 5,
                             [(0x58, '4I', 8, 8, 1, 500), (0xb1, '3B', 0, 0, 3), (0xb6, 'B', 3), (0xba, 'H', 0x40)]), []
    triangle = b''.join(ald(0, POSITION, vertex=RZ) + ald(4, generic(0), vertex=RZ) + ast(0, POSITION) + ast(4, generic(0)) + out(1) for _ in range(3)) + out(2)
    s['gs_emit'] = *shader(sph(1, 4, {0: 0xf}, {0: 0xf}, 0xf0, {2: 1 << 24, 3: 7 << 24, 4: 3}) + triangle + EXIT), []
    # hull and domain: triangles, fractional odd, counter-clockwise; the hull shader writes its factors from a register
    mode = [(0x58, '8I', 0x4, 0x8e7b, 0, 0x901, 1, 1, 1, 1)]
    hull = sph(1, 2, {0: 0xf}, {0: 0xf}, 0xf0, {1: 128 << 24, 2: 1 << 24}) + mov(7, 0x3f800000) + mov(8, 0x3f800000) + mov(9, 0x3f800000) + mov(10, 0x3f800000)
    s['hs_factors'] = *shader(hull + ald(16, POSITION) + ast(16, POSITION) + ast(7, 0, patch=1) + EXIT, facts=mode), []
    s['ds_position'] = *shader(sph(1, 3, {0: 0xf}, {0: 0xf}, 0xf0) + ald(0, POSITION, vertex=RZ) + ald(4, generic(0), vertex=RZ) + ast(0, POSITION) + ast(4, generic(0)) + EXIT, facts=mode), []
    # a task that hands on 64 bytes, and mesh shaders of 64 vertices and 32 triangles: position and generic 1 (x and y) a vertex, generic 2's x a primitive
    task = bytes(0x80) + isberd(0, RZ, 0, 0x78) + mov(2, 1) + isbewr(RZ, 0, 0, 0xb8) + isbewr(RZ, 4, 2, 0xb8) + EXIT
    s['ts_payload'] = *shader(task, 6, [(0x58, '3H', 32, 64, 0)]), []
    mesh = sph(1, 1, {}, {1: 3}, 0xf0) + isberd(0, RZ, 0, 0x78) + isberd(1, RZ, 0x10, 0x38) + mov(7, 0) + mov(3, 1) + isbewr(7, 0x80, 1, 0xf8) + isbewr(7, 0x200, 0, 0xf8) + isbewr(7, 4, 3, 0x80) \
        + isbewr(RZ, 3, 3, 0x88) + EXIT
    second = sph(1, 1, {}, {2: 1})
    limits = [(0x58, '3H', 32, 64, 0), (0x5e, '2B', 1, 3), (0x60, '2H', 64, 32)]
    s['ms_alone'] = *shader(mesh, 7, limits), []
    s['ms_pad'] = *shader(mesh + bytes(16), 7, limits), ['ps_wide']
    s['ms_primitive'] = *shader(mesh, 7, limits + [(0x64, 'I', len(mesh)), (0x68, 'B', 0x80)], after=second), ['ps_color']
    big = [(0x58, '3H', 32, 64, 0), (0x5e, '2B', 0, 3), (0x60, '2H', 256, 192)]   # its outputs declared whole would pass Metal's 32 KB
    many = sph(1, 1, {}, {n: 1 for n in range(8)}, 0xf0) + mesh[0x80:]
    s['ms_large'] = *shader(many, 7, big), ['ps_color']
    return s


def key_of(control, code): return tools().skey(control, code)


def tools():   # shader_split.py, which wants the profile nxshaders.Shaders has made by then
    import shader_split
    return shader_split


def live(translator, work, table):
    """→ {name: folder of its files}"""
    got = {}
    for name, (control, code, partners) in table.items():
        key = key_of(control, code)
        folder = work / 'request' / key; folder.mkdir(parents=True)
        (folder / 'control').write_bytes(control); (folder / 'code').write_bytes(code)
        if partners: (folder / 'pixels').write_bytes(b''.join(table[p][1][:0x80] for p in partners))
        if nxshaders.request(translator, work / 'cache', folder, key): continue
        answer = json.loads((folder / 'result.json').read_text())
        got[name] = Path(answer['directory']); stage = name[:2]
        assert answer['stage'] == tools().STAGE_NAME[stage], (name, answer)
    return got


def packer(work, table, chain):
    """The same shaders through a build of dmsh_build.py → its library's folder"""
    game, src = work / 'packer' / PROFILE.name, work / 'packer' / 'dm'
    game.mkdir(parents=True); src.mkdir()
    shutil.copyfile(PROFILE / 'game.tsv', game / 'game.tsv')
    rows, facts, files = [], [], {}
    for name, (control, code, _) in table.items():
        key, stage = key_of(control, code), name[:2]
        f = files.setdefault(stage, []); rows.append(f'{stage}_test.bin\t{len(f)}\t{tools().STAGE_NAME[stage]}\t{key}\t/test\n')
        f.append(struct.pack('<8s8s24xII8x', b'BTCDBTCD', bytes.fromhex(key), len(control), len(code)) + code + control)
        if stage == 'cs':
            x, y, z, shared = struct.unpack_from('<4I', control, 0x58)
            facts.append(f'{key}\t{json.dumps(dict(local=[x, y, z], shared=(shared + 15) // 16 * 16))}\n')
    for stage, records in files.items(): (src / f'{stage}_test.bin').write_bytes(b''.join(records))
    (game / 'shader_map.tsv').write_text(''.join(rows)); (game / 'shader_facts.tsv').write_text(''.join(facts))
    (game / 'shader_pairs.tsv').write_text(''.join(f'{key_of(*table[n][:2])}\t{key_of(*table[p][:2])}\n' for n in table for p in table[n][2]))
    env = dict(os.environ, DM_GAME=str(game), DMSH_TARGETS='mac', J='4', DMSH_PROCS='0', DMSH_SOURCE_ONLY='1', DMSH_CAS=str(work / 'packer/cas'))
    start = f"import sys, runpy; sys.path.insert(0, {str(ROOT / 'dm/gfx/tools')!r}); import tool_lock, dmsh_chain; tool_lock.check_tools = lambda *a, **k: []; dmsh_chain.version = lambda: {chain!r}\n" \
            f"sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    r = subprocess.run([sys.executable, '-B', '-c', start, str(ROOT / 'dm/gfx/tools/dmsh_build.py'), str(src), str(work / 'packer/library'), *(key_of(*v[:2]) for v in table.values())],
                       env=env, capture_output=True, text=True)
    sys.path[:0] = [str(ROOT / 'dm/tools')]
    import shader_lib
    folder = work / 'packer/library' / f'b-{chain}'
    if not shader_lib.exists(folder): sys.exit('the packer made nothing:\n' + (r.stdout + r.stderr)[-3000:])
    return shader_lib.view(folder)


WIDER = 'ms_pad', 'ms_primitive'   # a mesh shader's outputs are whole on the device, where the packer knows all its pixel shaders and narrows them (Shaders.mesh_reads)


def content(path):   # a reflection names the package the shader came from
    data = path.read_bytes()
    if not path.name.endswith('.json'): return data
    j = json.loads(data)
    if isinstance(j, dict): j.pop('source', None); j.pop('pc_paired', None)
    return j


def main():
    a = argparse.ArgumentParser(); a.add_argument('libraries'); a.add_argument('--packer', action='store_true'); a.add_argument('--keep'); a = a.parse_args()
    lib = Path(a.libraries).resolve(); suffix = '.dylib' if sys.platform == 'darwin' else '.so'
    chain = re.search(r'"(\w+)"', (ROOT / 'dm/gfx/nvn/dmsh_chain.h').read_text())[1]   # the engine's
    table, bad = shaders(), []
    with tempfile.TemporaryDirectory(prefix='nvn2_') as d:
        work = Path(d)
        translator = nxshaders.Shaders(nxshaders.Programs(lib / f'libdmsh_xlate{suffix}', lib / f'libspirv_cross_nx{suffix}'), PROFILE, work / 'live', chain)
        got = live(translator, work, table)
        for name in table:
            if name not in got: bad.append(f'{name}: not translated')
        text = {n: '\n'.join(p.read_text() for p in sorted(f.glob('*.runtime.metal'))) for n, f in got.items()}

        def expect(name, *parts, without=()):
            for part in parts:
                if part not in text.get(name, ''): bad.append(f'{name}: no {part!r}')
            for part in without:
                if part in text.get(name, ''): bad.append(f'{name}: has {part!r}')
        expect('vs_alone', without=['dm_pad'])
        expect('vs_same', without=['dm_pad'])
        expect('vs_pad', 'dm_pad3 [[user(locn3)]]', 'dm_pad5 [[user(locn5)]]', 'out.dm_pad3 = float4(0.0, 0.0, 0.0, 1.0);', without=['dm_pad0', 'dm_pad1 '])
        expect('vs_pads', 'dm_pad0 [[user(locn0)]]', 'dm_pad3 [[user(locn3)]]', 'dm_pad5 [[user(locn5)]]')
        expect('vs_feedback', 'main0_tf')
        expect('ps_early', 'early_fragment_tests')
        expect('ts_payload', '[[object]]')
        for n in ('ms_alone', 'ms_pad', 'ms_primitive', 'ms_large'): expect(n, '[[mesh]]')
        expect('ms_pad', '[[user(locn3)]]', '[[user(locn5)]]')
        expect('ms_alone', 'float4 a1 [[user(locn1)]]', without=['[[user(locn3)]]'])
        expect('ms_large', without=['float4 a7 '])

        # What is refused: a ray tracing module, and bytes that are not their key's; the answer is an exit code, not an exception
        control, code = shader(bytes(0x100), 8)
        for name, key in (('rt', key_of(control, code)), ('key', '0' * 16)):
            folder = work / 'request' / name; folder.mkdir()
            if name == 'key': control, code = table['vs_alone'][:2]
            (folder / 'control').write_bytes(control); (folder / 'code').write_bytes(code)
            if nxshaders.request(translator, work / 'cache', folder, key) != 1: bad.append(f'{name}: was not refused')

        same = 0
        if a.packer:
            library = packer(work, table, translator.chain)
            for name, folder in got.items():
                key = key_of(*table[name][:2])
                mine = {p.name: content(p) for p in folder.iterdir() if p.name != 'stage'}
                theirs = {p.name: content(p) for p in library.glob(key + '_*') if p.name.endswith(('.json', '.runtime.metal'))}
                if name in WIDER:
                    if mine.keys() != theirs.keys(): bad.append(f'{name}: other files than the packer\'s')
                elif mine == theirs: same += 1
                else: bad.append(f'{name}: differs from the packer\'s in ' + ', '.join(sorted(n for n in mine.keys() | theirs.keys() if mine.get(n) != theirs.get(n))))
        if a.keep:
            for name, folder in got.items():
                for p in folder.glob('*'):
                    if p.name != 'stage': (Path(a.keep) / name).mkdir(parents=True, exist_ok=True); shutil.copyfile(p, Path(a.keep) / name / p.name)
            if a.packer:
                for name in table:
                    for p in library.glob(key_of(*table[name][:2]) + '_*'):
                        (Path(a.keep) / 'packer' / name).mkdir(parents=True, exist_ok=True); (Path(a.keep) / 'packer' / name / p.name).write_bytes(p.read_bytes())
    print(f'{len(got)} of {len(table)} shaders translated' + (f', {same} of the {len(table) - len(WIDER)} compared are the packer\'s' if a.packer else ''))
    for b in bad: print('BAD', b)
    return bool(bad)


if __name__ == '__main__': sys.exit(main())
