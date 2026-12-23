#!/usr/bin/env python3
"""Checks nxnup.py (a .nup file unpacked on the device) with made-up games: the files are written here (SPEC v1, https://github.com/a55uka/nup, and its LZ4B codec), no real game's file is
involved. What it makes is compared with what scripts/pack_nup.py makes of the same file.
Usage: test_nup.py     (needs Python 3.14 for zstd, and the module lz4)"""
import ctypes, hashlib, os, random, shutil, struct, subprocess, sys, tempfile, threading
from compression import zstd
from pathlib import Path
import lz4.block

HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE)); sys.dont_write_bytecode = True
import nxmain, nxnup, nxpack   # noqa: E402
import romfs_image   # noqa: E402  found through nxnup

ROOT = HERE.parents[1]
RND = random.Random(7)
GAME = 0x040074A01BF12000                                # games with a profile in dm/games
S1, S2 = 0x010015100B514000, 0x040015100B514001          # an application of two programs: a Switch 2 Edition
Z1, Z2 = 0x01007EF00011E000, 0x04007EF00011E001
COLLECTION = 0x0100965017338000                          # its profile names programs that start one another
UNKNOWN = 0x0400FFFFFFFF0000
PLENTY = 1 << 40
checks = 0


def ok(what, right, got=None):
    global checks; checks += 1
    if not right: raise SystemExit(f'[RED] {what}' + (f': {got!r}' if got is not None else ''))


# ---- a .nup file ----
def npdm(tid, bits64=1):
    d = bytearray(0x100); d[:4] = b'META'; d[0xC] = bits64
    struct.pack_into('<II', d, 0x70, 0x80, 0x20); d[0x80:0x84] = b'ACI0'; struct.pack_into('<Q', d, 0x90, tid)
    return bytes(d)


def nacp(name, display, owner):
    b = bytearray(0x4000); b[:len(name.encode())] = name.encode(); b[0x3060:0x3060 + len(display)] = display.encode()
    struct.pack_into('<QQ', b, 0x3070, owner + 0x1000, owner)
    return struct.pack('<HHI', 2, 0, len(b)) + bytes(b)


def lz4b(data, shift=16):
    size = 1 << shift; blocks = []
    for i in range(0, len(data), size):
        raw = data[i:i + size]; c = lz4.block.compress(raw, store_size=False); blocks.append(c if len(c) < len(raw) else raw)
    at = 16 + 8 * (len(blocks) + 1); table = [at]
    for b in blocks: at += len(b); table.append(at)
    return struct.pack('<4sIII', b'LZ4B', shift, len(blocks), 0) + struct.pack(f'<{len(table)}Q', *table) + b''.join(blocks)


def write_nup(path, packages, last=False):
    """packages: (kind 0 base, 1 update, 2 add-on; title ID; version; exefs {name: bytes}; romfs {path: bytes}; meta). Files are stored raw, as zstd and as LZ4B in turn. last: the TOC at the end"""
    dirs, files, slots, pool, recs, stored = [], [], [], bytearray(), [], {}
    def walk(name, tree):
        d = len(dirs); dirs.append([name, len(slots), len(tree)]); kids = sorted(tree.items(), key=lambda kv: kv[0].encode()); first = len(slots); slots.extend([0] * len(kids))
        for j, (n, v) in enumerate(kids):
            if isinstance(v, dict): slots[first + j] = (0, walk(n, v))
            else: slots[first + j] = (1, len(files)); files.append((n, v))
        return d
    for kind, tid, ver, exefs, rom, meta in packages:
        tree = {}
        for p, v in rom.items():
            *ds, f = p.split('/'); c = tree
            for x in ds: c = c.setdefault(x, {})
            c[f] = v
        top = {k: v for k, v in (('exefs', exefs), ('romfs', tree)) if v}; root = walk('', top); at = {n: slots[dirs[root][1] + j][1] for j, n in enumerate(sorted(top))}
        recs.append((tid, root, at.get('exefs', 0xFFFFFFFF), at.get('romfs', 0xFFFFFFFF), ver, kind, meta))
    def name(s): b = s.encode(); pool.extend(b); return len(pool) - len(b), len(b)
    dn, fn = [name(d[0]) for d in dirs], [name(f[0]) for f in files]
    pool_at = 0x30 + len(recs) * 0x40 + len(dirs) * 0x18 + len(files) * 0x50 + len(slots) * 4; toc_size = (pool_at + len(pool) + 15) // 16 * 16
    first = pos = 0x80 if last else 0x80 + toc_size; body, metas, ext = bytearray(), [], []
    def put(b):
        nonlocal pos
        at = pos; body.extend(b); body.extend(bytes(-len(body) % 16)); pos = first + len(body); return at
    for r in recs: metas.append(put(r[6]) if r[6] else 0)
    data_at = pos
    for i, (n, v) in enumerate(files):
        codec = i % 3 if v else 0; s = (bytes, zstd.compress, lz4b)[codec](v); stored[n] = at = put(s) if v else 0; ext.append((at, len(s), codec))
    toc = bytearray(struct.pack('<4sIQQQQQ', b'TOC\x01', len(recs), len(dirs), len(files), pool_at, len(pool), 0))
    for r, m in zip(recs, metas): toc += struct.pack('<QIIIIBBHIQI20x', *r[:6], 0, 0, 0, m, len(r[6]))
    for (o, k), d in zip(dn, dirs): toc += struct.pack('<IIIIQ', o, k, d[1], d[2], 0)
    for (o, k), (_, v), (at, n, c) in zip(fn, files, ext): toc += struct.pack('<IIQQQ32sBBH12x', o, k, len(v), at, n, hashlib.sha256(v).digest(), c, 0, 0)
    for f, i in slots: toc += struct.pack('<I', i + f * len(dirs))
    toc += pool; toc += bytes(toc_size - len(toc)); end = first + len(body)
    head = struct.pack('<4sHHQQ32sQQII16s32s', b'NUP\x01', 0x80, 1, end if last else 0x80, toc_size, hashlib.sha256(toc).digest(), data_at, end, len(recs), 0, bytes(16), bytes(32))
    Path(path).write_bytes(head + (bytes(body) + bytes(toc) if last else bytes(toc) + bytes(body)))
    return stored   # {file name: where its bytes lie}


