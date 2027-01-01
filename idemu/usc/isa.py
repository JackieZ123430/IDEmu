"""Instruction decoder for the shader core of the iDrive 5/6 GPU (PowerVR SGX544), for idemu/usc/decomp.py only.

Written for IDEmu from notes on the encoding (which bits mean what) and from probing how words decode. It covers the instructions that
compiled HMI shaders use and refuses everything else: `known` is False, and the translator then skips that shader.

decode(w0, w1) -> dict
    known, op, pairs (registers advance two by two), pred (None, 'p0', '!p0', ... 'Pn'), repeat, flags, wide, iformat
    dest   {bank, num, mask, fmt?, invert?, bytemask?, moe?} or None
    srcs   [{bank, num, swizzle?, comp?, neg?, abs?, fmt?, not?, index?}, ...]
    sels   [{sel, complement?}, ...]         colour operations
    test   {sign, zero, combine, chan?, pdest?, mask?}
    smp    {dim, kind, coord, lod?}          dependent texture reads
    coissue: the second operation of the same word
"""
import math
import struct

LANES = 'xyzw'


class Unknown(Exception):
    """A form this decoder does not cover."""


def field(w, hi, lo):
    return (w >> lo) & ((1 << (hi - lo + 1)) - 1)


def bit(w, n):
    return (w >> n) & 1


# ---------------------------------------------------------------- constants held by the hardware (bank `c`)
def _constants():
    """Entry -> two 32-bit words. Full-precision code reads them as two floats, half-precision code as four half floats. Entries not listed are refused."""
    pi, e, root2 = math.pi, math.e, 2 ** .5
    series = [1 / (math.factorial(n) * 2 ** n) for n in range(8)]       # terms of the exponential and trigonometric series in x/2
    full = {0: (0, 0), 1: (0, 1), 2: (1, 0), 3: (1, 1), 20: (e, 1 / e), 21: (root2, 1 / root2), 22: (pi, pi / 2), 23: (pi / 4, pi / 8), 24: (2 * pi, 4 * pi),
            25: (8 * pi, 0), 26: (2 ** -16, 2 ** -15), 27: (1 / 65535, 1 / 32767), 28: (series[7], series[6]), 29: (series[5], series[4]), 30: (series[3], series[2]), 31: (.5, 1)}
    half = {32: (0, 0, 0, 1), 34: (1, 1, 1, 1), 38: (2 ** 13, 2 ** 14, 2 ** 15, 0), 42: (2 ** -13, 2 ** -14, 0, 0), 43: (2.716796875, .36767578125, 0, 0), 44: (root2, 1 / root2, 0, 0),
            45: (pi, pi / 2, pi / 4, pi / 8), 46: (2 * pi, 4 * pi, 8 * pi, 0)}
    for n in range(8):                                                  # powers of two and their inverses
        full[4 + n] = (2 ** (2 * n + 1), 2 ** (2 * n + 2))
        full[12 + n] = (2 ** -(2 * n + 1), 2 ** -(2 * n + 2))
    for n in range(3):
        half[35 + n] = tuple(2 ** (4 * n + k) for k in (1, 2, 3, 4))
        half[39 + n] = tuple(2 ** -(4 * n + k) for k in (1, 2, 3, 4))
    t = {n: struct.unpack('<2I', struct.pack('<2f', *v)) for n, v in full.items()}
    t.update({n: struct.unpack('<2I', struct.pack('<4e', *v)) for n, v in half.items()})
    t.update({n: (0xffffffff, 0) for n in range(56, 60)})               # all bits set, for integer code
    return t


CONSTANTS = _constants()


def constant_word(n):
    if n not in CONSTANTS:
        raise Unknown('constant %d' % n)
    return CONSTANTS[n][0]


def hwconst_f32(n):
    constant_word(n)
    a, b = (struct.unpack('<f', struct.pack('<I', w))[0] for w in CONSTANTS[n])
    return [a, b, a, b]


def hwconst_f16(n):
    constant_word(n)
    return list(struct.unpack('<4e', struct.pack('<2I', *CONSTANTS[n])))


# ---------------------------------------------------------------- channel selections, as lists of four (or three) letters
CHANNELS = 'xyzw012h'


