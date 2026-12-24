"""Tessellation without a Metal tessellator (Metal 4 render encoders have no tessellation stage).

The host replays a patch draw as: the vertex shader's capture entry (dmsh_geometry.capture, 144-word records) ->
the hull shader as an ordinary compute kernel -> an expansion kernel that lists each patch's triangles -> the domain
shader as an ordinary vertex function of one indirect draw -> the game's fragment shader (nvn_tess.inc).

SPIRV-Cross writes hull shaders as kernels reading their control points through [[stage_in]] and domain shaders as
post-tessellation vertex functions. Both are rewritten here, from their MSL and the SPIR-V decorations:

* hull: main0_in comes from the capture records (location L = words 16 + 4L, position = words 0..3) through a
  control-point index buffer; the per-control-point output struct and the per-patch output struct are laid out in
  location slots (CP_SLOTS float4 per control point, position in the last; PATCH_SLOTS per patch), so a domain shader
  built on its own finds them by location. Tessellation factors stay in SPIRV-Cross's MTLQuadTessellationFactorsHalf,
  for either domain.
* domain: [[patch]] / [[stage_in]] / [[position_in_patch]] are replaced by reads of those slots, and gl_TessCoord by
  the point the expansion kernel names for it (TESS_MSL dm_tpoint: each patch subdivided by its own hull factors).

The domain shader's control section gives its primitive mode, spacing and vertex order as OpenGL enums.
The translator answers a fixed default (triangles, equal spacing), so the MSL's
[[patch(triangle)]] is not the game's. Quad and triangle domains are rewritten, in all three spacings; isolines raise
ValueError and the shader is left as it was (its draws stay skipped). No game IDs or shader keys participate.
"""
import re
import struct

import dmsh_ampere

