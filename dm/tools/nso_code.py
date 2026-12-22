#!/usr/bin/env python3
"""Where an NSO's text segment holds code: function ranges from .eh_frame, and data blocks in the text that no function covers.
patch_nso.py and insn_census.py import it. Usage on its own: nso_code.py <module.nso | decompressed image .bin> (lists the data blocks)

A data block is a stretch of at least DATA_MIN bytes between FDE ranges in which more than a quarter of the words do not decode as instructions. Absolum's main
(.NET NativeAOT on SDK 18) starts its text with 1.7 MB of data that no code references (no adrp, no relocation): 62% of its words do not decode, and 6,858 of the
rest read as instructions that use x18, which a linear sweep would rewrite. Code without unwind information (zlib, libunwind's register restore) stays code: it decodes."""
import bisect, re, struct
try: import nxcs   # machlator/translate/nxcs.c: the slowest looks in C
except ImportError: nxcs = None

DATA_MIN = 0x1000


def eh_frame_hdr(img):
    """(eh_frame_hdr offset, its end) from the MOD0 header"""
    m0 = struct.unpack_from('<I', img, 4)[0]
    assert img[m0:m0 + 4] == b'MOD0', 'no MOD0'
    return m0 + struct.unpack_from('<i', img, m0 + 16)[0], m0 + struct.unpack_from('<i', img, m0 + 20)[0]


def _read(img, o, enc, ehs):
    fmt, app = enc & 0xF, enc & 0x70
    if fmt == 0x1: v, end = _uleb(img, o); sz = end - o
    elif fmt == 0x2: v, sz = struct.unpack_from('<H', img, o)[0], 2
    elif fmt == 0x3: v, sz = struct.unpack_from('<I', img, o)[0], 4
    elif fmt == 0xA: v, sz = struct.unpack_from('<h', img, o)[0], 2
    elif fmt == 0xB: v, sz = struct.unpack_from('<i', img, o)[0], 4
    elif fmt in (0x0, 0x4): v, sz = struct.unpack_from('<Q', img, o)[0], 8
    elif fmt == 0xC: v, sz = struct.unpack_from('<q', img, o)[0], 8
    else: raise ValueError(f'pointer encoding {enc:#x} at {o:#x}')
    if app == 0x10: v += o
    elif app == 0x30: v += ehs
    return v, sz


def _uleb(img, o):
    r = sh = 0
    while True:
        b = img[o]; o += 1; r |= (b & 0x7F) << sh; sh += 7
        if not b & 0x80: return r, o


def _cie_encodings(img, cie, ehs):
    ver = img[cie + 8]; p = cie + 9
    aug = img[p:img.index(b'\0', p)]; p += len(aug) + 1
    if ver >= 4: p += 2   # address size and segment selector size
    _, p = _uleb(img, p)                                  # code alignment
    while img[p] & 0x80: p += 1                           # data alignment (sleb)
    p += 1
    p = p + 1 if ver == 1 else _uleb(img, p)[1]           # return address register
    enc, lenc = 0, None
    if aug.startswith(b'z'):
        _, p = _uleb(img, p)
        for ch in aug[1:]:
            if ch == ord('R'): enc = img[p]; p += 1
            elif ch == ord('P'): pe = img[p]; p += 1; p += _read(img, p, pe, ehs)[1]
            elif ch == ord('L'): lenc = img[p]; p += 1
    return enc, lenc, aug.startswith(b'z') and b'P' in aug


def _frame_entries(img, o, ehs):
    """Read the CIE and FDE records until .eh_frame's zero terminator."""
    cies, out = {}, []
    entry_has_code = any(img[:4])
    while o + 8 <= len(img):
        length, cid = struct.unpack_from('<II', img, o)
        end = o + 4 + length
        if length < 4 or length == 0xFFFFFFFF or end > len(img): break
        if cid == 0:
            cies[o] = _cie_encodings(img, o, ehs)[0]
        elif (enc := cies.get(o + 4 - cid)) is not None and enc != 0xFF:
            field = o + 8
            pc, size = _read(img, field, enc, ehs)
            span, _ = _read(img, field + size, enc & 0xF, ehs)
            # A discarded FDE can resolve to the field itself, to an unused module entry, or to an empty range.
            if span > 0 and 0 <= pc < len(img) and pc != field and (pc or entry_has_code):
                out.append((pc, o))
        o = end
    return out


def fde_table(img):
    """[(function start, FDE offset)] from the header's search table or the raw .eh_frame records."""
    ehs, ehe = eh_frame_hdr(img)
    if ehs == ehe and ehs != struct.unpack_from('<I', img, 4)[0]:   # devkitA64 points both MOD0 fields directly at .eh_frame
        return _frame_entries(img, ehs, ehs)
    if ehe - ehs < 4 or img[ehs] != 1: return []
    _, penc, cenc, tenc = img[ehs:ehs + 4]
    o = ehs + 4
    if cenc == 0xFF or tenc in (0xFF, 0):   # the search table may be omitted while the .eh_frame pointer is still present
        return [] if penc == 0xFF else _frame_entries(img, _read(img, o, penc, ehs)[0], ehs)
    if penc != 0xFF: _, s = _read(img, o, penc, ehs); o += s
    n, s = _read(img, o, cenc, ehs); o += s
    out = []
    for _ in range(n):
        a, s = _read(img, o, tenc, ehs); o += s
        f, s = _read(img, o, tenc, ehs); o += s
        out.append((a, f))
    return out


