#!/usr/bin/env python3
"""psu.py: parser for IMG PowerVR SGX binary shaders (GL_SGX_BINARY_IMG, ".shd").

parse(bytes) -> dict. Instructions are NOT decoded here (see isa.py): they are returned as raw (w0, w1) pairs.
"""
import json
import struct
import sys

__all__ = ['parse', 'parse_usp', 'ParseError', 'superfasthash', 'reg_name', 'decode_flags', 'inst_desc_names',
           'symbol_slots', 'uniform_map', 'vs_output_reg', 'pretty', 'BLOCK_NAMES']


class ParseError(Exception):
    pass


class R:
    """Bounds-checked cursor over a byte slice."""

    def __init__(s, b, p=0, e=None, big=False):
        s.b, s.p, s.e, s.big = b, p, (len(b) if e is None else e), big

    def _get(s, n, fmt):
        if s.p + n > s.e:
            raise ParseError(f'read of {n} bytes at {s.p:#x} past end {s.e:#x}')
        v = struct.unpack_from(('>' if s.big else '<') + fmt, s.b, s.p)[0]
        s.p += n
        return v

    def u8(s): return s._get(1, 'B')
    def u16(s): return s._get(2, 'H')
    def i16(s): return s._get(2, 'h')
    def u32(s): return s._get(4, 'I')
    def f32(s): return s._get(4, 'f')

    def cstr(s):
        e = s.b.find(b'\0', s.p, s.e)
        if e < 0:
            raise ParseError(f'unterminated string at {s.p:#x}')
        v = s.b[s.p:e].decode('latin1')
        s.p = e + 1
        return v

    def raw(s, n):
        if s.p + n > s.e:
            raise ParseError(f'read of {n} bytes at {s.p:#x} past end {s.e:#x}')
        v = s.b[s.p:s.p + n]
        s.p += n
        return v


def superfasthash(data, seed=None):
    """SuperFastHash variant (seeded with the length, final value + 0x8001): the header's hash."""
    n = len(data)
    h = n if seed is None else seed
    M = 0xffffffff
    rem = n & 3
    p = 0
    for _ in range(n >> 2):
        h = (h + (data[p] | data[p + 1] << 8)) & M
        t = (((data[p + 2] | data[p + 3] << 8) << 11) ^ h) & M
        h = ((h << 16) ^ t) & M
        p += 4
        h = (h + (h >> 11)) & M
    if rem == 3:
        h = (h + (data[p] | data[p + 1] << 8)) & M
        h ^= (h << 16) & M
        h ^= (data[p + 2] << 18) & M
        h = (h + (h >> 11)) & M
    elif rem == 2:
        h = (h + (data[p] | data[p + 1] << 8)) & M
        h ^= (h << 11) & M
        h = (h + (h >> 17)) & M
    elif rem == 1:
        h = (h + data[p]) & M
        h ^= (h << 10) & M
        h = (h + (h >> 1)) & M
    h ^= (h << 3) & M
    h = (h + (h >> 5)) & M
    h ^= (h << 4) & M
    h = (h + (h >> 17)) & M
    h ^= (h << 25) & M
    h = (h + (h >> 6)) & M
    return (h + 0x8001) & M


# ------------------------------------------------------------------ enums (see PSU.md for provenance)
BLOCK_NAMES = {
    1: 'PROGDESC', 2: 'HWCODE', 3: 'BRANCH', 4: 'LABEL',
    5: 'SAMPLE', 6: 'SAMPLE_UNPACK', 7: 'TEXTURE_WRITE', 8: 'END',
}
SHADER_TYPE = {0: 'PS', 1: 'VS'}
# On-disk reg-type used by PS results, sample direct dests and unpack dests/sources.
REG_TYPE = {1: 'temp', 2: 'output', 3: 'pa', 4: 'internal'}
# Two-valued on-disk reg-type: sample dest and scratch temps can only be temp or PA.
TEMP_TYPE = {1: 'temp', 2: 'pa'}
REG_FMT = {1: 'F32', 2: 'F16', 3: 'C10', 4: 'U8'}
# Const-load format, applied by the GL driver (validate.c, 0xba390). 5 and 6 carry a 32-bit value, not a
# constant index. U8 is accepted by the reader but the driver rejects it.
CONST_FMT = {1: 'F32', 2: 'F16', 3: 'C10', 4: 'U8', 5: 'STATIC', 6: 'MEM_BASE'}
ITER_TYPE = {1: 'tc0', 2: 'tc1', 3: 'tc2', 4: 'tc3', 5: 'tc4', 6: 'tc5', 7: 'tc6', 8: 'tc7', 9: 'tc8',
             10: 'tc9', 11: 'v0', 12: 'v1', 13: 'fog', 14: 'pos', 15: 'vprim'}
