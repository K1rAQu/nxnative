"""A game's .nup file (Switch 2 games: not encrypted, no keys) unpacked on the device into the build folder that machlator/unpack makes of the other packages.

scripts/pack_nup.py does the work and stays as it is: it reads the container, picks the program and the version and writes the files. Different here, on a phone, is:
  - the container is read piece by piece, not mapped (Reads), its hashes are taken beside the decompression, and the window sees how far it is and can stop it (File);
  - what it cannot run is said before anything is written (why), and so is a lack of space;
  - a second copy of the game never exists: what an earlier unpacking left goes first. A run the system cut off is taken up again, with every image that was finished kept.
"""
import hashlib, importlib.util, os, queue, shutil, sys, threading, types
from pathlib import Path
import nxcode, nxpack

ROOT = nxpack.ROOT
sys.path[:0] = [p for p in (str(ROOT / 'dm/tools'),) if p not in sys.path]
import nacp, npdm, romfs, romfs_image

FAILED, NOTHING, FULL, FOREIGN, DAMAGED = 1, 2, 6, 8, 9   # main.m failure_text; 1: the text is a word of main.m reason_text, or a sentence
S_READ, S_FILES, S_DLC = 1, 4, 5                         # the stages of machlator/unpack/Unpack.cs
CHUNK, SMALL = 4 << 20, 1 << 18


class Fail(Exception):
    def __init__(self, code, text): super().__init__(text); self.code, self.text = code, str(text)


class Reads:
    """What pack_nup.py asks of its memory map, by reads: a map of 50 GB counts each page it touched as this process's memory, and a card or drive that cannot be read ends the
    process instead of raising OSError"""
    def __init__(self, fd, length=0, access=None):
        self.f = os.fdopen(os.dup(fd), 'rb', buffering=0); self.size = os.fstat(fd).st_size
        if not self.size: self.f.close(); raise ValueError('empty')
    def __len__(self): return self.size
    def __getitem__(self, part):
        start, stop, _ = part.indices(self.size); out = []
        self.f.seek(start)
        while start < stop:
            b = self.f.read(stop - start)
            if not b: break   # cut while it was read: the hashes tell
            out.append(b); start += len(b)
        return out[0] if len(out) == 1 else b''.join(out)
    def __buffer__(self, flags): return memoryview(self[:pack.SUPER.size])   # the header, which pack_nup.py unpacks straight from the map
    def close(self): self.f.close()