def literal_swizzle(code, n=4):
    """Three bits per channel, x lowest."""
    return ''.join(CHANNELS[field(code, 3 * k + 2, 3 * k)] for k in range(n))


def _names(text):
    return [None if x == '-' else x for x in text.split()]


SAME4 = 'xxxx yyyy zzzz wwww xyzw '
MAD_A = _names(SAME4 + 'yzxw xyww zwxy')
MAD_B = _names(SAME4 + 'xyyz yyww wyzw')
MAD_C = _names(SAME4 + 'xzww xxyz xyzz')
COMMON = _names(SAME4 + 'yzww xyzz xxyz xyxy xywz zxyw zwzw yzxz xxyy xzww xyz1')
SAME3 = 'xxx yyy zzz www xyz yzw xxy xyx yyx yyz zxy xzy '
# [vec4][high bit][index]
INTERNAL = [[_names(SAME3 + 'yzx zyx zzy xy1'), _names('xyy yxy xxz yxx xy0 x10 000 111 hhh 222 x00 - - - - -')],
            [COMMON, _names('yzxw zwxy xzwy yyww wyzw wzwz xyzx zzww xwzx yyyx yyyz xzyw xxxy zyxw yyzz zzzy')]]
DUAL = [[_names(SAME3 + '000 hhh 111 222'), _names('xyy yxy xxz yxx xy0 x10 xzy yzx zyx zzy xy1 - - - - -')],
        [_names(SAME4 + 'yzww xyzz xxyz xyxy xywz zxyw zwzw 0000 hhhh 1111 2222'), _names('yzxw zwxy xzwy yyww wyzw wzwz xyzx zzww xwzx yyyx yyyz zwzw yzxz xxyy xzww xyz1')]]


def pick(table, index):
    v = table[index]
    if v is None:
        raise Unknown('reserved swizzle')
    return v


# ---------------------------------------------------------------- operands
def register(bank, number, width, pairs=False, has_format=False):
    """One operand. `width`: bits of the number field. `pairs`: the field counts 64-bit units. `has_format`: bit 6 says c10 instead of a register number."""
    if bank in ('special', 'imm', 'indexed'):
        if bank == 'imm':
            return {'bank': '#', 'num': number}
        if bank == 'indexed':
            raise Unknown('indexed register')
        return {'bank': 'g', 'num': number & 63} if width > 6 and number & 64 else {'bank': 'c', 'num': number & 63}
    r = {}
    if has_format:
        if number & 64:
            r['fmt'] = 'c10'
        number &= 63
        width = 6
    top = (1 << width) - 4
    if bank == 'r' and number >= top:                 # the last four temporaries are the internal registers
        return dict(r, bank='i', num=number - top)
    return dict(r, bank=bank, num=number * 2 if pairs else number)


PLAIN = ('r', 'o', 'pa', 'sa')
EXTENDED = ('indexed', 'special', 'imm', 'indexed')


def dest_bank(w1, extended=True):
    n = field(w1, 1, 0)
    if extended and bit(w1, 19):
        if n:
            raise Unknown('destination bank')
        return 'sa'
    if n == 3:
        raise Unknown('indexed destination')
    return ('r', 'o', 'pa')[n]


def bank0(w1, ext_bit=None):
    e = ext_bit is not None and bit(w1, ext_bit)
    return (('r', 'pa'), ('o', 'sa'))[e][bit(w1, 2)]


def bank1(w0, w1):
    return (EXTENDED if bit(w1, 17) else PLAIN)[field(w0, 31, 30)]


def bank2(w0, w1):
    return (EXTENDED if bit(w1, 16) else PLAIN)[field(w0, 29, 28)]


def mods(r, neg=0, absolute=0):
    if neg:
        r['neg'] = True
    if absolute:
        r['abs'] = True
    return r


def mask_text(m):
    return ''.join(c for k, c in enumerate(LANES) if m >> k & 1)


def vector_mask(m, bank, half):
    """Internal registers keep the four lanes. Elsewhere a vector write covers 64 bits: two full lanes, or four halves enabled in pairs by mask bits 0 and 2."""
    if bank == 'i':
        return m
    if not half:
        return m & 3
    return (m & 1) * 3 | (m >> 2 & 1) * 12