def text(n): return b''.join(b'%d line of text\n' % RND.randrange(1000) for _ in range(n // 16))[:n]
def program(tid, main, bits64=1): return {'main': main + RND.randbytes(5000), 'main.npdm': npdm(tid, bits64), 'rtld': b'r' * 400, 'sdk': text(3000)}


BIG = RND.randbytes(3 << 20) + text(6 << 20)             # longer than a read, and than what goes to the hashing thread
def data(mark): return {'big/a.bin': BIG, 'big/b.bin': BIG[5:], 'big/c.bin': BIG[9:], f'data/{mark}': text(70000), 'data/block': bytes(1 << 16), 'data/empty': b'', 'z.txt': b'z', 'pack.zs': zstd.compress(b'x' * 999)}


# ---- nxnup as the window calls it ----
def call(name, *lines, cancel=0):
    p = nxmain.Progress(); p.cancel = cancel; out = []
    t = threading.Thread(target=lambda: out.append(getattr(nxmain, name)('\n'.join(map(str, lines)), ctypes.addressof(p)))); t.start(); t.join()
    return *out[0], p


def tree(folder):   # {path: SHA-256} without what is each unpacker's own
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob('*')) if p.is_file() and p.name != nxpack.MARKER and not p.name.endswith('.inputs.json')}