SA_FLAGS = {0x01: 'MEM_CONST_BASE', 0x02: 'MEM_CONST_BASE2', 0x04: 'SCRATCH_BASE', 0x08: 'REG_CONSTS',
            0x10: 'INDEXED_TEMP_BASE', 0x20: 'TEX_STATE_FIRST_SA'}
PD_FLAGS = {0x001: 'TEXKILL_USED', 0x002: 'LABEL_AT_END', 0x004: 'PER_INSTANCE_MODE',
            0x008: 'DEPTHFEEDBACK', 0x010: 'OMASKFEEDBACK', 0x100: 'ABS_BRANCHES_USED'}
UF_FLAGS = {0x08: 'SPLITALPHACALC', 0x10: 'SPLITCALC'}
PS_INPUT_FLAGS = {1: 'PROJECTED', 2: 'CENTROID', 4: 'ITERATED', 8: 'NO_DATA'}
SAMPLE_FLAGS = {1: 'NON_DEPENDENT', 2: 'PROJECTED', 4: 'CENTROID'}
INST_DESC_FLAGS = {0x01: 'IREGS_LIVE_BEFORE', 0x04: 'NOT_SKIPINV', 0x10: 'DEST_IS_RESULT',
                   0x20: 'SRC0_IS_RESULT', 0x40: 'SRC1_IS_RESULT', 0x80: 'SRC2_IS_RESULT'}
SYM_TYPE = {2: 'float', 3: 'vec2', 4: 'vec3', 5: 'vec4', 6: 'int', 7: 'ivec2', 8: 'ivec3', 9: 'ivec4',
            10: 'bool', 11: 'bvec2', 12: 'bvec3', 13: 'bvec4', 14: 'mat2', 18: 'mat3', 22: 'mat4',
            24: 'sampler2D', 26: 'samplerCube', 29: 'samplerStreamIMG', 30: 'samplerExternalOES', 31: 'struct'}
SYM_QUAL = {3: 'uniform', 4: 'attribute', 5: 'vertex_output', 6: 'fragment_input', 7: 'fragment_output'}
SYM_PREC = {0: 'none', 1: 'lowp', 2: 'mediump', 3: 'highp'}
SYM_MOD = {0: 'none', 1: 'invariant'}
SYM_CLASS = {0: 'inactive', 1: 'numeric', 2: 'sampler'}
PROGRAM_FLAGS = {0x08: 'DISCARD'}


def decode_flags(v, table):
    out = [n for b, n in sorted(table.items()) if v & b]
    rest = v
    for b in table:
        rest &= ~b
    if rest:
        out.append(f'{rest:#x}')
    return out


def reg_name(rtype, num):
    """Conventional register spelling for a named reg-type: r5, o0, pa2, i1."""
    pre = {'temp': 'r', 'output': 'o', 'pa': 'pa', 'internal': 'i', 'sa': 'sa'}.get(rtype, f'{rtype}?')
    return f'{pre}{num}'


def _enum(table, v):
    return table.get(v, f'unknown({v})')


# ------------------------------------------------------------------ USP blocks
def _moe(r):
    flags = r.u16()
    inc = [r.u16() for _ in range(4)]
    base = [r.u16() for _ in range(4)]
    # inc[i], operands dest/src0/src1/src2: bit 15 set means a signed 8-bit increment in the low byte,
    # clear means a swizzle in the low byte (reader 0xd2628). The bit 14 the writer sets on swizzles is ignored.
    ops = []
    for i in range(4):
        v = inc[i]
        lo = v & 0xff
        if v & 0x8000:
            ops.append({'mode': 'increment', 'increment': lo - 256 if lo > 127 else lo, 'base': base[i]})
        else:
            ops.append({'mode': 'swizzle', 'swizzle': lo, 'base': base[i]})
    return {'flags': flags, 'efo_format_control': bool(flags & 1), 'colour_format_control': bool(flags & 2),
            'raw_inc': inc, 'raw_base': base, 'operands': ops}


def _hwcode(r):
    n = r.u16()
    moe = _moe(r)
    descs = [r.u16() for _ in range(n)]
    insts = [(r.u32(), r.u32()) for _ in range(n)]
    return {'count': n, 'moe': moe, 'inst_descs': descs, 'instructions': insts}