def fde_ranges(img):
    """Sorted [(start, end)] of every function the FDEs describe (pc begin and pc range, in the encoding the FDE's CIE gives)"""
    ehs, _ = eh_frame_hdr(img)
    cies = {}

    out = []
    for _, f in fde_table(img):
        cptr = f + 4
        cie = cptr - struct.unpack_from('<I', img, cptr)[0]
        if cie not in cies: cies[cie] = _cie_encodings(img, cie, ehs)[0]
        enc = cies[cie]
        st, s = _read(img, f + 8, enc, ehs)
        ln, _ = _read(img, f + 8 + s, enc & 0xF, ehs)
        out.append((st, st + ln))
    return sorted(out)


def landing_pads(img):
    """{landing pad: [(start, end) of the calls it catches]} from every FDE's LSDA (.gcc_except_table, C++ exceptions): the unwinder enters a landing pad from one of those
    calls, with the callee-saved registers as the call left them. Empty for a module without exception tables. Only a CIE with a personality routine ('P') has such an
    LSDA: one with 'L' alone points at the runtime's own data (Absolum main, .NET NativeAOT: 'zLR'), and a table whose records leave its function is not one either"""
    ehs, _ = eh_frame_hdr(img)
    cies, out = {}, {}

    for _, f in fde_table(img):
        try:
            cptr = f + 4
            cie = cptr - struct.unpack_from('<I', img, cptr)[0]
            if cie not in cies: cies[cie] = _cie_encodings(img, cie, ehs)
            enc, lenc, has_personality = cies[cie]
            if lenc is None or lenc == 0xFF or not has_personality: continue
            st, s = _read(img, f + 8, enc, ehs); p = f + 8 + s
            ln, s = _read(img, p, enc & 0xF, ehs); p += s
            _, p = _uleb(img, p)   # augmentation length
            lsda, _ = _read(img, p, lenc, ehs)
            if not lsda: continue
            p = lsda; lpe = img[p]; p += 1
            lpstart = st
            if lpe != 0xFF: lpstart, s = _read(img, p, lpe, ehs); p += s
            tte = img[p]; p += 1
            if tte != 0xFF: _, p = _uleb(img, p)
            cse = img[p]; p += 1
            n, p = _uleb(img, p); end = p + n; got = []
            while p < end:
                cs, s = _read(img, p, cse & 0xF, ehs); p += s
                cl, s = _read(img, p, cse & 0xF, ehs); p += s
                lp, s = _read(img, p, cse & 0xF, ehs); p += s
                _, p = _uleb(img, p)   # action
                if cs + cl > ln or (lp and not st <= lpstart + lp < st + ln): raise ValueError('a call site outside its function')
                if lp: got.append((lpstart + lp, (st + cs, st + cs + cl)))
            for pad, r in got: out.setdefault(pad, []).append(r)
        except (ValueError, IndexError, struct.error): continue   # a table this reader does not know: its pads stay unseen, as without exception tables
    return out


def words_with_top(img, start, end, tops):
    """The offsets in [start, end) (both multiples of 4) of the words whose top byte is one of tops, in order. bytes.translate and re do the looking, so a scan of a whole module for a few
    kinds of instruction costs Python only the words it is about"""
    if nxcs and end - start >= 4: yield from words_like_any(img, start, end, [(0xFF000000, t << 24) for t in tops]); return
    mark = bytearray(256)
    for t in tops: mark[t] = 1
    for m in re.finditer(b'\x01', bytes(img[start + 3:end:4]).translate(bytes(mark))): yield start + 4 * m.start()