CP_SLOTS = 33       # float4 per output control point: locations 0..31, position last
PATCH_SLOTS = 32    # float4 per patch: patch locations 0..31
CAPTURE_WORDS = 144
# The points of the subdivision, shared with the host's expansion kernel (nvn_tess.inc k_tess_msl: keep the two texts identical; test_dmsh_tess.py
# checks it). md, the domain's mode: bit 0 a triangle domain (else quads), bits 1-2 the spacing (0 equal, 1 fractional_odd,
# 2 fractional_even), bit 3 clockwise. L = the hull's six factors as SPIRV-Cross writes them for either domain
# (MTLQuadTessellationFactorsHalf): quads: edges 0 (u=0), 1 (v=0), 2 (u=1), 3 (v=1), inside 0 (u), 1 (v); triangles: edges 0 (u=0),
# 1 (v=0), 2 (w=0), inside L[4].
# A level is clamped as its spacing does (equal [1, lmax], fractional_odd [1, lmax - 1], fractional_even [2, lmax]; NaN -> the
# minimum) and rounded up to n segments (any, odd, even). equal: n equal segments; fractional: n - 2 segments of 1/l and two equal
# shorter ones, symmetric about the middle (OpenGL leaves the placement to the implementation; symmetric, so a shared edge
# evaluated from either side gives the same values): beside the middle point (even) or beside the middle segment (odd). An inside
# level of one is taken as 1 + epsilon (two or three segments, placed as for that level: the short segments of 1 + epsilon would be
# empty and fold), unless every level is one: then the patch is not subdivided (one entry: two triangles of a quad, or the triangle).
# Layout as a hardware tessellator's (a single grid snapped to the edge points folds triangles where an inside level is below an
# edge level): an inner part on the inside levels, and an outer ring of strips, one per edge, each stitching that edge's own
# points (its own level, corner to corner) to the inner part's border; the strips run counter-clockwise in (u, v) and share the
# corner diagonals.
#   quads: the inner part is a grid of (nu-2) x (nv-2) cells on the inside levels' interior lines (positions 1 .. n-1).
#   triangles: the inner part is OpenGL's concentric rings: ring r (1 .. n/2) has its corner at the corner's barycentric weight
#   1 - 4p/3 (p = the inside level's position r: where the perpendiculars to the two edges through their points r meet), its edges
#   cut where the perpendiculars through the points r .. n - r meet them; strips stitch ring r to ring r + 1, and an odd n leaves
#   one triangle in the middle, an even n one point (exactly 1/3, 1/3, 1/3).
# A strip of a outer and b inner segments has a + b triangles in a zipper order fixed by the indices alone (step i of the outer
# chain before step j of the inner one when (2i+1)b <= (2j+1)a). Every triangle lies between two parallel monotone chains or inside
# the grid, so nothing folds or overlaps, and neighbours sharing an edge generate exactly the same edge vertices (no cracks). A
# vertex two strips share is computed by one expression. dm_tpoint, below, is that expression for a point's code; which point each corner of a triangle
# is only the host's kernel works out (nvn_tess.inc dm_tcodes: the walk is five times the rest of a domain shader). Entries: two triangles each (6 vertices; a missing second triangle
# collapses to a point), at most 4096 a patch (quads at level 64: 3844 cells and 252 strip entries), numbered 0 .. dm_tcount - 1:
# quads: the inner cells, then the strips; triangles: the outer strips, the strips of rings 1 .. n/2 - 1, then the middle triangle.
TESS_MSL = """static inline uint dm_tsp(uint md) { return (md >> 1) & 3u; }
static inline float dm_tl(half h, float lmax, uint sp) { float l = float(h), lo = sp == 2u ? 2.0f : 1.0f, hi = sp == 1u ? lmax - 1.0f : lmax; return l >= lo ? min(l, hi) : lo; }
static inline uint dm_tn(float l, uint sp) { return sp == 0u ? uint(ceil(l)) : sp == 1u ? uint(ceil((l - 1.0f) * 0.5f)) * 2u + 1u : uint(ceil(l * 0.5f)) * 2u; }
static inline uint dm_tni(float l, uint sp) { uint n = dm_tn(l, sp); return n != 1u ? n : sp == 1u ? 3u : 2u; }
static inline float dm_tli(float l, uint sp) { return dm_tn(l, sp) != 1u ? l : float(dm_tni(l, sp)); }
static inline float dm_tpos(uint k, uint n, float l, uint sp) {
    uint h = n / 2u; bool hi = 2u * k > n; uint kk = hi ? n - k : k; float p;
    if (kk == 0u) p = 0.0f;
    else if (sp == 0u) p = float(kk) / float(n);
    else if (sp == 2u) p = kk == h ? 0.5f : float(kk) / l;
    else p = kk < h ? float(kk) / l : float(h - 1u) / l + (1.0f - float(n - 2u) / l) * 0.5f;
    return hi ? 1.0f - p : p;
}
static inline bool dm_ttri(uint md) { return (md & 1u) != 0u; }
// A triangle domain's point on the side of corner x towards corner y (z the third) of ring r, at the inside level's point k
// (r <= k <= n - r): weights (x, y, z) = (1 - p_k - p_r / 3, p_k - p_r / 3, 2 p_r / 3); a ring's corners by one expression
static inline float3 dm_tring(uint x, uint r, uint k, uint n, float l, uint sp) {
    float3 w;
    if (2u * r == n) return float3(1.0f / 3.0f);
    float pr = dm_tpos(r, n, l, sp), q = 2.0f * pr / 3.0f;
    if (k == r || k == n - r) { uint c = k == r ? x : (x + 1u) % 3u; w = float3(q); w[c] = 1.0f - 2.0f * q; return w; }
    float pk = dm_tpos(k, n, l, sp);
    w[x] = 1.0f - pk - pr / 3.0f; w[(x + 1u) % 3u] = pk - pr / 3.0f; w[(x + 2u) % 3u] = q;
    return w;
}
// The point a corner's code names (dm_tcodes writes it): bits 30-31 its kind. 0: position i (bits 0-6) of the first inside level and j (bits 8-14) of the second
// (quads); 1: point i of the edge of side s (bits 8-9); 2: point k (bits 0-6) of ring r (bits 8-14) on the side of corner x (bits 16-17) (triangles);
// 3: a corner of a patch that is not subdivided (quads: u bit 0, v bit 1; triangles: its number). What the domain shader runs for each of its vertices
static inline float3 dm_tpoint(uint q, device const half* L, float lmax, uint md) {
    uint sp = dm_tsp(md), kind = q >> 30, i = q & 127u, j = q >> 8 & 127u; bool tri = dm_ttri(md);
    if (kind == 3u) { if (!tri) return float3(float(i & 1u), float(i >> 1 & 1u), 0.0f); float3 w = float3(0.0f); w[i] = 1.0f; return w; }
    if (kind == 1u) {
        uint s = j & 3u; float le = dm_tl(L[tri ? (s + 1u) % 3u : (s + 1u) & 3u], lmax, sp), p = dm_tpos(i, dm_tn(le, sp), le, sp);
        if (tri) { uint x = (s + 2u) % 3u; float3 w = float3(0.0f); w[x] = 1.0f - p; w[(x + 1u) % 3u] = p; return w; }
        return s == 0u ? float3(p, 0.0f, 0.0f) : s == 1u ? float3(1.0f, p, 0.0f) : s == 2u ? float3(p, 1.0f, 0.0f) : float3(0.0f, p, 0.0f);
    }
    float lu = dm_tl(L[4], lmax, sp); uint nu = dm_tni(lu, sp); lu = dm_tli(lu, sp);
    if (tri) return dm_tring(q >> 16 & 3u, j, i, nu, lu, sp);
    float lv = dm_tl(L[5], lmax, sp); uint nv = dm_tni(lv, sp); lv = dm_tli(lv, sp);
    return float3(dm_tpos(i, nu, lu, sp), dm_tpos(j, nv, lv, sp), 0.0f);
}
"""
# What a domain draw binds at INFO_BUFFER (nvn_tess.inc fills it: par[4..15])
DRAW_MSL = "struct dm_tdraw { uint4 a, b; device const uint* list; device const uint* points; };\n"
CP_BUFFER, INFO_BUFFER = 14, 15                  # domain (vertex stage) buffer indices, beside nvn_mtl.m's 1-13 / 16-30
INDEX_BUFFER, CAPTURE_BUFFER = 24, 25            # hull (compute) buffer indices, beside SPIRV-Cross's 26-29