def inst_desc_names(x):
    """Names for one entry of a HWCODE block's inst_descs (or a sample's inst_desc)."""
    return decode_flags(x, INST_DESC_FLAGS)


def _branch(r):
    w0, w1 = r.u32(), r.u32()
    lab = r.u16()
    # 0xffff: no destination (the instruction is a LAPC return, not a jump).
    return {'instruction': (w0, w1), 'label_id': lab, 'has_target': lab != 0xffff}


def _label(r):
    return {'label_id': r.u16()}


def _sample(r):
    d = {}
    d['flags'] = r.u16()
    d['flags_names'] = decode_flags(d['flags'], SAMPLE_FLAGS)
    d['moe'] = _moe(r)
    d['sample_id'] = r.u32()
    d['inst_desc'] = r.u16()
    d['texture'] = r.u16()
    d['swizzle'] = r.u16()
    d['swizzle_chans'] = [d['swizzle'] >> (3 * i) & 7 for i in range(4)]
    d['dest_type_raw'] = r.u16()
    d['dest_type'] = _enum(TEMP_TYPE, d['dest_type_raw'])
    d['dest_num'] = r.u16()
    d['direct_dest_type_raw'] = r.u16()
    d['direct_dest_type'] = _enum(REG_TYPE, d['direct_dest_type_raw'])
    d['direct_dest_num'] = r.u16()
    d['temp_type_raw'] = r.u16()
    d['temp_type'] = _enum(TEMP_TYPE, d['temp_type_raw'])
    d['temp_num'] = r.u16()
    d['internal_regs_live'] = r.u16()
    d['internal_regs_c10'] = r.u16()
    d['unpack_format_override'] = r.u16()
    if d['flags'] & 1:
        d['non_dependent'] = True
        d['coord_raw'] = r.u16()
        d['coord'] = _enum(ITER_TYPE, d['coord_raw'])
        d['tex_dim'] = r.u16()
        d['src_type_raw'] = r.u16()
        d['src_type'] = _enum(REG_TYPE, d['src_type_raw'])
        d['src_num'] = r.u16()
        d['base_smp'] = None
    else:
        d['non_dependent'] = False
        d['base_smp'] = (r.u32(), r.u32())
    return d


def _unpack(r):
    d = {}
    d['moe'] = _moe(r)
    d['sample_id'] = r.u32()
    d['inst_desc'] = r.u16()
    d['dest_mask'] = r.u16()
    d['dest_live'] = r.u16()
    rt = [r.u16() for _ in range(4)]
    rn = [r.u16() for _ in range(4)]
    fm = [r.u16() for _ in range(4)]
    cp = [r.u16() for _ in range(4)]
    d['dests'] = []
    for i in range(4):
        used = bool(d['dest_mask'] >> i & 1)
        d['dests'].append({'chan': 'xyzw'[i], 'used': used, 'reg_type_raw': rt[i], 'reg_num': rn[i],
                           'reg_type': _enum(REG_TYPE, rt[i]) if used else None,
                           'format_raw': fm[i], 'format': _enum(REG_FMT, fm[i]) if used else None,
                           'component': cp[i]})
    d['direct_src_type_raw'] = r.u16()
    d['direct_src_type'] = _enum(REG_TYPE, d['direct_src_type_raw'])
    d['direct_src_num'] = r.u16()
    d['base_src_temp_type_raw'] = r.u16()
    d['base_src_temp_type'] = _enum(TEMP_TYPE, d['base_src_temp_type_raw'])
    d['base_src_temp_num'] = r.u16()
    d['temp_type_raw'] = r.u16()
    d['temp_type'] = _enum(TEMP_TYPE, d['temp_type_raw'])
    d['temp_num'] = r.u16()
    d['internal_regs_live'] = r.u16()
    return d


def _texwrite(r):
    # Stream order from reader 0xd8440. No real shader has one and GLSL ES cannot produce one, so the
    # meaning of these fields is only what the reader passes to USPTextureWriteCreate (0xd13a0).
    d = {'id': r.u32()}
    d['reg_pairs'] = [{'num': n, 'type_raw': t} for n, t in ((r.u32(), r.u32()) for _ in range(8))]
    d['id2'] = r.u32()
    d['channel_format_raw'] = r.u32()
    d['word_50'] = r.u32()
    d['inst_desc'] = r.u16()
    return d