PRED = (None, 'p0', 'p1', 'p2', 'p3', '!p0', '!p1', 'Pn')
PRED_VECTOR = (None, 'p0', 'p1', 'p2', '!p0', '!p1', '!p2', 'Pn')
PRED_SHORT = (None, 'p0', '!p0', 'Pn')
PRED_COLOUR = (None, 'p0', 'p1', '!p0')


# ---------------------------------------------------------------- instruction groups
def multiply_add(w0, w1):
    half = bit(w1, 26)
    dest = register(dest_bank(w1), field(w0, 27, 22), 6, True)
    dest['mask'] = mask_text(vector_mask(field(w1, 10, 7), dest['bank'], half))
    a = mods(register(bank0(w1), field(w0, 17, 12), 6, True), 0, bit(w1, 18))
    b = mods(register(bank1(w0, w1), field(w0, 11, 6), 6, True), bit(w1, 5), bit(w1, 6))
    c = mods(register(bank2(w0, w1), field(w0, 5, 0), 6, True), bit(w1, 3), bit(w1, 4))
    a['swizzle'] = MAD_A[field(w0, 19, 18) | bit(w1, 21) << 2]
    b['swizzle'] = MAD_B[field(w0, 21, 20) | bit(w1, 12) << 2]
    c['swizzle'] = MAD_C[field(w1, 15, 13)]
    return {'op': 'vf16mad' if half else 'vmad', 'pairs': True, 'pred': PRED_SHORT[field(w1, 25, 24)], 'dest': dest, 'srcs': [a, b, c]}


def two_sources(w0, w1):
    half = w1 >> 27 == 2
    name = ('mul', 'add', 'frc', 'dsx', 'dsy', 'min', 'max', 'dp')[field(w0, 14, 12)]
    dest = register(dest_bank(w1), field(w0, 27, 22), 6, True)
    dest['mask'] = mask_text(field(w1, 10, 7))
    a = mods(register(bank1(w0, w1), field(w0, 11, 6), 6, True), bit(w1, 5), bit(w1, 6))
    b = mods(register(bank2(w0, w1), field(w0, 5, 0), 6, True), 0, bit(w1, 4))
    a['swizzle'] = literal_swizzle(field(w0, 21, 15) | field(w1, 3, 2) << 7 | bit(w1, 18) << 9 | field(w1, 22, 21) << 10)
    b['swizzle'] = COMMON[field(w1, 15, 12)]
    return {'op': ('vf16' if half else 'v') + name, 'pairs': True, 'pred': PRED_VECTOR[field(w1, 26, 24)], 'dest': dest, 'srcs': [a, b]}


def internal_sources(w0, w1):
    kind = field(w1, 21, 20)
    mad, four = kind >> 1, kind & 1
    dest = register(dest_bank(w1), field(w0, 27, 22), 6, True)
    dest['mask'] = mask_text(field(w1, 10, 7))
    a = mods(register(bank1(w0, w1), field(w0, 5, 0), 6, True), bit(w1, 6), bit(w1, 5))
    b = mods({'bank': 'i', 'num': field(w0, 29, 28)}, 0, bit(w1, 14))
    b['swizzle'] = pick(INTERNAL[four][bit(w1, 2) if mad else 0], field(w0, 21, 18))
    srcs = [a, b]
    if mad:
        a['swizzle'] = pick(INTERNAL[four][bit(w0, 10)], field(w0, 9, 6))
        c = mods({'bank': 'i', 'num': field(w0, 13, 12)}, bit(w1, 4), bit(w1, 3))
        c['swizzle'] = pick(INTERNAL[four][bit(w1, 22)], field(w0, 17, 14))
        srcs.append(c)
    else:
        if bit(w1, 22):
            raise Unknown('clip plane')
        a['swizzle'] = literal_swizzle(field(w0, 17, 6), 3 + four)
    return {'op': ('vmad' if mad else 'vdp') + '34'[four], 'pairs': True, 'pred': PRED_VECTOR[field(w1, 26, 24)], 'repeat': field(w1, 13, 12) + 1,
            'dest': dest, 'srcs': srcs}