GL_MODES = {0x0004: 'triangles', 0x0007: 'quads', 0x8E7A: 'isolines'}
GL_SPACING = {0x0202: 'equal', 0x8E7B: 'fractional_odd', 0x8E7C: 'fractional_even'}
GL_ORDER = {0x0900: 'cw', 0x0901: 'ccw'}

TESS_M_MODE = 0x11      # bits 0 (triangles) and 4 (isolines)
TESS_M_SPACING = 0x06   # bits 1..2 (0 equal, 1 fractional_odd, 2 fractional_even)
TESS_M_WINDING = 0x08   # bit 3 (clockwise)
TESS_M_POINT = 0x20     # bit 5 (point_mode)


def mode_bits(mode):
    """{'mode', 'spacing', 'winding'} -> TESS_MSL's md: bit 0 triangles, bits 1-2 the spacing (0 equal, 1 fractional_odd, 2 fractional_even), bit 3 clockwise."""
    return (mode['mode'] == 'triangles') | {'equal': 0, 'fractional_odd': 1, 'fractional_even': 2}[mode['spacing']] << 1 | (mode['winding'] == 'cw') << 3


def mode_bits_mask(mode):
    """Partial or complete control_mode dict -> (md, md_mask) for draw-time ds > hs > default resolution."""
    md = mask = 0
    if not mode:
        return md, mask
    if 'mode' in mode:
        mask |= TESS_M_MODE
        if mode['mode'] == 'triangles':
            md |= 0x01
        elif mode['mode'] == 'isolines':
            md |= 0x10
    if 'spacing' in mode:
        mask |= TESS_M_SPACING
        md |= {'equal': 0, 'fractional_odd': 1, 'fractional_even': 2}[mode['spacing']] << 1
    if 'winding' in mode:
        mask |= TESS_M_WINDING
        if mode['winding'] == 'cw':
            md |= 0x08
    if 'point_mode' in mode:
        mask |= TESS_M_POINT
        if mode['point_mode']:
            md |= 0x20
    return md, mask