def _const_load(r, is_reg):
    f = r.u16()
    d = {'format_raw': f, 'format': _enum(CONST_FMT, f)}
    wide = f == 5 or (is_reg and f == 6)
    if wide:
        d['src'] = None
        d['static_value'] = r.u32()
        d['src_shift'] = 0
    else:
        d['src'] = r.u16()
        d['static_value'] = None
        d['src_shift'] = r.u16() if f == 3 else 0
    d['dest'] = r.u16()
    d['dest_shift'] = r.u16()
    return d


def _progdesc(r):
    start = r.p
    d = {}
    d['shader_type_raw'] = r.u32()
    d['shader_type'] = _enum(SHADER_TYPE, d['shader_type_raw'])
    d['uf_flags'] = r.u32()
    d['uf_flags_names'] = decode_flags(d['uf_flags'], UF_FLAGS)
    d['compiler_flags'] = r.u32()      # never read by the USP or the GL driver: opaque
    d['flags'] = r.u32()
    d['flags_names'] = decode_flags(d['flags'], PD_FLAGS)
    d['target_device'] = r.u32()
    d['target_revision'] = r.u32()
    n_brn = r.u32()
    d['sa_flags'] = r.u32()
    d['sa_flags_names'] = decode_flags(d['sa_flags'], SA_FLAGS)
    d['mem_const_base_sa'] = r.u16()   # meaningful only with sa_flags MEM_CONST_BASE
    d['mem_const_base2_sa'] = r.u16()  # ... MEM_CONST_BASE2
    d['scratch_base_sa'] = r.u16()     # ... SCRATCH_BASE
    d['tex_state_first_sa'] = r.u16()  # ... TEX_STATE_FIRST_SA
    d['mem_tex_state_offset'] = r.u32()
    d['reg_const_first_sa'] = r.u16()
    d['reg_const_max_sa'] = r.u16()
    d['indexed_temp_base_sa'] = r.u16()  # ... INDEXED_TEMP_BASE
    d['pa_reserved'] = r.u16()
    d['pa_count'] = r.u16()
    d['temp_count'] = r.u16()
    d['temp_count2'] = r.u16()
    d['indexed_temp_size'] = r.u32()
    n_input = r.u16()
    n_reg = r.u16()
    n_mem = r.u32()
    n_tex = r.u16()
    d['non_aniso_tex_stages'] = r.u32()
    d['unknown_50'] = r.u32()
    d['scratch_size'] = r.u32()
    d['mem_base_adjust'] = r.i16()
    pst = r.u16()
    d['ps_result_type_raw'] = pst
    d['ps_result_num'] = r.u16()
    psf = r.u16()
    d['ps_result_fmt_raw'] = psf
    d['ps_result_reg_count'] = r.u16()
    d['ps_result_alt_temp_num'] = r.u16()
    d['ps_result_alt_pa_num'] = r.u16()
    d['ps_result_alt_output_num'] = r.u16()
    d['label_main_start'] = r.u16()
    d['label_sa_start'] = r.u16()
    d['label_sa_end'] = r.u16()
    d['label_phase0_end'] = r.u16()
    d['label_phase1_start'] = r.u16()
    d['label_split_phase1_start'] = r.u16()
    d['reg_const_sa_used'] = r.u16()
    d['vs_input_bits'] = r.u16()
    n_outmask = r.u16()
    n_texmap = r.u16()
    d['unknown_7c'] = r.u32()
    if r.p - start != 124:
        raise ParseError('prog-desc fixed part size')

    if d['shader_type_raw'] == 0:
        d['ps_result_type'] = _enum(REG_TYPE, pst)
        d['ps_result_fmt'] = _enum(REG_FMT, psf)
        d['ps_result_reg'] = reg_name(d['ps_result_type'], d['ps_result_num'])
    else:
        d['ps_result_type'] = d['ps_result_fmt'] = d['ps_result_reg'] = None

    d['brn_list'] = [r.u32() for _ in range(n_brn)]
    d['ps_inputs'] = []
    pa = 0
    for _ in range(n_input):
        f, tex, coord, ncomp, fmt, nreg = (r.u16() for _ in range(6))
        it = bool(f & 4)
        d['ps_inputs'].append({'flags': f, 'flags_names': decode_flags(f, PS_INPUT_FLAGS),
                               'kind': 'iterated' if it else 'pre_sampled',
                               'texture': None if it else tex, 'texture_raw': tex,
                               'coord_raw': coord, 'coord': _enum(ITER_TYPE, coord),
                               'num_comps': ncomp, 'format_raw': fmt,
                               'format': _enum(REG_FMT, fmt) if it else {1: 'F32', 2: 'F16'}.get(fmt, 'native'),
                               'reg_count': nreg, 'pa': pa})
        pa += nreg
    d['mem_const_loads'] = [_const_load(r, False) for _ in range(n_mem)]
    d['reg_const_loads'] = [_const_load(r, True) for _ in range(n_reg)]
    for c in d['reg_const_loads']:
        c['sa_reg'] = c['dest'] + d['reg_const_first_sa']
    d['tex_state_loads'] = [{'texture': r.u16(), 'chunk': r.u16(), 'dest': r.u16()} for _ in range(n_tex)]
    d['vs_input_mask'] = []
    if d['shader_type_raw'] == 1:
        d['vs_input_mask'] = [r.u32() for _ in range((d['vs_input_bits'] + 31) >> 5)]
    d['valid_output_bits'] = n_outmask
    d['valid_output_mask'] = [r.u32() for _ in range(n_outmask >> 5)]
    if n_outmask & 0x1f:
        d['valid_output_mask'].append(r.u32() & ((1 << (n_outmask & 0x1f)) - 1))
    d['tex_state_fixed_sa'] = [{'texture': r.u16(), 'sa': r.u16()} for _ in range(n_texmap)]
    return d