VECTOR_OPS = (('vmad', 3), ('vdp', 2), ('vssq', 1), ('vmul', 2), ('vadd', 2), ('vmov', 1), ('frsq', 1), ('frcp', 1))
SCALAR_OPS = (('fmad', 3), ('fadd', 2), ('fmul', 2), ('fsubflr', 2), ('fexp', 1), ('flog', 1))


def source_slots(n1, n2, layout):
    """Which of the slots 0, 1, 2 (internal registers) and 3 (the one register-file operand) each half reads."""
    if n1 == 3:                                        # slot `layout` gives its place to slot 3 and moves to the second half
        first = [0, 1, 2]
        spare = 3
        if layout < 3:
            first[layout], spare = 3, layout
        second = [spare]
    elif n1 == 2:
        if layout == 3:
            raise Unknown('source layout')
        first, second = (([3, 1], [0, 2]), ([0, 3], [1, 2]), ([0, 1], [2, 3] if n2 == 2 else [3]))[layout]
    elif layout == 0:
        first, second = [3], [0, 1, 2]
    elif n2 == 1:
        first, second = [layout - 1], [3]
    else:
        first, second = (([0], [3, 1, 2]), ([1], [0, 3, 2]), ([2], [1, 3] if n2 == 2 else [0, 3, 1]))[layout - 1]
    if n2 > len(second):
        raise Unknown('source layout')
    return first, second[:n2]


def dual_issue(w0, w1):
    four = w1 >> 27 == 5
    op1 = field(w1, 14, 12)
    if bit(w1, 22) and not four:
        if op1 >= len(SCALAR_OPS):
            raise Unknown('dual issue, first operation')
        name1, n1 = SCALAR_OPS[op1]
    else:
        name1, n1 = VECTOR_OPS[op1]
    op2 = field(w0, 20, 18)
    table = SCALAR_OPS if bit(w1, 11) else VECTOR_OPS
    if op2 >= len(table) or table is VECTOR_OPS and op2 == 0:
        raise Unknown('dual issue, second operation')
    name2, n2 = table[op2]
    layout = source_slots(n1, n2, field(w0, 17, 16))

    swizzles = DUAL[four]
    single = n1 == 1                                   # then two bits of slot 2 serve slot 3
    chosen = {0: lambda: swizzles[0][field(w1, 9, 6)], 1: lambda: pick(swizzles[bit(w1, 20)], field(w1, 5, 2)), 2: lambda: LANES[:3 + four],
              3: lambda: pick(swizzles[single and bit(w0, 15)], field(w1, 19, 16))}

    def source(slot, scalar):
        if slot == 3:
            bank = PLAIN[field(w0, 31, 30)]
            r = mods(register(bank, field(w0, 6, 0), 7, not scalar), bit(w1, 15), single and bit(w0, 14))
        else:
            n = 2 if slot == 2 and single else field(w0, 11 + 2 * slot, 10 + 2 * slot)
            r = mods({'bank': 'i', 'num': n}, slot == 1 and bit(w1, 26))
        s = chosen[slot]()
        if scalar:
            if s[0] not in LANES:
                raise Unknown('literal in a scalar source')
            r['comp'] = LANES.index(s[0])
        else:
            r['swizzle'] = s
        return r

    wide = bool(bit(w1, 21))

    def half(name, slots, to_file):
        scalar = name[0] == 'f'
        if to_file:
            single_lane = scalar or name == 'vdp' or name == 'vssq'
            d = register(dest_bank(w1, False), field(w0, 27, 21), 7, not single_lane)
            lanes = 3 + four if d['bank'] == 'i' else (1 if single_lane else 2) << wide
            d['mask'] = LANES[:lanes]
        else:
            d = {'bank': 'i', 'num': field(w0, 29, 28), 'mask': mask_text(field(w0, 9, 7) | (bit(w1, 22) << 3 if four else 0))}
        return {'op': name if scalar else name + '34'[four], 'pairs': not scalar, 'pred': None, 'repeat': 1, 'flags': [], 'wide': wide,
                'dest': d, 'srcs': [source(s, scalar) for s in slots]}

    first = half(name1, layout[0], bool(bit(w1, 10)))
    first.update(pred=PRED_SHORT[field(w1, 25, 24)], coissue=half(name2, layout[1], not bit(w1, 10)))
    return first