def _load():   # a copy of its own of the module: its map is replaced
    spec = importlib.util.spec_from_file_location('nxnup_pack_nup', ROOT / 'scripts/pack_nup.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    m.mmap = types.SimpleNamespace(mmap=Reads, ACCESS_READ=None)
    return m


pack = _load()
def _anew(n, ents, dst): Path(dst).unlink(missing_ok=True)   # an image whose stamp does not fit is made again, and goes first: there is no room for two
pack.verified = _anew


class Hashes:
    """SHA-256 on a thread of its own: it, the decompression and the writing all let go of Python's lock"""
    def __init__(self): self.jobs, self.error, self.thread = queue.Queue(4), None, None
    def add(self, h, b):
        if not self.thread: self.thread = threading.Thread(target=self.run, daemon=True); self.thread.start()
        self.jobs.put((h, b))
    def run(self):
        while (job := self.jobs.get()) is not None:
            try: job[0].update(job[1])
            except BaseException as e: self.error = e
            finally: del job; self.jobs.task_done()
    def wait(self):
        self.jobs.join()
        if self.error: e, self.error = self.error, None; raise e
    def close(self):
        if self.thread: self.jobs.put(None); self.thread.join(); self.thread = None


class File(pack.Nup):
    """tell(bytes written): called for every piece; what it raises ends the work"""
    def __init__(self, path, tell=lambda n: None):
        self.tell, self.hashes, self.odd = tell, Hashes(), []   # odd: files that do not begin as their names promise
        super().__init__(path)

    def close(self):
        self.hashes.close(); super().close()

    def children(self, d):
        self.tell(0)
        return super().children(d)

    def bad(self, i, what='it does not match its size or SHA-256'):
        raise pack.Error(f'{self.path}: {self.files[i][0].decode(errors="replace")}: {what} (damaged file)')

    def _lz4b_blocks(self, i, limit=None):
        """pack_nup.py's, its table and blocks read in runs"""
        name, size, _, start, extent, _ = self.files[i]
        def bad(what): self.bad(i, what)
        H, O = pack.LZ4B_HEADER, pack.LZ4B_OFFSET.size
        if extent < H.size: bad('truncated LZ4B header')
        magic, shift, count, flags = H.unpack(self.mm[start:start + H.size])
        if magic != b'LZ4B' or not 12 <= shift <= 16 or flags: bad('invalid LZ4B header')
        full = 1 << shift
        if count != (size + full - 1) // full: bad('invalid LZ4B block count')
        first = H.size + O * (count + 1)
        if first > extent: bad('truncated LZ4B offset table')
        table = memoryview(self.mm[start + H.size:start + first]).cast('Q')   # 8 bytes for 4 to 64 KB of the file
        if table[0] != first or table[count] != extent: bad('invalid LZ4B extent bounds')
        wanted = size if limit is None else min(size, limit); blocks = (wanted + full - 1) // full; k = 0
        while k < blocks:
            a = k
            while k < blocks and table[k + 1] - table[a] <= CHUNK:
                raw = min(full, size - k * full)
                if not 0 < table[k + 1] - table[k] <= raw or table[k + 1] > extent: bad(f'invalid LZ4B block {k} bounds')
                k += 1
            if k == a: bad(f'invalid LZ4B block {k} bounds')
            run = self.mm[start + table[a]:start + table[k]]
            for j in range(a, k):
                raw, data = min(full, size - j * full), run[table[j] - table[a]:table[j + 1] - table[a]]
                if len(data) < raw:
                    try: data = pack.lz4_block(data, raw)
                    except ValueError as e: bad(f'LZ4B block {j}: {e}')
                yield data

    def pieces(self, i):
        name, size, _, at, extent, codec = self.files[i]; end = at + extent
        if codec == 0:
            for p in range(at, end, CHUNK): yield self.mm[p:min(p + CHUNK, end)]
        elif codec == pack.LZ4B:
            part, n = [], 0
            for b in self._lz4b_blocks(i):
                part.append(b); n += len(b)
                if n >= self.DECODE_CHUNK: yield b''.join(part); part, n = [], 0
            if part: yield b''.join(part)
        else:
            d = pack.zstd.ZstdDecompressor()
            try:
                for p in range(at, end, CHUNK):
                    if d.eof: self.bad(i)
                    yield d.decompress(self.mm[p:min(p + CHUNK, end)], max_length=self.DECODE_CHUNK)
                    while not d.eof and not d.needs_input: yield d.decompress(b'', max_length=self.DECODE_CHUNK)
            except (pack.zstd.ZstdError, EOFError) as e: self.bad(i, str(e))
            if not d.eof or d.unused_data: self.bad(i)

    def copy(self, i, out):
        name, size, sha = self.files[i][:3]; h, n = hashlib.sha256(), 0
        heads = romfs_image.FORMAT_HEADS.get(os.path.splitext(os.fsdecode(name))[1].lower())
        try:
            for b in self.pieces(i):
                if not b: continue
                if n + len(b) > size: self.bad(i)
                if heads and not n and not any(len(b) >= 4 and all(x & m == w & m for x, w, m in zip(b, want, mask)) for want, mask in heads): self.odd.append(os.fsdecode(name))
                if len(b) > SMALL: self.hashes.add(h, b)
                else: self.hashes.wait(); h.update(b)
                out.write(b); n += len(b); self.tell(len(b))
        finally: self.hashes.wait()
        if n != size or h.digest() != sha: self.bad(i)
        return n


# ---- what a container holds ----
def programs(n):
    """The title IDs that can be made out of it, the one pack_nup.py takes by itself first: of a Switch 2 Edition the Switch 2 program, then the Switch 1 program, a game of its own"""
    first = pack.scan(n)[0]
    return [first] + ([] if n.multi_program else [n.siblings[i][0] for i in sorted(n.siblings, reverse=True)])


def choose(n, title):
    """→ (base package or None, the package of the newest version, its number, {DLC title ID: package}) of a program, n set to it"""
    app, base, vers, dlc = pack.scan(n)
    if app != title:
        i = next((i for i, (t, _, _) in n.siblings.items() if t == title), None)
        if i is None: raise Fail(NOTHING, f'{title:016X} is not in {n.path.name}')
        app, base, vers, dlc = pack.scan(n, i)
    n.apart = {i for i, (t, _, _) in n.siblings.items() if t >> 56 > title >> 56}   # the Switch 1 program knows nothing of the Switch 2 program's files: they are not unpacked for it
    ver = max(vers, default=0)
    return base, vers[ver] if ver else base, ver, dlc


def profile(title):
    try: return nxcode.profile(f'{title:016X}')
    except nxcode.Refused: return None


def why(n, k, g):
    """What keeps a program from running here (a word of main.m reason_text), '' for nothing: known before its files are unpacked"""
    if g is None: return 'profile'
    if g.get('programs', '') or g.get('program_of', ''): return 'programs'   # its programs start one another, and each would need an engine of its own
    if k.exefs == pack.NO_DIR or None in (n.child(k.exefs, b'main'), head := n.child(k.exefs, b'main.npdm')): return 'code'
    return '' if npdm.aarch64(n.read(head)) else '32bit'


def sizes(n, k, base, dlc):   # bytes of (the code, the game's files, the add-ons)
    return n.tree_bytes(k.exefs), pack.romfs_bytes(n, k, base), sum(n.tree_bytes(d.romfs) for d in dlc.values())


def need(parts): return sum(parts) + sum(parts) // 100 + (32 << 20)   # with the images' index and what the file system itself needs, as Unpack.cs has it


def about(n, k, base, ver, title, g, folder):
    """→ (name, display version, the NACP or None)"""
    own = k.meta().get(pack.T_NACP) or (pack.app_package(n).meta().get(pack.T_NACP) if base is None else None)
    data = own or (base.meta().get(pack.T_NACP) if base is not None else None); name = ''
    if data:
        p = Path(folder) / 'nxnup.nacp'   # nacp.py reads files
        try: p.write_bytes(data); name = nacp.name(p)
        finally: p.unlink(missing_ok=True)
    known = g.builds().get(f'v{ver}', {}).get('display', '') if g else ''
    display = (own and nacp.display_version_data(own)) or known or (data and nacp.display_version_data(data)) or pack.display_label(k) or f'v{ver}'
    return ' '.join((name or (g.get('name', '') if g else '') or f'{title:016X}').split()), ' '.join(display.split()), data


def problem(e, path):
    """(code, text) for an exception that a file is to blame for"""
    text = str(e).replace(f'{path}: ', '')
    if isinstance(e, OSError): return FULL if e.errno == 28 else FAILED, '' if e.errno == 28 else f'{e.strerror or e}'
    if 'copied or downloaded partly' in text or 'too short' in text or text == 'empty file': return DAMAGED, 'cut'
    return DAMAGED if any(w in text for w in ('damaged', 'malformed', 'out of bounds', 'overlap')) else FAILED, text


def scan(paths, folder, say, tell=lambda *a: None):
    """→ lines for the window: Unpack.cs's "game" and "bad" lines, a game's with three fields more: the file's place in paths, the program's index and the console, 1 or 2"""
    out = []
    for at, path in enumerate(map(Path, paths)):
        tell(S_READ, path.name, 0, 0)
        try:
            with File(path, lambda _: tell(S_READ, path.name, 0, 0)) as n:
                rows = []
                for title in programs(n):
                    base, k, ver, dlc = choose(n, title); g = profile(title)
                    try: reason = why(n, k, g); size = 0 if reason else need(sizes(n, k, base, dlc))
                    except pack.Error as e:
                        if not rows: raise
                        say(f'{path.name}: {title:016X} is left out: {e}'); continue   # the game itself is there
                    name, display, _ = about(n, k, base, ver, title, g, folder)
                    rows.append((f'{title:016X}', name, display, ver, len(dlc), size, reason, at, title & 0xFFF, 2 if title >> 56 == 4 else 1))
                    say(f'{path.name}: {title:016X} {name} {display}, v{ver}, {len(dlc)} DLC, {len(n.files)} files' + (f', not for this device: {reason}' if reason else ''))
                out += [('game', *r) for r in rows]
        except (pack.Error, OSError, Fail) as e:
            code, text = (e.code, e.text) if isinstance(e, Fail) else problem(e, path)
            say(f'[RED] {path.name}: {text or e}'); out.append(('bad', path.name, 'cut' if text == 'cut' else text))
    return ''.join('\t'.join(' '.join(str(f).split()) for f in r) + '\n' for r in out)


# ---- one game into its build folder ----
def made(build):   # what an unpacking and nxpack.py make there; a log or anything else in the folder stays
    return [p for p in (build / 'extract', build / 'aoc', build / 'translate', build / 'unpack_tmp', *build.glob('*.app'), *build.glob('*.app.part')) if p.exists()]


def size_of(build): return sum(os.stat(os.path.join(d, f)).st_size for p in made(build) for d, _, files in os.walk(p) for f in files)


def remove(p):
    if p.is_dir() and not p.is_symlink(): shutil.rmtree(p)
    else: p.unlink(missing_ok=True)


def leftovers(build, out, k, n):
    """Of an unpacking that was cut off, what this one does not go on with"""
    for p in made(build):
        if p.name not in ('extract', 'aoc'): remove(p)
    for p in list((build / 'extract').iterdir()) if (build / 'extract').is_dir() else ():
        if p != out: remove(p)
    want = {f'{i}.img' for i in pack.sibling_romfs(n, k)}
    for folder in (out, out / pack.PROGRAMS, build / 'aoc'):
        for p in list(folder.iterdir()) if folder.is_dir() else ():
            if p.name.endswith(('.part', '.partial')) or p.name.startswith('stub') or folder.name == pack.PROGRAMS and p.name.removesuffix('.inputs.json') not in want: remove(p)


def image(path): return romfs.Path(str(path))


def split_edition(out, title, dlc_images, say):
    """build_ipa_from_nsp.py stage_upgrade_split: a Switch 2 Edition whose packer laid the Switch 1 program's files into the Switch 2 program's, with the upgrade beside them as an add-on.
    The game mounts them apart: the files become program 0's image, moved and not copied, and the Switch 2 program gets a small image of its own"""
    whole = out / 'RomFS.img'; r = image(whole); found = None
    if not title & 0xFFF or not dlc_images or (out / pack.PROGRAMS / '0.img').exists(): return
    if (r / 'System/Version.txt').is_file() and not (r / 'System/AoCUpgradeVersion.txt').is_file() and not (r / 'Model/TexH.sbyml').is_file() and (r / '.nrr').is_dir():
        nrrs = sorted(p for p in (r / '.nrr').iterdir() if p.is_file() and p.name.endswith('.nrr'))
        if nrrs and any((image(d) / 'System/AoCUpgradeVersion.txt').is_file() for d in dlc_images): found = [(f'.nrr/{p.name}', p.read_bytes()) for p in nrrs]
    elif (r / 'System/AddressTable').is_dir() and (r / 'System/RegionLangMask.txt').is_file() and not (r / 'System/AocUpgradeVersion.txt').is_file():
        def upgrade(d):
            u = image(d)
            return (u / 'System/AocUpgradeVersion.txt').is_file() and any(p.is_file() and not (r / sub / p.name).is_file() for sub in ('System/AddressTable', 'System/HeapSize') if (u / sub).is_dir()
                                                                         for p in (u / sub).iterdir())
        if any(map(upgrade, dlc_images)): found = [('System/RegionLangMask.txt', (r / 'System/RegionLangMask.txt').read_bytes())]
    if not found: return
    src, stub = out / 'stub', out / 'stub.img'
    for name, data in found: (src / name).parent.mkdir(parents=True, exist_ok=True); (src / name).write_bytes(data)
    romfs_image.pack(src, stub); shutil.rmtree(src); Path(f'{stub}.inputs.json').unlink()
    (out / pack.PROGRAMS).mkdir(exist_ok=True)
    os.replace(whole, out / pack.PROGRAMS / '0.img'); os.replace(stub, whole)
    say(f'the Switch 1 program\'s files, laid into the Switch 2 program\'s, are program 0\'s now; the Switch 2 program keeps {len(found)} of them')


def command_line(out, say):
    """build_ipa_from_nsp.py packed_romfs, REDengine 3: some dumps have the game's options in the root, where it does not look for them"""
    r = image(out / 'RomFS.img')
    if (r / 'bin/commandline.txt').exists() or not all((r / p).is_file() for p in ('commandline.txt', 'bin/gameconf.cfg', 'content/content0/shaderswitch2.cache')): return
    data = (r / 'commandline.txt').read_bytes(); i = romfs.Image(out / 'RomFS.img')
    romfs_image.add_file(i, i.find('bin'), 'commandline.txt', data)
    say('added bin/commandline.txt')


def unpack(path, title, games, free, say, tell):
    """tell(stage, detail, done, total): raises to stop. → the build folder. What it wrote is removed when it fails; a finished game made before stays until this one is sure to fit"""
    path, build = Path(path), Path(games) / f'{title:016X}_build'
    marker = build / nxpack.MARKER; state = [S_READ, 0, 0]; began = False
    def moved(n): state[1] += n; tell(state[0], '', min(state[1], state[2]), state[2])
    try:
        with File(path, moved) as n:
            base, k, ver, dlc = choose(n, title); g = profile(title)
            if reason := why(n, k, g): raise Fail(FAILED, reason)
            if build.exists() and not marker.is_file(): raise Fail(FOREIGN, build)
            info = nxpack.read_marker(build) if marker.is_file() else {}
            parts = sizes(n, k, base, dlc); lack = need(parts) - free - size_of(build)   # all that lies there is kept as a part of this one or goes before it
            if lack > 0: raise Fail(FULL, lack)
            Path(games).mkdir(parents=True, exist_ok=True)
            name, display, control = about(n, k, base, ver, title, g, games)
            out, source = build / 'extract' / f'v{ver}', n.toc_sha.hex()
            say(f'{title:016X} {name} {display}: {k.name}, {len(dlc)} DLC, {sum(parts)} bytes')
            if base is None: say(pack.NO_BASE)

            began = True; again = info.get('state') == 'unpacking' and info.get('source') == source
            build.mkdir(parents=True, exist_ok=True)
            nxpack.write_marker(build, {'title': f'{title:016X}', 'name': name, 'source': source, 'state': 'unpacking'})
            if again: leftovers(build, out, k, n); say('going on with an unpacking that was cut off')
            else:
                for p in made(build): remove(p)
            state[:] = [S_FILES, 0, sum(parts)]
            pack.pack_version(n, k, base, title, out, say, note=say)
            if control and not (out / 'control.nacp').is_file(): (out / 'control.nacp').write_bytes(control)   # an update without one runs with its base game's
            state[:2] = [S_DLC, parts[0] + parts[1]]
            pack.pack_dlc(n, title, dlc, build / 'aoc', say)
            moved(0)
            images = sorted((build / 'aoc').glob('*.img')) if dlc else []
            command_line(out, say); split_edition(out, title, images, say)
            if n.odd: say(f'[RED] {len(n.odd)} files do not begin as their names promise, the copy this file was made of is damaged: ' + ', '.join(n.odd[:20]))
            nxpack.write_marker(build, {'title': f'{title:016X}', 'name': name, 'display': display, 'version': ver, 'dlc': len(dlc), 'programs': 1 + len(n.siblings), 'odd': len(n.odd), 'state': 'unpacked'})
        for p in build.rglob('*.inputs.json'): p.unlink()   # pack_nup.py's own notes for a repeated run
        return build
    except BaseException as e:
        if began:
            try:
                for p in made(build): remove(p)
                if [*build.iterdir()] == [marker]: remove(marker); build.rmdir()
            except OSError as x: say(f'not removed: {x}')
        if isinstance(e, (pack.Error, OSError)): raise Fail(*problem(e, path)) from e
        raise
    finally: romfs._image.cache_clear()   # the images' tables, some ten MB of a large game