_planes = (None, {})   # the last bytes object looked through, and its bytes 0–3 of every word: a finder asks about the same image several times
def words_like(img, start, end, mask, value):
    """The offsets in [start, end) (both multiples of 4) of the words w with w & mask == value, in order. Each byte the mask names is compared over the whole range by bytes.translate, the
    answers are joined as one large number, and re finds the words in what is left, so Python sees only those"""
    global _planes
    if end - start < 4: return
    if nxcs: yield from words_like_any(img, start, end, [(mask, value)]); return
    planes = _planes[1] if type(img) is bytes and _planes[0] is img else {}
    if type(img) is bytes: _planes = (img, planes)
    both = None
    for b in range(4):
        m, v = mask >> 8 * b & 255, value >> 8 * b & 255
        if not m: continue
        if (start, end, b) not in planes: planes[start, end, b] = bytes(img[start + b:end - 3 + b:4])
        hit = planes[start, end, b].translate(bytes(x & m == v for x in range(256)))
        both = int.from_bytes(hit, 'little') & both if both is not None else int.from_bytes(hit, 'little')
    if not both: return
    for m in re.finditer(b'\x01', both.to_bytes((end - start) // 4, 'little')): yield start + 4 * m.start()


def words_like_any(img, start, end, pairs):
    """The offsets of the words w with w & mask == value for any (mask, value) of pairs, in order"""
    if end - start < 4: return []
    if nxcs:
        with memoryview(img) as v, v[start:end] as part: return nxcs.like(part, start, struct.pack(f'<{2 * len(pairs)}I', *(x for p in pairs for x in p)))
    return sorted({o for mask, value in pairs for o in words_like(img, start, end, mask, value)})


def branches_into(img, start, end, ranges, outside):
    """[(k, at, target)] of the direct branches (b, bl, b.cond, cbz / cbnz, tbz / tbnz) in [start, end) whose target lies in ranges[k]; ranges: sorted and apart. outside: without those
    that stay inside the range they reach"""
    if not ranges or end - start < 4: return []
    if nxcs: return nxcs.branches(bytes(img[start:end]), start, struct.pack(f'<{len(ranges)}Q', *(a for a, _ in ranges)), struct.pack(f'<{len(ranges)}Q', *(b for _, b in ranges)), outside)
    out, lo = [], [a for a, _ in ranges]
    for at in words_with_top(img, start, end, (*range(0x14, 0x18), *range(0x94, 0x98), 0x54, 0x34, 0x35, 0xB4, 0xB5, 0x36, 0x37, 0xB6, 0xB7)):
        w = struct.unpack_from('<I', img, at)[0]; t = w >> 24
        if t == 0x54 and w & 0x10: continue
        if t == 0x54 or t & 0x7E == 0x34: d = (w >> 5) & 0x7FFFF; d -= (d & 0x40000) << 1
        elif t & 0x7E == 0x36: d = (w >> 5) & 0x3FFF; d -= (d & 0x2000) << 1
        else: d = w & 0x3FFFFFF; d -= (d & 0x2000000) << 1
        dest = at + 4 * d; k = bisect.bisect_right(lo, dest) - 1
        if k >= 0 and dest < ranges[k][1] and not (outside and ranges[k][0] <= at < ranges[k][1]): out.append((k, at, dest))
    return out


def data_blocks(img, text_end, md):
    """Sorted [(start, end)] of the data blocks in text [0, text_end) (see the module docstring). md: a capstone AArch64 disassembler"""
    # An NRO's text includes its header: the build ID at +0x40 is arbitrary bytes, not instructions. FFX/X-2's magic_0898_2015.nro has a literal ldr x18 there.
    # Keep the entry branch and MOD0 pointer (+0..+8), but never scan the reserved word or NRO0 header (+8..+0x80), even when this gap is shorter than DATA_MIN.
    nro = img[0x10:0x14] == b'NRO0'
    gaps, last = [], 0x80 if nro else 0
    for s, e in fde_ranges(img):
        if s >= text_end: break
        if s > last: gaps.append((last, s))
        last = max(last, e)
    if last < text_end: gaps.append((last, text_end))
    out = [(8, 0x80)] if nro else []
    for s, e in gaps:
        s, e = (s + 3) & ~3, e & ~3
        if e - s < DATA_MIN: continue
        if nxcs and getattr(md, 'nxcs', False): undecodable = nxcs.undecodable(md.csh.value, bytes(img[s:e]), s)
        else: undecodable = sum(1 for a in range(s, e, 4) if next(md.disasm_lite(bytes(img[a:a + 4]), a), None) is None)
        if undecodable * 4 > (e - s) // 4: out.append((s, e))
    return out


if __name__ == '__main__':
    import sys
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    p = sys.argv[1]; raw = open(p, 'rb').read()
    if raw[:4] == b'NSO0':
        import nso
        try: m = nso.load(raw, p)
        except nso.Error as e: sys.exit(f'[RED] {e}')
        img, text_end = m.image, m.text_end
    else:
        img = raw; text_end = int(sys.argv[2], 0)
    blocks = data_blocks(img, text_end, Cs(CS_ARCH_ARM64, CS_MODE_ARM))
    print(f'{p}: {len(blocks)} data blocks in text, {sum(e - s for s, e in blocks)} bytes')
    for s, e in blocks: print(f'  {s:#x}..{e:#x} ({e - s} bytes)')


def out_store(img, start, size, md):
    """(offset, register) of the one store through a function's second argument, an out pointer (x1, copied once in the prologue: mov xB, x1 ... str xA, [xB]):
    where the SDK's VammManager::AllocateAddressRegion hands the new region's address back (patch_nso.py "Address regions"). ValueError when that shape is not there"""
    import re
    ins = list(md.disasm(bytes(img[start:start + size]), start))
    out = [i for i in ins[:16] if i.mnemonic == 'mov' and re.fullmatch(r'x\d+, x1', i.op_str)]
    if len(out) != 1: raise ValueError('no single copy of the out pointer in the prologue')
    xb = out[0].op_str.split(',')[0]
    st = [i for i in ins if i.mnemonic == 'str' and re.fullmatch(rf'x\d+, \[{xb}\]', i.op_str)]
    if len(st) != 1: raise ValueError(f'{len(st)} stores through the out pointer')
    return st[0].address, int(st[0].op_str.split(',')[0][1:])