def resolve_mode(ds_md, ds_mask, hs_md=0, hs_mask=0):
    """Combine domain and hull mode bits with NVN2 precedence (domain > hull > OpenGL default: triangles, equal, ccw)."""
    return (ds_md & ds_mask) | (hs_md & hs_mask & ~ds_mask) | (1 & ~(ds_mask | hs_mask))


def control_mode(ctl, stage='ds'):
    """Hull or domain control section -> declared tessellation fields dict, or None if invalid/truncated.
    NVN2 (version 0xc9) stores (mode, spacing, point_mode, order) at +0x58..+0x64 and per-field presence flags
    (has_mode, has_spacing, has_point_mode, has_order) at +0x68..+0x74 on both hull and domain stages; HLSL-origin
    shaders declare spacing and winding on the hull shader and leave the domain's unset (sdk+0x693fb4 resolves
    domain > hull > default). NVN1 (version 1) stores domain fields at +0x738..+0x744."""
    if dmsh_ampere.is_nvn2(ctl):
        if len(ctl) < 0x78:
            return None
        mode, spacing, point_mode, order, has_mode, has_spacing, has_point, has_order = struct.unpack_from('<8I', ctl, 0x58)
        out = {}
        if has_mode:
            if mode not in GL_MODES:
                return None
            out['mode'] = GL_MODES[mode]
        if has_spacing:
            if spacing not in GL_SPACING:
                return None
            out['spacing'] = GL_SPACING[spacing]
        if has_point:
            out['point_mode'] = point_mode != 0
        if has_order:
            if order not in GL_ORDER:
                return None
            out['winding'] = GL_ORDER[order]
        return out
    if stage != 'ds':
        return {}
    if len(ctl) < 0x748:
        return None
    mode, spacing, point_mode, order = struct.unpack_from('<4I', ctl, 0x738)
    if mode not in GL_MODES or spacing not in GL_SPACING or order not in GL_ORDER:
        return None
    out: dict[str, str | bool] = {'mode': GL_MODES[mode], 'spacing': GL_SPACING[spacing], 'winding': GL_ORDER[order]}
    if point_mode:
        out['point_mode'] = True
    return out