BLOCK_READERS = {1: _progdesc, 2: _hwcode, 3: _branch, 4: _label, 5: _sample, 6: _unpack, 7: _texwrite}


def parse_usp(b):
    """Parse one " PSU" pre-compiled shader. Raises ParseError unless the reader's own checks all hold."""
    r = R(b)
    magic = r.u32()
    if magic != 0x55535020:
        raise ParseError(f'bad USP magic {magic:#x}')
    version = r.u32()
    if version != 0x25:
        raise ParseError(f'unsupported USP version {version:#x}')
    size = r.u32()
    blocks = []
    progdesc = None
    hist = {}
    while True:
        at = r.p
        t = r.u32()
        name = BLOCK_NAMES.get(t)
        if name is None:
            raise ParseError(f'unknown USP block type {t} at {at:#x}')
        hist[name] = hist.get(name, 0) + 1
        if t == 8:
            blocks.append({'type': t, 'type_name': name, 'offset': at, 'size': 4})
            break
        if not blocks and t != 1:
            raise ParseError('first USP block is not PROGDESC')
        if t == 1 and progdesc is not None:
            raise ParseError('more than one PROGDESC block')
        body = BLOCK_READERS[t](r)
        if t == 1:
            progdesc = body
        blocks.append({'type': t, 'type_name': name, 'offset': at, 'size': r.p - at, **body})
    prog = 'main'
    for k in blocks:
        if k['type'] == 4 and k['label_id'] == progdesc['label_sa_start']:
            prog = 'sa_update'
        elif k['type'] == 4 and k['label_id'] == progdesc['label_sa_end']:
            prog = 'main'
        k['program'] = prog
    consumed = r.p - 12
    if consumed != size:
        raise ParseError(f'USP blocks consumed {consumed:#x} bytes, header declares {size:#x}')
    return {'magic': magic, 'version': version, 'size': size, 'consumed': consumed, 'total_len': r.p,
            'trailing_bytes': len(b) - r.p, 'progdesc': progdesc, 'blocks': blocks, 'block_histogram': hist}


# ------------------------------------------------------------------ container
def _sym(r):
    s = {'name': r.cstr()}
    s['builtin_id'] = r.u16()
    t = r.u8()
    s['type_raw'] = t
    s['type'] = SYM_TYPE.get(t, f'unknown({t})')
    q = r.u8()
    s['qualifier_raw'] = q
    s['qualifier'] = SYM_QUAL.get(q, f'unknown({q})')
    p = r.u8()
    s['precision_raw'] = p
    s['precision'] = SYM_PREC.get(p, f'unknown({p})')
    m = r.u8()
    s['modifier_raw'] = m
    s['modifier'] = SYM_MOD.get(m, f'unknown({m})')
    s['active_array_size'] = r.u16()
    s['declared_array_size'] = r.u16()
    c = r.u8()
    s['reg_class_raw'] = c
    s['reg_class'] = SYM_CLASS.get(c, f'unknown({c})')
    s['location'] = r.u16()
    s['alloc_comps'] = r.u8()
    s['comp_mask'] = r.u16()
    n = r.u16()
    s['members'] = [_sym(r) for _ in range(n)]
    return s


