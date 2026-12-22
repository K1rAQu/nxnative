#!/usr/bin/env python3
"""Checks libnxunpack with a made-up game: its packages (NSP, NSZ with blocks and solid, XCI) and keys are made here, no real game's file or key is involved.
Usage: test_unpack.py <libnxunpack.dylib or .so>     (needs Python 3.14 for zstd, and the module cryptography)
Not covered: an update whose files are a patch over the base game's (BKTR). nx_extract's own code reads that one."""
import ctypes, hashlib, os, random, shutil, struct, sys, tempfile
from compression import zstd
from pathlib import Path
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'dm/tools'))
import romfs   # noqa: E402  the reader the packing script uses for RomFS.img

RND = random.Random(5)
rnd = RND.randbytes
sha = lambda b: hashlib.sha256(b).digest()
pad = lambda b, n: b + bytes(-len(b) % n)
KEYS = {'header_key': rnd(32), 'key_area_key_application_00': rnd(16), 'titlekek_00': rnd(16)}
APP = 0x0100ABCDEF120000


def ecb(key, data):
    e = Cipher(algorithms.AES(key), modes.ECB()).encryptor(); return e.update(data) + e.finalize()

def ctr(key, upper, offset, data):   # an NCA section's AES-CTR: 8 bytes of its own, then the NCA offset / 16
    assert offset % 16 == 0
    e = Cipher(algorithms.AES(key), modes.CTR(upper + struct.pack('>Q', offset >> 4))).encryptor(); return e.update(data) + e.finalize()