NUMBER_FORMAT = (None, 'f16', 'c10')


def reciprocal_family(w0, w1):
    df, sf = field(w1, 22, 21), field(w1, 8, 7)
    if 3 in (df, sf):
        raise Unknown('format')
    dest = register(dest_bank(w1), field(w0, 27, 21), 7, True)
    src = mods(register(bank1(w0, w1), field(w0, 13, 7), 7, True), bit(w1, 5), bit(w1, 6))
    src['comp'] = field(w1, 4, 3)
    for r, f in ((dest, df), (src, sf)):
        if f:
            r['fmt'] = NUMBER_FORMAT[f]
    m = field(w0, 3, 0)
    dest['mask'] = mask_text(m if df else vector_mask(m, dest['bank'], False))
    return {'op': ('vrcp', 'vrsq', 'vlog', 'vexp')[field(w1, 10, 9)], 'pairs': True, 'pred': PRED[field(w1, 26, 24)], 'repeat': field(w1, 15, 12) + 1,
            'dest': dest, 'srcs': [src]}


SIGN = ('t', 'n', 'p')                                  # t: always true
ZERO = ('t', 'z', 'nz')


def move(w0, w1):
    kind, f = field(w1, 15, 14), field(w1, 10, 8)
    if kind == 3 or f > 5:
        raise Unknown('move')
    if kind and bit(w1, 21):
        raise Unknown('byte test')
    fmt = ('i8', 'i16', 'i32', 'c10', 'f16', 'f32')[f]
    vector = f > 2                                     # the integer formats address single registers
    dest = register(dest_bank(w1), field(w0, 23, 18), 6, vector)
    m = field(w0, 27, 24)
    dest['mask'] = mask_text(vector_mask(m, dest['bank'], f == 4) if f > 3 else m)
    sw = COMMON[field(w1, 6, 3)]
    a = register(bank1(w0, w1), field(w0, 11, 6), 6, vector)
    d = {'op': ('vmov', 'vmovc', 'vmovcu8')[kind], 'pairs': True, 'pred': PRED[field(w1, 26, 24)], 'repeat': field(w1, 13, 12) + 1, 'iformat': fmt, 'dest': dest}
    if kind == 0:
        a['swizzle'] = sw
        d['srcs'] = [a]
        return d
    b = register(bank2(w0, w1), field(w0, 5, 0), 6, vector)
    b['swizzle'] = sw                                  # one selection, applied to both values by the translator
    d['srcs'] = [register(bank0(w1), field(w0, 17, 12), 6, vector), a, b]
    sign, zero, combine = ((None, 'z', 'and'), (None, 'nz', 'and'), ('n', 'nz', 'and'), ('n', 'z', 'or'))[bit(w1, 22) << 1 | bit(w1, 7)]
    d['test'] = {'sign': sign or 't', 'zero': zero, 'combine': combine, 'chan': 'c0'}
    return d


PACK_FORMATS = ('u8', 's8', 'o8', 'u16', 's16', 'f16', 'f32', 'c10')