def symbol_slots(sym):
    """Every (element, component_offset, location) the symbol occupies, from the mapping rule in PSU.md.

    location = sym.location + element * sym.alloc_comps + bit, for each bit set in comp_mask.
    The location is a constant-array dword for uniforms, a PA register for attributes, 4*tc+comp for
    varyings, and the texture unit (element added) for samplers.
    """
    if sym['reg_class_raw'] == 0 or sym['members'] or sym['type_raw'] == 31:
        return []
    bits = [i for i in range(16) if sym['comp_mask'] >> i & 1]
    if sym['reg_class_raw'] == 2:
        bits, stride = [0], 1
    else:
        stride = sym['alloc_comps']
    return [(e, b, sym['location'] + e * stride + b) for e in range(max(1, sym['active_array_size'])) for b in bits]


def _leaves(syms):
    for s in syms:
        if s['members']:
            yield from _leaves(s['members'])
        else:
            yield s


def uniform_map(rev, which='usp'):
    """{uniform name: [{element, comp, const, loads: [...]}]}: where each uniform dword is loaded to.

    A load is {'bank': 'sa', 'reg', 'format', 'dest_shift', 'src_shift'} or {'bank': 'mem', 'offset', ...}.
    Only loads the compiler kept appear: an unused component has an empty list.
    """
    pd = rev[which]['progdesc']
    by = {}
    for c in pd['reg_const_loads']:
        if c['src'] is not None:
            by.setdefault(c['src'], []).append({'bank': 'sa', 'reg': c['sa_reg'], 'format': c['format'],
                                                'dest_shift': c['dest_shift'], 'src_shift': c['src_shift']})
    for c in pd['mem_const_loads']:
        if c['src'] is not None:
            by.setdefault(c['src'], []).append({'bank': 'mem', 'offset': c['dest'], 'format': c['format'],
                                                'dest_shift': c['dest_shift'], 'src_shift': c['src_shift']})
    out = {}
    for s in _leaves(rev['symbols']):
        if s['qualifier_raw'] != 3 or s['reg_class_raw'] != 1:
            continue
        out[s['name']] = [{'element': e, 'comp': b, 'const': loc, 'loads': by.get(loc, [])}
                          for e, b, loc in symbol_slots(s)]
    return out


def vs_output_reg(rev, tc):
    """First o-register of varying slot tc in a vertex shader: o0-3 hold gl_Position, then TCs in order."""
    return 4 + sum(rev['tc_dims'][:tc])


def parse(b):
    """Parse a whole .shd file into a dict. Raises ParseError on a structural failure; a hash mismatch only clears hash_ok."""
    r = R(b, big=True)
    o = {'file_size': len(b)}
    o['magic'] = r.u32()
    if o['magic'] != 0x38B4FA10:
        raise ParseError(f'bad container magic {o["magic"]:#x}')
    o['hash'] = r.u32()
    o['hash_ok'] = superfasthash(b[8:]) == o['hash']
    revs = []
    while r.p < len(b):
        rv = {'offset': r.p}
        rv['sw_version'] = r.u16()
        rv['sgx_core'] = r.u16()
        rv['sgx_revision'] = r.u16()
        rv['reserved'] = r.u16()
        rv['ddk_version'] = r.u32()
        rv['uniflex_rev'] = r.u32()
        rv['unipatch_rev'] = r.u32()
        size = r.u32()
        rv['size'] = size
        end = r.p + size
        if end > len(b):
            raise ParseError(f'revision at {rv["offset"]:#x} extends past end of file')
        q = R(b, r.p, end, big=True)
        rv['kind_raw'] = q.u32()
        rv['kind'] = {0: 'vertex', 1: 'fragment'}.get(rv['kind_raw'], f'unknown({rv["kind_raw"]})')
        rv['program_flags'] = q.u32()
        rv['program_flags_names'] = decode_flags(rv['program_flags'], PROGRAM_FLAGS)
        rv['reserved_28'] = q.u32()
        rv['varying_mask'] = q.u32()
        rv['tc_dims'] = list(q.raw(10))
        rv['tc_precisions'] = list(q.raw(10))
        n = q.u32()
        if not n:
            raise ParseError('no primary USP')
        rv['usp_offset'] = q.p
        rv['usp_len'] = n
        rv['usp'] = parse_usp(q.raw(n))
        if rv['usp']['trailing_bytes']:
            raise ParseError(f'{rv["usp"]["trailing_bytes"]} trailing bytes in primary USP')
        rv['usp_msaa'] = None
        rv['usp_msaa_offset'] = None
        rv['usp_msaa_len'] = 0
        if rv['kind_raw'] == 1:
            n2 = q.u32()
            rv['usp_msaa_len'] = n2
            if n2:
                rv['usp_msaa_offset'] = q.p
                rv['usp_msaa'] = parse_usp(q.raw(n2))
                if rv['usp_msaa']['trailing_bytes']:
                    raise ParseError('trailing bytes in MSAA USP')
        nf = q.u16()
        rv['constants_raw'] = [q.u32() for _ in range(nf)]
        rv['constants'] = [struct.unpack('>f', struct.pack('>I', w))[0] for w in rv['constants_raw']]
        ns = q.u16()
        rv['symbols'] = [_sym(q) for _ in range(ns)]
        if q.p != end:
            raise ParseError(f'revision consumed to {q.p:#x} but declares end {end:#x}')
        r.p = end
        revs.append(rv)
    if r.p != len(b):
        raise ParseError('trailing data')
    if not revs:
        raise ParseError('no revisions')
    o['revisions'] = revs
    # Convenience aliases: every real file has exactly one revision.
    first = revs[0]
    o['header'] = {k: first[k] for k in ('sw_version', 'sgx_core', 'sgx_revision', 'reserved', 'ddk_version',
                                         'uniflex_rev', 'unipatch_rev', 'size', 'kind', 'kind_raw', 'program_flags',
                                         'reserved_28', 'varying_mask', 'tc_dims', 'tc_precisions', 'usp_offset',
                                         'usp_len', 'usp_msaa_len')}
    o['progdesc'] = first['usp']['progdesc']
    o['blocks'] = first['usp']['blocks']
    o['symbols'] = first['symbols']
    o['constants'] = first['constants']
    return o