def main():
    t = Path(tempfile.mkdtemp(prefix='nup')).resolve(); log = t / 'unpack-log.txt'
    def theirs(nup, *more):   # the same file through scripts/pack_nup.py
        out = t / 'theirs'; shutil.rmtree(out, ignore_errors=True)
        r = subprocess.run([sys.executable, '-B', ROOT / 'scripts/pack_nup.py', nup, '--work-dir', out, *more], capture_output=True, text=True, encoding='utf-8'); ok('pack_nup.py', r.returncode == 0, r.stderr)
        return tree(out)
    def rows(*nups):
        rc, s, _ = call('nup_scan', log, *nups); ok('scan', rc == 0, (rc, s)); return [ln.split('\t') for ln in s.splitlines()]
    def unpack(nup, tid, games, free=PLENTY, **k): return call('nup_unpack', log, nup, f'{tid:016X}', games, free, **k)
    def build(games, tid): return games / f'{tid:016X}_build'
    def clean(what, b):
        ok(f'{what}: no temporary files', not [p for p in b.rglob('*') if p.name.endswith(('.part', '.partial', '.inputs.json', '.nacp.part')) or p.name.startswith('stub')], list(b.rglob('*')))
    try:
        # One program: a base game, its update, an add-on
        game = [(0, GAME, 0, program(GAME, b'old'), data('old'), nacp('Проба Base', '1.0.0', GAME)),
                (1, GAME, 458752, program(GAME, b'new'), data('new'), nacp('Проба Test', '2.0.0', GAME)),
                (2, GAME + 0x1002, 0, {}, {'dlc/file': text(90000)}, b'')]
        one, late, g = t / 'one.nup', t / 'late.nup', t / 'g'; g.mkdir()
        at = write_nup(one, game); write_nup(late, game, last=True); want = theirs(one)
        ok('the made-up file is whole', {'extract/v458752/RomFS.img', 'extract/v458752/ExeFS/main', 'extract/v458752/control.nacp', 'aoc/2.img'} <= set(want), want)
        r = rows(one, late)
        for i, x in enumerate(r): ok('its line', x[:6] == ['game', f'{GAME:016X}', 'Проба Test', '2.0.0', '458752', '1'] and int(x[6]) > 2 * len(BIG) and x[7:] == ['', str(i), '0', '2'], x)
        ok('two lines', len(r) == 2, r)
        for nup in (one, late):
            rc, s, p = unpack(nup, GAME, g); b = build(g, GAME)
            ok(f'{nup.name}: unpacked', rc == 0 and Path(s) == b, (rc, s)); ok(f'{nup.name}: as pack_nup.py has it', tree(b) == want, (sorted(tree(b)), sorted(want))); clean(nup.name, b)
            ok('progress', p.stage == 5 and p.done == p.total > 3 * len(BIG) - 100, (p.stage, p.done, p.total))
        m = nxpack.read_marker(b); ok('the marker', (m['title'], m['name'], m['display'], m['version'], m['dlc'], m['state'], m['odd']) == (f'{GAME:016X}', 'Проба Test', '2.0.0', '458752', '1', 'unpacked', '0'), m)

        # Refused or stopped before it writes: the finished game stays; stopped, damaged or out of space later: nothing half made stays
        total = p.total
        for free, cancel, code in ((-total, 0, 6), (PLENTY, 1, 7)):
            rc, s, _ = unpack(one, GAME, g, free, cancel=cancel); ok('refused at once', rc == code, (rc, s)); ok('the finished game is left', tree(b) == want and nxpack.read_marker(b) == m)
        rc, s, _ = unpack(one, GAME, g, 0); there = sum(p.stat().st_size for p in b.rglob('*') if p.is_file() and p.name != nxpack.MARKER)
        ok('the finished one\'s space counts, and the text is what is missing', rc == 6 and int(s) == total + total // 100 + (32 << 20) - there, (rc, s, total, there))
        def ends(what, nup, code, tell=None, stage=0):
            h = t / 'h'; shutil.rmtree(h, ignore_errors=True); h.mkdir()
            if tell is None: rc, s, _ = unpack(nup, GAME, h)
            else:
                try: nxnup.unpack(nup, GAME, h, PLENTY, lambda s: None, tell); rc = s = 0
                except nxmain.Stopped: rc, s = 7, ''
                except nxnup.Fail as e: rc, s = e.code, e.text
            ok(what, rc == code, (rc, s)); ok(f'{what}: nothing is left', not list(h.iterdir()), list(h.rglob('*'))); return s
        def at_byte(limit, error):
            def tell(stage, detail, done, total):
                if done >= limit: raise error
            return tell
        for limit in (1, 5 << 20, 12 << 20, total - 1000): ends('stopped', one, 7, at_byte(limit, nxmain.Stopped()))
        ends('the storage is full', one, 6, at_byte(8 << 20, OSError(28, 'No space left on device')))
        raw = one.read_bytes()
        for name in ('a.bin', 'b.bin', 'c.bin', 'sdk', 'file'):   # each codec, the code and the add-on
            bad = bytearray(raw); bad[at[name] + 1000] ^= 1; (t / 'bad.nup').write_bytes(bad); s = ends(f'{name} damaged', t / 'bad.nup', 9)
            ok('it is named, without the path', name in s and str(t) not in s, s)
        ok('damage inside is not seen by the scan', rows(t / 'bad.nup')[0][0] == 'game')
        (t / 'cut.nup').write_bytes(raw[:-5000]); (t / 'late_cut.nup').write_bytes(late.read_bytes()[:-5000]); (t / 'none.nup').write_bytes(b''); (t / 'other.nup').write_bytes(b'x' * 5000)
        toc = bytearray(raw); toc[0x200] ^= 1; (t / 'toc.nup').write_bytes(toc)
        r = rows(t / 'cut.nup', t / 'late_cut.nup', t / 'none.nup', t / 'other.nup', t / 'toc.nup', t / 'gone.nup', one)
        ok('files cut short', [x[:3] for x in r[:3]] == [['bad', f, 'cut'] for f in ('cut.nup', 'late_cut.nup', 'none.nup')], r)
        ok('other files', [x[0] for x in r[3:]] == ['bad'] * 3 + ['game'] and 'not a NUP' in r[3][2] and 'SHA-256' in r[4][2] and r[6][8] == '6' and all(str(t) not in x[2] for x in r[:6]), r)
        ends('cut short', t / 'cut.nup', 9)
        (build(t / 'mine', GAME)).mkdir(parents=True); (build(t / 'mine', GAME) / 'x').write_text('x')
        rc, s, _ = unpack(one, GAME, t / 'mine'); ok("another's folder is left alone", rc == 8 and [p.name for p in build(t / 'mine', GAME).iterdir()] == ['x'], (rc, s))

        # Ended by the system in the middle: the next run keeps the image that was finished and makes the rest
        for limit, kept in ((12 << 20, False), (total - 1000, True)):
            k = t / f'killed{limit}'; k.mkdir()
            code = f'import sys, os; sys.path.insert(0, {str(HERE)!r}); import nxnup\ndef tell(s, d, done, total):\n    if done >= {limit}: os._exit(9)\nnxnup.unpack({str(one)!r}, {GAME}, {str(k)!r}, {PLENTY}, print, tell)'
            ok('killed', subprocess.run([sys.executable, '-B', '-c', code], capture_output=True).returncode == 9); b = build(k, GAME)
            ok('its marker says so', nxpack.read_marker(b)['state'] == 'unpacking'); img = b / 'extract/v458752/RomFS.img'; ok('how far it came', img.is_file() == kept); was = kept and img.stat().st_mtime_ns
            rc, s, _ = unpack(one, GAME, k); ok('and again', rc == 0 and tree(b) == want, (rc, s)); clean('and again', b)
            if kept: ok('the image was kept', img.stat().st_mtime_ns == was)

        # A Switch 2 Edition: the Switch 2 program with the Switch 1 program's files beside its own; or the Switch 1 program alone
        two = t / 'two.nup'; own = {'System/RegionLangMask.txt': b'own'}
        write_nup(two, [(0, S1, 0, program(S1, b's1'), data('s1'), nacp('Two', '1.0.0', S1)), (1, S1 + 0x800, 65536, program(S1, b's1 new'), data('s1 new'), nacp('Two', '1.0.1', S1)),
                        (0, S2, 0, program(S2, b's2'), own, nacp('Two S2', '1.2.1', S1)), (1, S2 + 0x800, 65536, program(S2, b's2 new'), own, nacp('Two S2', '1.3.0', S1)),
                        (2, S1 + 0x1001, 0, {}, {'data/upgrade': b'u' * 500}, b'')])
        r = rows(two); ok('both programs, the Switch 2 one first', [(x[1], x[2], x[3], x[7], x[9], x[10]) for x in r] == [(f'{S2:016X}', 'Two S2', '1.3.0', '', '1', '2'), (f'{S1:016X}', 'Two', '1.0.1', '', '0', '1')], r)
        rc, s, _ = unpack(two, S2, g); b = build(g, S2); ok('the edition', rc == 0 and tree(b) == theirs(two), (rc, s)); clean('the edition', b)
        ok('the other program\'s files', {'data/s1 new', 'big/a.bin'} <= set(romfs_image.read_index(b / 'extract/v65536/romfs_programs/0.img')))
        rc, s, _ = unpack(two, S1, g); b1 = build(g, S1); ok('its Switch 1 program', rc == 0 and tree(b1) == {k: v for k, v in theirs(two, '--program', '0').items() if 'romfs_programs' not in k}, (rc, s)); ok('without the other\'s files', not list(b1.rglob('romfs_programs')))

        # The app of it (nxpack.py): the files are moved, every image keeps its place in a pack that was cut off and in one made again
        launcher = t / 'launcher'; launcher.write_bytes(b'x'); hashes = {k: v for k, v in tree(b).items() if k.endswith('.img')}
        def pack():
            code = b / 'translate/code'; code.mkdir(parents=True, exist_ok=True); (code / 'main').write_bytes(b'code'); i = nxpack.read_marker(b)
            return nxpack.pack(b, i, code, ['main'], ROOT / 'dm/games' / f'{S2:016X}', launcher, 'en-US')
        real = nxpack.os.replace
        def cut(a, c):
            real(a, c)
            if str(c).endswith('romfs_programs'): raise KeyboardInterrupt
        for again in range(3):
            nxpack.os.replace = cut if again == 1 else real
            try: app = pack(); done = True
            except KeyboardInterrupt: done = False
            finally: nxpack.os.replace = real
            ok('packed', done == (again != 1)); res = app / 'Contents/PlugIns/GameData.bundle/Contents/Resources'
            if done: ok('the images are in the app', [hashlib.sha256((app / 'Contents/PlugIns' / p).read_bytes()).hexdigest() for p in ('GameData.bundle/Contents/Resources/romfs.img', 'GameData.bundle/Contents/Resources/romfs_programs/0.img', 'AddOnContent.bundle/Contents/Resources/aoc/1.img')]
                        == [hashes[p] for p in ('extract/v65536/RomFS.img', 'extract/v65536/romfs_programs/0.img', 'aoc/1.img')])
        rc, s, _ = unpack(two, S2, g); ok('unpacked over a packed one', rc == 0 and tree(b) == theirs(two), (rc, s))

        # An edition whose packer laid the Switch 1 files into the Switch 2 program's: taken apart again
        for title, s1, rom, extra, keeps in ((Z2, Z1, {'System/Version.txt': b'1', '.nrr/a.nrr': b'nrr' * 50, **data('z')}, {'System/AoCUpgradeVersion.txt': b'1'}, {'.nrr/a.nrr'}),
                                             (S2, S1, {'System/RegionLangMask.txt': b'm', 'System/AddressTable/v1': b'1', **data('w')}, {'System/AocUpgradeVersion.txt': b'1', 'System/AddressTable/v2': b'2'}, {'System/RegionLangMask.txt'})):
            for with_upgrade in (True, False):
                f = t / 'flat.nup'; write_nup(f, [(0, title, 0, program(title, b'flat'), rom, nacp('Flat', '1.0', s1)), (2, s1 + 0x1001, 0, {}, extra if with_upgrade else {'x': b'x'}, b'')])
                rc, s, _ = unpack(f, title, g); b = build(g, title); ok('flattened', rc == 0, (rc, s)); clean('flattened', b); v = b / 'extract/v0'; whole = theirs(f)['extract/v0/RomFS.img']
                files = {n for n, x in romfs_image.read_index(v / 'RomFS.img').items() if not x[0]}
                if with_upgrade: ok('taken apart', files == keeps and hashlib.sha256((v / 'romfs_programs/0.img').read_bytes()).hexdigest() == whole, files)
                else: ok('left as it is', hashlib.sha256((v / 'RomFS.img').read_bytes()).hexdigest() == whole and not (v / 'romfs_programs').exists())

        # What cannot run is said by the scan, and nothing is written for it
        for title, exefs, reason in ((UNKNOWN, program(UNKNOWN, b'x'), 'profile'), (COLLECTION, program(COLLECTION, b'x'), 'programs'), (GAME, program(GAME, b'x', 0), '32bit')):
            f = t / 'no.nup'; write_nup(f, [(0, title, 0, exefs, {'a': b'a'}, nacp('No', '1.0', title))]); r = rows(f); ok(f'{reason}: the scan', len(r) == 1 and r[0][7] == reason, r)
            h = t / f'no_{reason}'; h.mkdir(); rc, s, _ = unpack(f, title, h); ok(f'{reason}: refused', (rc, s) == (1, reason) and not list(h.iterdir()), (rc, s))
        f = t / 'upd.nup'; write_nup(f, [(1, GAME, 1, program(GAME, b'x'), {'a': b'a'}, b'')]); r = rows(f); ok('an update alone', r[0][0] == 'bad' and 'no base game' in r[0][2], r)

        # A file that was damaged before the .nup was made: its hash is right, its first bytes are not
        f = t / 'odd.nup'; write_nup(f, [(0, GAME, 0, program(GAME, b'x'), {'a.zs': bytes(500), 'b.zs': zstd.compress(b'b'), 'c.zs': b''}, nacp('Odd', '1.0', GAME))])
        rc, s, _ = unpack(f, GAME, t / 'odd'); ok('damaged before: counted', rc == 0 and nxpack.read_marker(build(t / 'odd', GAME))['odd'] == '1' and 'a.zs' in log.read_text(encoding='utf-8'), (rc, s))
        ok('called without files', call('nup_scan', log)[0] == 2 and call('nup_unpack', log, one)[0] == 2)
        print(f'nxnup: {checks} checks passed')
    finally: shutil.rmtree(t, ignore_errors=True)


main()