def pack(w0, w1):
    df, sf = PACK_FORMATS[field(w1, 8, 6)], PACK_FORMATS[field(w1, 11, 9)]
    floats = ('f16', 'f32', 'c10')
    if df == 'c10' and sf not in floats or sf == 'c10' and df not in floats or 'o8' in (df, sf) or 's8' in (df, sf):
        raise Unknown('pack formats')
    m = field(w1, 5, 2)
    dest = register(dest_bank(w1), field(w0, 27, 21), 7)
    dest['mask'] = mask_text(m)
    paired = sf in ('f32', 'f16', 'c10')
    a = register(bank1(w0, w1), field(w0, 13, 8) if paired else field(w0, 13, 7), 6 if paired else 7, paired)
    srcs = [a]
    c0 = field(w0, 1, 0)
    if sf == 'f32':
        srcs.append(register(bank2(w0, w1), field(w0, 6, 1), 6, True))
        c0 = bit(w0, 0) | bit(w0, 7) << 1
    sel = [c0, field(w0, 17, 16), field(w0, 15, 14), field(w0, 20, 19)]
    d = {'op': 'vpck' + df + sf, 'pairs': True, 'pred': PRED[field(w1, 26, 24)], 'repeat': field(w1, 15, 12) + 1, 'flags': ['scale'] if bit(w0, 18) else [],
         'dest': dest, 'srcs': srcs}
    wide_source = sf in ('f16', 'f32')
    colour = bit(w0, 18) and (df == 'u8' and wide_source or sf == 'u8' and df in ('f16', 'f32'))
    if colour or df in ('f16', 'f32') and (wide_source or sf == 'c10') or df == 'c10' and wide_source:
        order = sel                                    # one selection per destination channel
    else:                                              # selections are used up by the enabled channels, in order
        if m == 15 and df[1:] == '8':
            sel = sel[:2] * 2
        left = iter(sel)
        order = [next(left) if m >> k & 1 else 0 for k in range(4)]
    srcs[-1]['swizzle'] = ''.join(LANES[k] for k in order)
    return d


def test_fields(w1):
    s, z = field(w1, 11, 10), field(w1, 9, 8)
    if 3 in (s, z):
        raise Unknown('test')
    return {'sign': SIGN[s], 'zero': ZERO[z], 'combine': 'and' if bit(w1, 7) else 'or'}


def tested(w0, w1):
    """An operation whose result only feeds a comparison: into a predicate (group 9) or into a mask register (group 15)."""
    to_mask = w1 >> 27 == 15
    t = test_fields(w1)
    if to_mask:
        if field(w1, 5, 4) not in (0, 2):
            raise Unknown('test mask')
        t['mask'] = 'num' if bit(w1, 5) else 'byte'
    else:
        t['pdest'] = field(w1, 3, 2)
        c = field(w1, 6, 4)
        if c > 3:
            raise Unknown('test channel')
        t['chan'] = 'c%d' % c
    cls, op = field(w0, 19, 18), field(w0, 17, 14)
    b1, b2 = bank1(w0, w1), bank2(w0, w1)
    if cls == 0:
        names = {2: 'add', 9: 'min', 10: 'max', 13: 'mul', 14: 'sub'}
        if op not in names:
            raise Unknown('tested operation')
        name = ('v' if bit(w1, 15) else 'vf16') + names[op]
        a = mods(register(b1, field(w0, 13, 7), 7, True), bit(w1, 18))
        b = register(b2, field(w0, 6, 0), 7, True)
        a['swizzle'] = LANES
        b['swizzle'] = 'xxxx' if bit(w1, 14) else LANES
    elif cls == 2 and op in (7, 8):
        name = 'fpadd8' if op == 7 else 'fpsub8'
        if to_mask or bit(w0, 20):
            raise Unknown('tested colour with a destination')
        a, b = (register(k, n, 7, False, bit(w1, 18)) for k, n in ((b1, field(w0, 13, 7)), (b2, field(w0, 6, 0))))
    else:
        raise Unknown('tested operation')
    if bit(w0, 20):
        dest = register(dest_bank(w1), field(w0, 27, 21), 7, cls == 0)
        dest['mask'] = 'x'
    elif to_mask:
        raise Unknown('mask without destination')
    else:
        dest = {'bank': 'c', 'num': 0, 'invert': True, 'mask': 'x'}
    return {'op': name, 'pairs': cls == 0, 'pred': PRED[field(w1, 26, 24)], 'repeat': field(w1, 13, 12) + 1, 'dest': dest, 'srcs': [a, b], 'test': t}