def _default(x):
    if isinstance(x, bytes):
        return x.hex()
    raise TypeError(type(x))


def _print_sym(s, out, ind='  '):
    arr = f'[{s["active_array_size"]}/{s["declared_array_size"]}]' if s['declared_array_size'] else ''
    out(f'{ind}{s["name"]}{arr}: {s["qualifier"]} {s["precision"]} {s["type"]}'
        f' mod={s["modifier"]} builtin={s["builtin_id"]} class={s["reg_class"]} location={s["location"]}'
        f' alloc={s["alloc_comps"]} mask={s["comp_mask"]:#x}')
    for m in s['members']:
        _print_sym(m, out, ind + '  ')


def _print_load(c, out):
    if c['src'] is None:
        what = f'static {c["static_value"]:#010x}'
    else:
        what = f'const[{c["src"]}]' + (f' >> {c["src_shift"]}' if c['src_shift'] else '')
    where = f'sa{c["sa_reg"]}' if 'sa_reg' in c else f'mem+{c["dest"]}'
    out(f'    {where:8} << {c["dest_shift"]:2} = {what} ({c["format"]})')


def _print_usp(name, u, out):
    pd = u['progdesc']
    out(f'{name}: version {u["version"]:#x}, declared size {u["size"]}, consumed {u["consumed"]}')
    out(f'  block histogram: {u["block_histogram"]}')
    out('  prog-desc:')
    skip = {'ps_inputs', 'mem_const_loads', 'reg_const_loads', 'tex_state_loads'}
    for k, v in pd.items():
        if k in skip or k.endswith('_raw'):
            continue
        out(f'    {k}: {v:#x}' if isinstance(v, int) and not isinstance(v, bool) else f'    {k}: {v}')
    out(f'  ps inputs ({len(pd["ps_inputs"])}):')
    for i in pd['ps_inputs']:
        tex = f' tex{i["texture"]}' if i['texture'] is not None else ''
        out(f'    pa{i["pa"]} ({i["reg_count"]} regs) {i["kind"]}{tex} {i["coord"]} comps={i["num_comps"]}'
            f' {i["format"]} {i["flags_names"]}')
    out(f'  reg-const loads ({len(pd["reg_const_loads"])}):')
    for c in pd['reg_const_loads']:
        _print_load(c, out)
    out(f'  mem-const loads ({len(pd["mem_const_loads"])}):')
    for c in pd['mem_const_loads']:
        _print_load(c, out)
    out(f'  tex-state loads: {pd["tex_state_loads"]}')
    out('  blocks:')
    for k in u['blocks']:
        head = f'    @{k["offset"]:#06x} {k["type_name"]} [{k["program"] if "program" in k else "-"}]'
        t = k['type']
        if t == 1:
            out(head)
        elif t == 2:
            out(f'{head} {k["count"]} insts, moe {_moe_str(k["moe"])}')
            for (a, b), f in zip(k['instructions'], k['inst_descs']):
                out(f'      {a:08x} {b:08x}  desc={f:#04x} {inst_desc_names(f)}')
        elif t == 3:
            dest = f'-> label {k["label_id"]}' if k['has_target'] else '(no target)'
            out(f'{head} {dest}: {k["instruction"][0]:08x} {k["instruction"][1]:08x}')
        elif t == 4:
            out(f'{head} {k["label_id"]}')
        elif t == 5:
            out(f'{head} id={k["sample_id"]} tex{k["texture"]} flags={k["flags_names"]} swizzle={k["swizzle_chans"]}'
                f' dest={reg_name(k["dest_type"], k["dest_num"])}'
                f' direct_dest={reg_name(k["direct_dest_type"], k["direct_dest_num"])}'
                f' temp={reg_name(k["temp_type"], k["temp_num"])} iregs={k["internal_regs_live"]:#x}'
                f' moe {_moe_str(k["moe"])}')
            if k['non_dependent']:
                out(f'      non-dependent: {k["coord"]} dim={k["tex_dim"]}'
                    f' src={reg_name(k["src_type"], k["src_num"])}')
            else:
                out(f'      base SMP: {k["base_smp"][0]:08x} {k["base_smp"][1]:08x}')
        elif t == 6:
            ds = ' '.join(f'{x["chan"]}={reg_name(x["reg_type"], x["reg_num"])}.{x["format"]}[{x["component"]}]'
                          for x in k['dests'] if x['used'])
            out(f'{head} id={k["sample_id"]} mask={k["dest_mask"]:#x} live={k["dest_live"]:#x} {ds}'
                f' direct_src={reg_name(k["direct_src_type"], k["direct_src_num"])}'
                f' base_src_temp={reg_name(k["base_src_temp_type"], k["base_src_temp_num"])}'
                f' temp={reg_name(k["temp_type"], k["temp_num"])}')
        elif t == 7:
            out(f'{head} {k}')
        else:
            out(head)