def xts(key, data):   # Nintendo's sector numbers are big-endian
    out = b''
    for i in range(0, len(data), 0x200):
        e = Cipher(algorithms.AES(key), modes.XTS((i // 0x200).to_bytes(16, 'big'))).encryptor(); out += e.update(data[i:i + 0x200]) + e.finalize()
    return out

def table(files, magic=b'PFS0'):   # PFS0, or HFS0
    names, ents, off = b'', b'', 0
    for n, d in files:
        ents += struct.pack('<QQI', off, len(d), len(names)) + (bytes(4) if magic == b'PFS0' else struct.pack('<I', 0x200) + bytes(8) + sha(d[:0x200]))
        names += n.encode() + b'\0'; off += len(d)
    names = pad(names, 0x20)
    return magic + struct.pack('<III', len(files), len(names), 0) + ents + names + b''.join(d for _, d in files)

def make_romfs(files):   # {'/a/b': bytes}
    dirs = {''}
    for p in files:
        while p: p = p.rpartition('/')[0]; dirs.add(p)
    dirs = sorted(dirs); none = 0xffffffff
    rec = lambda n, head: head + -(-len(n.encode()) // 4) * 4
    doff, o = {}, 0
    for d in dirs: doff[d] = o; o += rec(d.rpartition('/')[2], 0x18)
    dsize = o; foff, o = {}, 0
    for f in sorted(files): foff[f] = o; o += rec(f.rpartition('/')[2], 0x20)
    fsize = o
    def bucket(parent, name, n):
        h = parent ^ 123456789
        for c in name.encode(): h = (h >> 5 | h << 27) & 0xffffffff ^ c
        return h % n
    def after(items, me): same = [x for x in items if x and x.rpartition('/')[0] == me.rpartition('/')[0]]; i = same.index(me); return same[i + 1] if i + 1 < len(same) else None
    nb = 7; dh, fh = [none] * nb, [none] * nb; dt, ft, data = b'', b'', b''
    for d in dirs:
        parent, _, name = d.rpartition('/')
        b = bucket(doff[parent], name, nb); chain, dh[b] = dh[b], doff[d]
        kids = [x for x in dirs if x and x.rpartition('/')[0] == d]; kf = [f for f in sorted(files) if f.rpartition('/')[0] == d]
        sib = after(dirs, d) if d else None
        dt += struct.pack('<6I', doff[parent], doff[sib] if sib else none, doff[kids[0]] if kids else none, foff[kf[0]] if kf else none, chain, len(name.encode())) + pad(name.encode(), 4)
    for f in sorted(files):
        parent, _, name = f.rpartition('/'); data = pad(data, 16)
        b = bucket(doff[parent], name, nb); chain, fh[b] = fh[b], foff[f]; sib = after(sorted(files), f)
        ft += struct.pack('<IIQQII', doff[parent], foff[sib] if sib else none, len(data), len(files[f]), chain, len(name.encode())) + pad(name.encode(), 4); data += files[f]
    assert len(dt) == dsize and len(ft) == fsize
    start = 0x200; at = start + len(data); at += -at % 16; body = [struct.pack(f'<{nb}I', *dh), dt, struct.pack(f'<{nb}I', *fh), ft]; pos = []
    for x in body: pos += [at, len(x)]; at += len(x)
    return pad(pad(struct.pack('<10Q', 0x50, *pos, start), start) + data, 16) + b''.join(body)

def section_code(files):   # a PFS0 under a hash table: (section bytes, FS header)
    d = table(files); bs = 0x1000; hashes = b''.join(sha(d[i:i + bs]) for i in range(0, len(d), bs)); at = -(-len(hashes) // 0x200) * 0x200
    sb = sha(hashes) + struct.pack('<IIQQQQ', bs, 2, 0, len(hashes), at, len(d))
    return pad(pad(hashes, 0x200) + d, 0x200), struct.pack('<HBBB3x', 2, 1, 2, 3) + sb.ljust(0xf8, b'\0')

def section_files(files):   # a RomFS under five levels of hashes
    bs = 0x4000; levels = [make_romfs(files)]
    for _ in range(5): levels.insert(0, b''.join(sha(pad(levels[0][i:i + bs], bs)) for i in range(0, len(levels[0]), bs)))
    master = sha(pad(levels[0], bs)); out, info = b'', b''
    for lv in levels: out = pad(out, bs); info += struct.pack('<QQII', len(out), len(lv), 14, 0); out += lv
    sb = b'IVFC' + struct.pack('<III', 0x20000, 0x20, 7) + info + bytes(0x20) + master
    return pad(out, 0x200), struct.pack('<HBBB3x', 2, 0, 3, 3) + sb.ljust(0xf8, b'\0')

class Nca:
    def __init__(self, kind, tid, sections, rights=None):
        self.key, self.secs = rnd(16), []
        pos, entries, heads, body = 0x4000, b'', b'', b''
        for i, (data, fsh) in enumerate(sections):
            upper = struct.pack('>II', 0, i + 1); entries += struct.pack('<IIII', pos // 0x200, (pos + len(data)) // 0x200, 1, 0)
            heads += (fsh.ljust(0x140, b'\0') + struct.pack('<II', i + 1, 0)).ljust(0x200, b'\0')
            self.secs.append((pos, len(data), upper)); body += ctr(self.key, upper, pos, data); pos += len(data)
        heads = heads.ljust(0x800, b'\0'); hashes = b''.join(sha(heads[i * 0x200:(i + 1) * 0x200]) for i in range(len(sections))).ljust(0x80, b'\0')
        area = bytes(0x40) if rights else ecb(KEYS['key_area_key_application_00'], bytes(32) + self.key + bytes(16))
        h = bytes(0x200) + b'NCA3' + struct.pack('<BBBBQQIIBB14x', 0, kind, 0, 0, pos, tid, 0, 0x000c1100, 0, 0) + (rights or bytes(16)) + entries.ljust(0x40, b'\0') + hashes + area
        self.head = xts(KEYS['header_key'], h.ljust(0x400, b'\0') + heads).ljust(0x4000, b'\0')
        self.data = self.head + body; self.id = sha(self.data)[:16].hex()
        if rights: self.ticket = (bytes(0x180) + ecb(KEYS['titlekek_00'], self.key)).ljust(0x2a0, b'\0') + rights + bytes(0x10)

    def ncz(self, block):
        plain = bytearray(self.data[0x4000:])
        for off, n, up in self.secs: plain[off - 0x4000:off - 0x4000 + n] = ctr(self.key, up, off, bytes(plain[off - 0x4000:off - 0x4000 + n]))
        out = self.head + b'NCZSECTN' + struct.pack('<Q', len(self.secs)) + b''.join(struct.pack('<QQQQ', off, n, 3, 0) + self.key + up + bytes(8) for off, n, up in self.secs)
        if not block: return out + zstd.compress(bytes(plain))
        bs = 1 << 16; parts = []
        for i in range(0, len(plain), bs): p = bytes(plain[i:i + bs]); c = zstd.compress(p); parts.append(c if len(c) < len(p) else p)
        return out + b'NCZBLOCK' + struct.pack('<BBBBIQ', 2, 1, 0, 16, len(parts), len(plain)) + b''.join(struct.pack('<I', len(p)) for p in parts) + b''.join(parts)

def package(kind, tid, version, ncas, how='nsp', ext=bytes(16)):   # ncas: [(content type, NCA)]
    cn = struct.pack('<QIBBHHHBBHIII', tid, version, kind, 0, len(ext), len(ncas), 0, 0, 0, 0, 0, 0, 0)[:0x20].ljust(0x20, b'\0') + ext
    for t, n in ncas: cn += sha(n.data) + bytes.fromhex(n.id) + len(n.data).to_bytes(6, 'little') + bytes([t, 0])
    meta = Nca(1, tid, [section_code([(f'Application_{tid:016x}.cnmt', cn + bytes(32))])])
    files = [(f'{meta.id}.cnmt.nca', meta.data)]
    for _, n in ncas:
        files.append((f'{n.id}.ncz', n.ncz(how == 'nsz')) if how in ('nsz', 'solid') else (f'{n.id}.nca', n.data))
        if hasattr(n, 'ticket'): files.append(('00.tik', n.ticket))
    if how != 'xci': return table(files)
    return (bytes(0x100) + b'HEAD' + bytes(0x2c) + struct.pack('<Q', 0x200)).ljust(0x200, b'\0') + table([('update', table([], b'HFS0')), ('secure', table(files, b'HFS0'))], b'HFS0')

def nacp(name, version): return name.encode().ljust(0x3060, b'\0') + version.encode().ljust(0x10, b'\0') + bytes(0x4000 - 0x3070)


class Progress(ctypes.Structure): _fields_ = [('stage', ctypes.c_int32), ('cancel', ctypes.c_int32), ('done', ctypes.c_int64), ('total', ctypes.c_int64), ('detail', ctypes.c_char * 256)]
LIB = ctypes.CDLL(os.path.abspath(sys.argv[1]))
def call(name, *lines, cancel=0):
    out, p = ctypes.create_string_buffer(1 << 16), Progress(cancel=cancel)
    rc = getattr(LIB, name)('\n'.join(map(str, lines)).encode(), out, len(out), ctypes.byref(p))
    return rc, out.value.decode(), p


def main():
    t = Path(tempfile.mkdtemp()); log = t / 'log.txt'; keys = t / 'prod.keys'
    try:
        keys.write_text(''.join(f'{k} = {v.hex()}\n' for k, v in KEYS.items()))
        exefs = {v: [('main', b'NSO0' + rnd(70000)), ('main.npdm', b'META' + rnd(500)), ('sdk', b'NSO0' + rnd(300))] for v in (0, 65536)}
        files = {v: {'/a.bin': rnd(5), '/empty': b'', '/data/big.bin': rnd(1 << 20) * 9 + rnd(77), '/data/deep/er/текст.txt': b'text' * 9000 + bytes([v >> 16]), '/z/last': rnd(0x4000)} for v in (0, 65536)}
        icon = rnd(4000); dlc_files = {'/dlc/file': rnd(50000)}
        prog = lambda v, r=None: Nca(0, APP, [section_code(exefs[v]), section_files(files[v])], r)
        ctrl = lambda v, n: Nca(2, APP, [section_files({'/control.nacp': nacp(n, f'1.{v >> 16}'), '/icon_AmericanEnglish.dat': icon, '/icon_Japanese.dat': b'no'})])
        base = [(1, prog(0, rnd(16))), (3, ctrl(0, 'Проба Test'))]; upd = [(1, prog(65536)), (3, ctrl(65536, 'Проба Test 2'))]
        dlc = [(2, Nca(5, APP + 0x1003, [section_files(dlc_files)]))]
        made = {}
        for how in ('nsp', 'nsz', 'solid', 'xci'):
            d = t / how; d.mkdir(); ext = {'nsp': 'nsp', 'xci': 'xci'}.get(how, 'nsz')
            for n, args in (('base', (0x80, APP, 0, base, how)), ('update', (0x81, APP + 0x800, 65536, upd, how)), ('dlc', (0x82, APP + 0x1003, 0, dlc, how, struct.pack('<QQ', APP, 0)))):
                (d / f'{n}.{ext}').write_bytes(package(*args))
            made[how] = sorted(d.iterdir())
        checks = 0
        def ok(what, cond, more=''):
            nonlocal checks
            if not cond: raise SystemExit(f'[RED] {what}: {more}\n--- the log ends:\n' + '\n'.join(log.read_text().splitlines()[-25:]))
            checks += 1
        def compare(folder, v, ndlc):
            e = folder / f'extract/v{v}'
            for n, d in exefs[v]: ok(f'{folder.name} ExeFS/{n}', (e / 'ExeFS' / n).read_bytes() == d)
            ok('the icon', (e / 'icon.jpg').read_bytes() == icon); ok('the NACP', len((e / 'control.nacp').read_bytes()) == 0x4000)
            for img, want in [(e / 'RomFS.img', files[v])] + ([(folder / 'aoc/3.img', dlc_files)] if ndlc else []):
                romfs.Image(img)   # raises for an image the packing script would refuse
                raw = img.read_bytes(); ok(f'{img.name} header', raw[:8] == b'DMROMFS1')
                for p, d in want.items(): ok(f'{img.name}{p}', read_image(raw, p) == d, 'other contents')
            ok('no temporary files', not (folder / 'unpack_tmp').exists() and not list(folder.rglob('*.part')))
        for how, pk in made.items():
            rc, text, _ = call('nxu_scan', log, keys, '-', *pk)
            ok(f'{how}: scan', rc == 0 and text.split('\t')[:6] == ['game', f'{APP:016X}', 'Проба Test 2', '1.1', '65536', '1'] and text.endswith('\t\n'), (rc, text))
            rc, text, p = call('nxu_unpack', log, keys, '-', f'{APP:016x}', t / f'games_{how}', 1 << 40, *pk)
            ok(f'{how}: unpack', rc == 0 and text == str(t / f'games_{how}/{APP:016X}_build'), (rc, text)); compare(Path(text), 65536, 1)
            ok('the marker', 'state=unpacked' in (Path(text) / 'nxnative-game.txt').read_text()); ok('progress', p.stage == 5 and p.total > 0 and p.done > 0, (p.stage, p.done, p.total))
        only = [f for f in made['nsp'] if f.name == 'base.nsp']; g = t / 'g2'
        rc, text, _ = call('nxu_unpack', log, keys, '-', f'{APP:016x}', g, 1 << 40, *only); ok('the base game alone', rc == 0, (rc, text)); compare(Path(text), 0, 0)
        # The same folder again: a run refused or stopped before it writes leaves the finished game, a full one replaces it with all its files
        again = lambda free, *pk, **k: call('nxu_unpack', log, keys, '-', f'{APP:016x}', g, free, *pk, **k)
        for free, cancel, code in ((1000, 0, 6), (1 << 40, 1, 7)):
            rc, _, _ = again(free, *made['nsp'], cancel=cancel); ok('unpacked again, refused', rc == code, rc); compare(g / f'{APP:016X}_build', 0, 0)
        rc, text, _ = again(1 << 40, *made['nsp']); ok('unpacked again', rc == 0, (rc, text)); compare(Path(text), 65536, 1); ok('the old version is gone', not (Path(text) / 'extract/v0').exists())
        g = t / 'g4'; (g / f'{APP:016X}_build').mkdir(parents=True); (g / f'{APP:016X}_build/mine').write_text('x')
        rc, text, _ = again(1 << 40, *only); ok("another's folder is left alone", rc == 8 and (g / f'{APP:016X}_build/mine').read_text() == 'x', (rc, text))
        merged = [f for f in made['nsp'] if f.name != 'base.nsp']
        rc, text, _ = call('nxu_scan', log, keys, '-', *merged); ok('no base game: scan says so', rc == 0 and text.endswith('\tbase\n'), (rc, text))
        g = t / 'g3'
        def refused(what, code, *a, **k):
            rc, text, _ = call('nxu_unpack', *a, **k); ok(what, rc == code, (rc, text)); ok(f'{what}: nothing is left', not [x for x in g.rglob('*') if x.is_file()], list(g.rglob('*')))
        refused('no base game', 5, log, keys, '-', f'{APP:016x}', g, 1 << 40, *merged)
        refused('stopped', 7, log, keys, '-', f'{APP:016x}', g, 1 << 40, *made['nsz'], cancel=1)
        refused('no space', 6, log, keys, '-', f'{APP:016x}', g, 1000, *only)
        bad = bytearray(only[0].read_bytes()); at = bad.index(base[0][1].data[0x4000:0x4040]) + base[0][1].secs[1][0] - 0x4000 + 6 * 0x4000 + 0x100000; bad[at] ^= 1
        (t / 'bad.nsp').write_bytes(bad); refused('a damaged file', 3, log, keys, '-', f'{APP:016x}', g, 1 << 40, t / 'bad.nsp')
        (t / 'cut.nsp').write_bytes(only[0].read_bytes()[:-5000]); rc, text, _ = call('nxu_scan', log, keys, '-', t / 'cut.nsp'); ok('a file cut short', rc == 0 and text.startswith('bad\tcut.nsp\t') and 'cut short' in text, (rc, text))
        few = t / 'few.keys'; few.write_text(''.join(f'{k} = {v.hex()}\n' for k, v in KEYS.items() if k != 'titlekek_00'))
        rc, text, _ = call('nxu_scan', log, few, '-', *only); ok('a missing key is named', rc == 0 and 'titlekek_00' in text, (rc, text)); refused('a missing key', 4, log, few, '-', f'{APP:016x}', g, 1 << 40, *only)
        for v in KEYS.values(): ok('no key value in the log', v.hex() not in log.read_text().lower())
        print(f'libnxunpack: {checks} checks passed')
    finally: shutil.rmtree(t, ignore_errors=True)

def read_image(raw, path):   # DMROMFS1 by its description (dm/tools/romfs_image.py): entries of 24 bytes, then the names
    index, _, count = struct.unpack_from('<QQQ', raw, 8); names = index + 24 * count; e = lambda i: struct.unpack_from('<QQIHBB', raw, index + 24 * i); a, b, *_ = e(0)
    for part in path[1:].split('/'):
        for i in range(a, a + b):
            x = e(i)
            if raw[names + x[2]:names + x[2] + x[3]].decode() == part: a, b = x[0], x[1]; break
        else: return None
    return raw[a:a + b]

main()