def bitwise(w0, w1):
    g = w1 >> 27
    if g == 11 and bit(w1, 3):
        raise Unknown('bitwise')
    name = 'xor' if g == 11 else ('and', 'or')[bit(w1, 3)]
    dest = register(dest_bank(w1), field(w0, 27, 21), 7)
    dest['mask'] = 'x'
    a = register(bank1(w0, w1), field(w0, 13, 7), 7)
    b2 = bank2(w0, w1)
    if b2 == 'imm':
        v = field(w0, 6, 0) | field(w0, 20, 14) << 7 | field(w1, 5, 4) << 14
        r = field(w1, 10, 6)
        b = {'bank': '#', 'num': (v << r | v >> (32 - r)) & 0xffffffff}
    else:
        b = register(b2, field(w0, 6, 0), 7)
    if bit(w1, 11):
        b['not'] = True
    return {'op': name, 'pairs': False, 'pred': PRED[field(w1, 26, 24)], 'repeat': field(w1, 15, 12) + 1, 'dest': dest, 'srcs': [a, b]}


BLEND = ('add', 'sub', 'min', 'max')
# what a colour is multiplied by; each instruction numbers the choices its own way. None: reserved or not covered
SELECT_BLEND = ('zero', 's1', 's2', 's1a', 's2a', None, None, None)
SELECT_ALPHA = ('zero', 's1a', 's2a', None)
SELECT_MASKED = ('zero', None, 's1', 's1a', None, None, 's2', 's2a')
SELECT_THREE = ('zero', None, 's1', 's1a', 's0', 's0a', 's2', 's2a')


def selector(names, n, complement=0):
    if names[n] is None:
        raise Unknown('colour selector')
    return {'sel': names[n], 'complement': True} if complement else {'sel': names[n]}


def colour_operands(w0, w1):
    dest = register(dest_bank(w1), field(w0, 27, 21), 7, False, True)
    return dest, register(bank1(w0, w1), field(w0, 13, 7), 7, False, True), register(bank2(w0, w1), field(w0, 6, 0), 7, False, True)


def blend_masked(w0, w1):
    dest, a, b = colour_operands(w0, w1)
    m = field(w1, 14, 11)
    dest.update(mask='x', bytemask=m >> 1 | (m & 1) << 3)
    return {'op': 'sop2wm', 'pairs': False, 'pred': PRED_COLOUR[field(w1, 26, 25)], 'dest': dest, 'srcs': [a, b],
            'sels': [selector(SELECT_MASKED, field(w1, 8, 6), bit(w1, 24)), selector(SELECT_MASKED, field(w1, 5, 3), bit(w1, 15)), {'sel': BLEND[field(w1, 21, 20)]}, {'sel': BLEND[field(w1, 10, 9)]}]}


def blend(w0, w1):
    dest, a, b = colour_operands(w0, w1)
    if bit(w0, 20) or field(w0, 15, 14):
        raise Unknown('blend modifier')
    dest['mask'] = 'x'
    return {'op': 'sop2', 'pairs': False, 'repeat': field(w1, 14, 12) + 1, 'pred': PRED_COLOUR[field(w1, 26, 25)], 'dest': dest, 'srcs': [a, b],
            'sels': [selector(SELECT_BLEND, field(w1, 8, 6), bit(w1, 24)), selector(SELECT_BLEND, field(w1, 5, 3), bit(w1, 15)), {'sel': BLEND[field(w0, 19, 18)]}],
            'coissue': {'op': 'asop2', 'sels': [selector(SELECT_ALPHA, field(w1, 21, 20), bit(w1, 11)), selector(SELECT_ALPHA, field(w1, 10, 9), bit(w1, 2)), {'sel': BLEND[field(w0, 17, 16)]}]}}


def three_colours(w0, w1):
    dest, b, c = colour_operands(w0, w1)
    dest['mask'] = 'x'
    d = {'pairs': False, 'pred': PRED_COLOUR[field(w1, 26, 25)], 'dest': dest, 'srcs': [register(bank0(w1), field(w0, 20, 14), 7, False, True), b, c]}
    if field(w1, 11, 10) and not bit(w1, 21) or bit(w1, 10):
        raise Unknown('alpha operation')
    one, two = field(w1, 8, 6), field(w1, 5, 3)
    not_one, not_two = bit(w1, 24), bit(w1, 15)
    alpha_op = {'sel': BLEND[bit(w1, 9)]}
    if bit(w1, 21):                                    # mix of two colours by a third
        d.update(op='lrp1', sels=[selector(('zero', 's1'), bit(w1, 13), bit(w1, 20)), selector(('zero', 's2'), bit(w1, 12), bit(w1, 14)), {'sel': ('s0', 's0a')[bit(w1, 11)]}])
        first = selector(SELECT_THREE, one, not_one)
    else:
        d.update(op='sop3', sels=[selector(SELECT_THREE, one, not_one), selector(SELECT_THREE, two, not_two), {'sel': BLEND[bit(w1, 20)]}])
        first = selector(('zero', 's0a', 's1a', 's2a'), field(w1, 13, 12), bit(w1, 14))
    d['coissue'] = {'op': 'asop', 'sels': [first, selector(SELECT_THREE, two, not_two), alpha_op]}
    return d