def _moe_str(m):
    ops = [f'{"+" + str(o["increment"]) if o["mode"] == "increment" else "swz" + hex(o["swizzle"])}@{o["base"]}'
           for o in m['operands']]
    return f'[{" ".join(ops)}] flags={m["flags"]:#x}'


def pretty(o, out=print):
    out(f'magic {o["magic"]:#010x} hash {o["hash"]:#010x} (ok={o["hash_ok"]}) file size {o["file_size"]}')
    for rv in o['revisions']:
        out(f'revision @{rv["offset"]:#x}: sw {rv["sw_version"]} core {rv["sgx_core"]:#x} rev {rv["sgx_revision"]:#x}'
            f' ddk {rv["ddk_version"]:#x} uniflex {rv["uniflex_rev"]} unipatch {rv["unipatch_rev"]:#x}'
            f' size {rv["size"]}')
        out(f'  kind {rv["kind"]} program_flags {rv["program_flags"]:#x} {rv["program_flags_names"]}'
            f' varying_mask {rv["varying_mask"]:#x}')
        out(f'  tc_dims {rv["tc_dims"]} tc_precisions {rv["tc_precisions"]}')
        out(f'  symbols ({len(rv["symbols"])}):')
        for s in rv['symbols']:
            _print_sym(s, out, '    ')
        um = uniform_map(rv)
        if um:
            out('  uniform map (primary USP):')
            for n, slots in um.items():
                for sl in slots:
                    out(f'    {n}[{sl["element"]}]+{sl["comp"]} = const[{sl["const"]}] -> {sl["loads"] or "not loaded"}')
        out(f'  constants ({len(rv["constants"])}): {rv["constants"]}')
        _print_usp('primary USP', rv['usp'], out)
        if rv['usp_msaa']:
            _print_usp('MSAA-translucent USP', rv['usp_msaa'], out)


def main():
    args = sys.argv[1:]
    as_json = '--json' in args
    args = [a for a in args if a != '--json']
    if len(args) != 1:
        sys.exit('usage: psu.py [--json] file.shd')
    with open(args[0], 'rb') as f:
        o = parse(f.read())
    if as_json:
        print(json.dumps(o, indent=1, default=_default))
    else:
        pretty(o)


if __name__ == '__main__':
    main()