def spirv_io(path):
    """{variable id: {'storage': 'in'|'out', 'location': L or None, 'patch': bool, 'builtin': B or None}}"""
    with open(path, 'rb') as f:
        data = f.read()
    w = struct.unpack('<%dI' % (len(data) // 4), data)
    deco, var = {}, {}
    i = 5
    while i < len(w):
        n, op = w[i] >> 16, w[i] & 0xffff
        if not n or i + n > len(w):
            raise ValueError('tessellation: invalid SPIR-V')
        if op == 71 and n >= 3:           # OpDecorate target decoration [literal]
            d = deco.setdefault(w[i + 1], {})
            if w[i + 2] == 30 and n >= 4: d['location'] = w[i + 3]
            elif w[i + 2] == 15: d['patch'] = True
            elif w[i + 2] == 11 and n >= 4: d['builtin'] = w[i + 3]
        elif op == 59 and n >= 4:         # OpVariable type id storage
            if w[i + 3] in (1, 3):
                var[w[i + 2]] = 'in' if w[i + 3] == 1 else 'out'
        i += n
    return {v: {'storage': s, 'location': deco.get(v, {}).get('location'), 'patch': deco.get(v, {}).get('patch', False),
                'builtin': deco.get(v, {}).get('builtin')} for v, s in var.items()}


_MEMBER = re.compile(r'^\s*(float|int|uint)(\d?) (\w+)(?: \[\[([^\]]*)\]\])?;\s*$')


def _struct(src, name):
    m = re.search(r'struct ' + name + r'\s*\{(.*?)\};', src, re.S)
    if not m:
        return None, []
    return m, [ln for ln in m.group(1).splitlines() if ln.strip()]


def _location(io, member, storage, patch):
    """A struct member's location from its SPIR-V variable (SPIRV-Cross names unnamed variables m_<id>)."""
    m = re.fullmatch(r'm_(\d+)', member)
    if not m:
        raise ValueError(f'tessellation: member {member} is not a SPIR-V variable name')
    v = io.get(int(m.group(1)))
    if not v or v['storage'] != storage or v['location'] is None or v['patch'] != patch or not 0 <= v['location'] < 32:
        raise ValueError(f'tessellation: no {"patch " if patch else ""}{storage}put location for {member}')
    return v['location']


def _slot_struct(name, members, slots, position_slot):
    """members: [(type, n, member, slot)] -> a struct of float4-sized slots keeping the member names."""
    by = {}
    for ty, n, mem, slot in members:
        if n not in ('4',) or slot in by:
            raise ValueError(f'tessellation: {name}.{mem} is not one 4-component slot')
        by[slot] = (f'{ty}4', mem)
    lines = []
    for s in range(slots):
        ty, mem = by.get(s, ('float4', f'dm_p{s}'))
        lines.append(f'    {ty} {mem};')
    return f'struct {name}\n{{\n' + '\n'.join(lines) + '\n};'


def _words(ty, n, base):
    k = int(n or 1)
    ws = ', '.join(f'dm_r[{base + c}]' for c in range(k))
    vec = 'uint' + (str(k) if k > 1 else '')
    t = ty + (str(k) if k > 1 else '')
    return f'as_type<{t}>({vec}({ws}))' if ty != 'uint' else f'{vec}({ws})'


def hull(src, spv, mode=None):
    """Rewrite a SPIRV-Cross tessellation-control kernel. -> (source, facts)"""
    io = spirv_io(spv)
    if not re.search(r'\bkernel void main0\(main0_in in \[\[stage_in\]\], ', src):
        raise ValueError('tessellation: hull kernel without a stage_in control point')
    out_cp = re.search(r'device main0_out\* gl_out = &spvOut\[gl_PrimitiveID \* (\d+)\];', src)
    if not out_cp:
        raise ValueError('tessellation: hull output control point count not found')
    # inputs: the capture record of each input control point
    m, lines = _struct(src, 'main0_in')
    if not m:
        raise ValueError('tessellation: hull without main0_in')
    loads, plain, in_bytes = [], [], 0
    for ln in lines:
        v = _MEMBER.match(ln)
        if not v or not v.group(4) or not v.group(4).startswith('attribute('):
            raise ValueError('tessellation: unknown hull input ' + ln.strip())
        ty, n, mem = v.group(1), v.group(2), v.group(3)
        if mem == 'gl_Position':
            base = 0
        else:
            loc = _location(io, mem, 'in', False)
            if int(v.group(4)[10:-1]) != loc:
                raise ValueError(f'tessellation: hull input {mem} attribute is not its location')
            base = 16 + 4 * loc
        loads.append(f'in.{mem} = {_words(ty, n, base)};')
        plain.append(f'    {ty}{n} {mem};')
        in_bytes += 16
    src = src[:m.start()] + 'struct main0_in\n{\n' + '\n'.join(plain) + '\n};\n\n' + (
           '// Maxwell reads an input control point past the patch (the translator\'s index 0x80000000 for one) as zero\n'
           'static inline main0_in dm_gin(threadgroup main0_in* p, int i, uint n) { return uint(i) < n ? p[i] : main0_in{}; }') + src[m.end():]
    # outputs: location slots
    for name, slots, patch in (('main0_out', CP_SLOTS, False), ('main0_patchOut', PATCH_SLOTS, True)):
        m, lines = _struct(src, name)
        if not m:
            if name == 'main0_out':
                raise ValueError('tessellation: hull without main0_out')
            continue
        members = []
        for ln in lines:
            v = _MEMBER.match(ln)
            if not v or v.group(4):
                raise ValueError(f'tessellation: unknown hull output {ln.strip()}')
            ty, n, mem = v.group(1), v.group(2) or '1', v.group(3)
            slot = CP_SLOTS - 1 if mem == 'gl_Position' and not patch else _location(io, mem, 'out', patch)
            members.append((ty, n, mem, slot))
        src = src[:m.start()] + _slot_struct(name, members, slots, CP_SLOTS - 1) + src[m.end():]
    src = src.replace('kernel void main0(main0_in in [[stage_in]], ', 'kernel void main0(', 1)
    src = re.sub(r'(threadgroup main0_in\* gl_in \[\[threadgroup\(0\)\]\])\)',
                 rf'\1, device const uint* dm_tidx [[buffer({INDEX_BUFFER})]], device const uint* dm_tcap [[buffer({CAPTURE_BUFFER})]])', src, count=1)
    if 'dm_tcap' not in src:
        raise ValueError('tessellation: hull kernel parameters not recognized')
    body = re.search(r'kernel void main0\([^{]*\)\s*\{\n', src)
    if not body:
        raise ValueError('tessellation: hull kernel body not found')
    pro = ('    main0_in in = {};\n'
           '    if (gl_InvocationID < spvIndirectParams[0])\n    {\n'
           '        device const uint* dm_r = dm_tcap + ulong(dm_tidx[gl_PrimitiveID * spvIndirectParams[0] + gl_InvocationID]) * '
           f'{CAPTURE_WORDS}u;\n' + ''.join(f'        {x}\n' for x in loads) + '    }\n')
    src = src[:body.end()] + pro + src[body.end():]
    src, n_reads = re.subn(r'\bgl_in\[(_\d+)\]', r'dm_gin(gl_in, \1, spvIndirectParams[0])', src)
    if 'gl_in[gl_InvocationID] = in;' not in src:
        raise ValueError('tessellation: hull without its control point store')
    md, md_mask = mode_bits_mask(mode)
    facts = {'out_cp': int(out_cp.group(1)), 'in_bytes': in_bytes, 'cp_slots': CP_SLOTS, 'patch_slots': PATCH_SLOTS, 'md': md, 'md_mask': md_mask}
    if mode:
        for k in ('mode', 'spacing', 'winding', 'point_mode'):
            if k in mode:
                facts[k] = mode[k]
    return src, facts


def domain(src, spv, mode):
    """Rewrite a SPIRV-Cross post-tessellation vertex function into a plain vertex function. -> (source, facts)"""
    if mode is None:
        raise ValueError('tessellation: domain mode is missing')
    if mode.get('mode') == 'isolines':
        raise ValueError('tessellation: domain mode isolines is not implemented (quads and triangles)')
    if mode.get('point_mode'):
        raise ValueError('tessellation: domain point mode is not implemented')
    md, md_mask = mode_bits_mask(mode)
    io = spirv_io(spv)
    entry_pattern = re.compile(r'\[\[ patch\(\w+, \d+\) \]\] vertex main0_out main0\((.*?)\)\s*\{\n', re.S)
    entry = entry_pattern.search(src)
    if not entry:
        raise ValueError('tessellation: domain without a patch vertex entry')
    params = [p.strip() for p in entry.group(1).split(', ') if p.strip()]
    patch_param = 'main0_patchIn patchIn [[stage_in]]'
    keep = []
    for p in params:
        if p in (patch_param, 'float3 gl_TessCoord [[position_in_patch]]'):
            continue
        if re.fullmatch(r'uint gl_PrimitiveID \[\[patch_id\]\]', p):
            continue
        if not p.startswith('constant spvDescriptorSetBuffer0& '):
            raise ValueError('tessellation: unknown domain parameter ' + p)
        keep.append(p)
    keep += ['uint dm_vid [[vertex_id]]', f'device const float4* dm_tbuf [[buffer({CP_BUFFER})]]', f'constant dm_tdraw& dm_ti [[buffer({INFO_BUFFER})]]']
    # control point inputs
    m, lines = _struct(src, 'main0_in')
    cp_loads = []
    if m:
        plain = []
        for ln in lines:
            v = _MEMBER.match(ln)
            if not v or not v.group(4) or not v.group(4).startswith('attribute('):
                raise ValueError('tessellation: unknown domain input ' + ln.strip())
            ty, n, mem = v.group(1), v.group(2) or '1', v.group(3)
            if n != '4':
                raise ValueError('tessellation: domain input ' + mem + ' is not a 4-component slot')
            slot = CP_SLOTS - 1 if mem == 'gl_Position' else _location(io, mem, 'in', False)
            cp_loads.append((mem, ty, slot))
            plain.append(f'    {ty}4 {mem};')
        src = src[:m.start()] + 'struct main0_in\n{\n' + '\n'.join(plain) + '\n};' + src[m.end():]
    m, lines = _struct(src, 'main0_patchIn')
    if bool(m) != (patch_param in params):
        raise ValueError('tessellation: domain patch input struct and parameter disagree')
    patch_loads, plain = [], []
    for ln in lines:
        if ln.strip() == 'patch_control_point<main0_in> gl_in;':
            plain.append('    dm_cps<main0_in> gl_in;')
            continue
        v = _MEMBER.match(ln)
        if not v or not v.group(4) or not v.group(4).startswith('attribute('):
            raise ValueError('tessellation: unknown domain patch input ' + ln.strip())
        ty, n, mem = v.group(1), v.group(2) or '1', v.group(3)
        if n != '4':
            raise ValueError('tessellation: domain patch input ' + mem + ' is not a 4-component slot')
        patch_loads.append((mem, ty, _location(io, mem, 'in', True)))
        plain.append(f'    {ty}4 {mem};')
    # Maxwell reads an attribute of a control point past the patch (the translator's index 0x80000000 for one) as zero.
    # Control points named by a number (all, in most shaders) are read one by one: an array of every control point in thread
    # memory went to scratch memory on Adreno (Machlator, 2026-12-24). Any other use of gl_in keeps the array.
    fixed = re.compile(r'\bpatchIn\.gl_in\[(\d+)u?\]\.(\w+)\b')
    named = sorted({(int(i), mem) for i, mem in fixed.findall(src)})
    known = {mem for mem, _, _ in cp_loads}
    single = m is not None and all(mem in known for _, mem in named) and 'gl_in' not in fixed.sub('', src).replace('patch_control_point<main0_in> gl_in;', '')
    array = '' if single else ('template<typename T> struct dm_cps\n{\n    T e[32];\n    uint n;\n'
                               '    T operator[](uint i) const thread { return i < n && i < 32u ? e[i] : T{}; }\n'
                               '    uint size() const thread { return n; }\n};\n\n')
    helper = array + TESS_MSL + DRAW_MSL + '\n'

    if single:
        plain = [ln for ln in plain if 'gl_in' not in ln]
        src = fixed.sub(lambda f: f'dm_c{f.group(1)}_{f.group(2)}', src)
        m, _ = _struct(src, 'main0_patchIn')
    if m:
        src = src[:m.start()] + helper + ('struct main0_patchIn\n{\n' + '\n'.join(plain) + '\n};' if plain else '') + src[m.end():]
    entry = entry_pattern.search(src)
    o = re.search(r'struct main0_out\s*\{(.*?)\};', src, re.S)
    pos = re.search(r'float4 (\w+) \[\[position(?:, invariant)?\]\];', o.group(1)) if o else None
    if not pos:
        raise ValueError('tessellation: domain output without a position')
    if not entry:
        raise ValueError('tessellation: domain entry point not found')
    ld = lambda v, ty, at: f'as_type<{ty}4>({at})' if ty != 'float' else at
    # dm_ti (nvn_tess.inc): a = {0, control points, patch-output offset, 0}, b = {factor offset, 0, md, lmax}, the entry list and the points. Vertex v is
    # corner v % 6 of the list entry v / 6 (patch << 12 | entry), at the point its code names; both are written by the host's expansion
    # kernel, which lists no entry for a culled patch. The effective mode (md) is resolved at draw time from the paired hull and domain shaders.
    pro = ['    uint gl_PrimitiveID = dm_ti.list[dm_vid / 6u] >> 12;',
           '    device const half* dm_lev = (device const half*)((device const uchar*)dm_tbuf + dm_ti.b.x) + ulong(gl_PrimitiveID) * 6u;',
           '    float3 gl_TessCoord = dm_tpoint(dm_ti.points[dm_vid], dm_lev, float(dm_ti.b.w), dm_ti.b.z);']
    # SPIRV-Cross omits the stage-in struct for procedural domain shaders that read
    # tessellation coordinates or a primitive ID without consuming patch attributes.
    if m:
        pro.insert(0, '    uint dm_ncp = dm_ti.a.y;')
        pro += ['    device const float4* dm_cp = dm_tbuf + ulong(gl_PrimitiveID) * dm_ncp * ' + str(CP_SLOTS) + 'u;',
                '    device const float4* dm_pp = dm_tbuf + dm_ti.a.z / 16u + ulong(gl_PrimitiveID) * ' + str(PATCH_SLOTS) + 'u;']
        if plain:
            pro += ['    main0_patchIn patchIn;']
        if single:
            kind = {mem: (ty, slot) for mem, ty, slot in cp_loads}
            for i, mem in named:
                ty, slot = kind[mem]
                pro += [f'    {ty}4 dm_c{i}_{mem} = ' + (f'{i}u < dm_ncp ? {ld(mem, ty, f"dm_cp[{i * CP_SLOTS + slot}u]")} : {ty}4(0);' if i < 32 else f'{ty}4(0);')]
        else:
            pro += ['    patchIn.gl_in.n = dm_ncp;',
                    '    for (uint dm_i = 0; dm_i < dm_ncp && dm_i < 32u; dm_i++)',
                    '    {']
            pro += [f'        patchIn.gl_in.e[dm_i].{mem} = {ld(mem, ty, f"dm_cp[dm_i * {CP_SLOTS}u + {slot}u]")};' for mem, ty, slot in cp_loads]
            pro += ['    }']
        pro += [f'    patchIn.{mem} = {ld(mem, ty, f"dm_pp[{slot}u]")};' for mem, ty, slot in patch_loads]
    body_start = entry.end()
    end, depth = body_start, 1
    while depth and end < len(src):
        depth += (src[end] == '{') - (src[end] == '}')
        end += 1
    body = src[body_start:end - 1]
    if 'return out;' not in body:
        raise ValueError('tessellation: domain without return')
    head = 'vertex main0_out main0(' + ', '.join(keep) + ')\n{\n'
    src = src[:entry.start()] + ('' if m else TESS_MSL + DRAW_MSL + '\n') + head + '\n'.join(pro) + '\n' + body + src[end - 1:]
    facts = {'md': md, 'md_mask': md_mask, 'cp_slots': CP_SLOTS, 'patch_slots': PATCH_SLOTS}
    for k in ('mode', 'spacing', 'winding', 'point_mode'):
        if k in mode:
            facts[k] = mode[k]
    return src, facts