def sample(w0, w1):
    dim, kind = field(w1, 11, 10) + 1, field(w1, 9, 8)
    if dim == 4 or kind == 3 or field(w1, 4, 3) == 3 or field(w1, 15, 12):
        raise Unknown('sample')
    coord = register(bank0(w1, 18), field(w0, 20, 14), 7, True)
    f = NUMBER_FORMAT[field(w1, 4, 3)]
    if f:
        coord['fmt'] = f
    smp = {'dim': dim, 'kind': ('plain', 'bias', 'replace')[kind], 'coord': coord}
    if kind:
        smp['lod'] = register(bank2(w0, w1), field(w0, 6, 0), 7, True)
    return {'op': 'smp%dd' % dim, 'pairs': False, 'pred': PRED[field(w1, 26, 24)], 'dest': None, 'srcs': [], 'smp': smp}


def control(w0, w1):
    major, minor, p = field(w1, 21, 20), field(w1, 26, 24), PRED[field(w1, 26, 24)]
    if bit(w1, 22):
        raise Unknown('control')
    d = {'pairs': False, 'pred': None, 'dest': None, 'srcs': []}
    if major == 0:
        op = {0: 'ba', 1: 'br', 2: 'lapc', 5: 'nop'}.get(field(w1, 8, 6))
        if not op or field(w1, 19, 11):
            raise Unknown('flow control')
        return dict(d, op=op, pred=p if op in ('ba', 'br', 'lapc') else None, flags=['savelink'] if bit(w1, 9) and op in ('ba', 'br') else [])
    if major == 1:
        if minor == 2:                                 # how far each operand moves per repeat: destination, then the three sources
            step = [field(w0, 31 - 8 * k, 24 - 8 * k) for k in range(4)]
            return dict(d, op='smlsi', steps=[('swz', [field(v, 2 * j + 1, 2 * j) for j in range(4)]) if bit(w1, 3 - k) else ('inc', v - 256 if v > 127 else v)
                                             for k, v in enumerate(step)])
        if minor == 3:
            return dict(d, op='smbo', bases=[field(w1, 15, 4), field(w1, 3, 0) << 8 | field(w0, 31, 24), field(w0, 23, 12), field(w0, 11, 0)])
        if minor == 5:
            return dict(d, op='setfc')
    if major == 2:
        if minor in (0, 1):
            return dict(d, op=('idf', 'wdf')[minor])
        if minor == 4:
            dest = register(dest_bank(w1), field(w0, 27, 21), 7)
            dest['mask'] = 'x'
            return dict(d, op='limm', pred=PRED[field(w1, 11, 9)], dest=dest, srcs=[{'bank': '#', 'num': field(w0, 20, 0) | field(w1, 8, 4) << 21 | field(w1, 17, 12) << 26}])
    raise Unknown('control')


GROUPS = {0: multiply_add, 1: two_sources, 2: two_sources, 3: internal_sources, 4: dual_issue, 5: dual_issue, 6: reciprocal_family, 7: move, 8: pack, 9: tested, 15: tested,
          10: bitwise, 11: bitwise, 16: blend, 17: three_colours, 18: blend_masked, 28: sample, 31: control}


def decode(w0, w1):
    try:
        g = GROUPS.get(w1 >> 27)
        if g is None:
            raise Unknown('instruction group %d' % (w1 >> 27))
        d = g(w0, w1)
    except Unknown as e:
        return {'known': False, 'why': str(e)}
    d.setdefault('repeat', 1)
    d.setdefault('flags', [])
    d['known'] = True
    return d
