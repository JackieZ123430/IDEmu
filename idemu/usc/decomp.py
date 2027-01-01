#!/usr/bin/env python3
"""decomp.py: PowerVR SGX binary shader (.shd) -> GLSL 1.20, by translating the real USSE code.

Instructions are decoded by isa.py. GLSL 1.20 has no bit
operations, so a 32-bit register is modelled as up to four float cells:
    F32        cell 0
    F16        cells 0, 2 (the two halves)
    U8, C10    cells 0..3 (the channels; U8 and C10 values are kept normalised, 1.0 = 255)
A cell holds the numeric value in the format it was written in, which is enough as long as code reads a register in the
format it wrote it, as compiled code does. Exceptions are counted in Gen.warn so a shader can be flagged.

    decompile(bytes) -> (glsl, generator, program)      used by idemu/shaders.py
"""
import math
import os
import struct
import sys

from . import isa, psu
from .isa import decode, hwconst_f16, hwconst_f32

RESERVED = {"active", "common", "partition", "filter", "input", "output", "half", "fixed", "sample", "texture", "class", "union",
            "enum", "template", "this", "default", "public", "static", "extern", "external", "long", "short", "double", "using",
            "flat", "smooth", "superp", "cast", "namespace", "interface", "goto", "noise", "packed", "volatile", "inline", "noinline"}
GLTYPE = {'samplerExternalOES': 'sampler2D'}
SPECIAL = {'0': 0.0, '1': 1.0, '2': 2.0, 'h': 0.5}


class Unsupported(Exception):
    pass


def gname(n):
    return n + '_' if n in RESERVED else n


def lit(v):
    if v != v:
        return '0.0'
    if v == float('inf'):
        return '1e30'
    if v == float('-inf'):
        return '(-1e30)'
    s = '%.9g' % v
    if 'e' not in s and '.' not in s:
        s += '.0'
    return '(%s)' % s if v < 0 else s


def fnv1a(b):
    h = 0x811c9dc5
    for c in b:
        h = ((h ^ c) * 0x01000193) & 0xffffffff
    return h


def raw_view(w, fmt, k):
    """Lane k of raw register data (w holds at least the lane's register, c10 two registers) in the given format."""
    if fmt == 'f32':
        return struct.unpack('<f', struct.pack('<I', w & 0xffffffff))[0]
    if fmt in ('f16',):
        return struct.unpack('<e', struct.pack('<H', (w >> (16 * (k & 1))) & 0xffff))[0]
    if fmt in ('u16', 's16'):
        v = (w >> (16 * (k & 1))) & 0xffff
        return float(v - 65536 if fmt == 's16' and v & 0x8000 else v)
    if fmt == 'u8':
        return ((w >> (8 * k)) & 255) / 255.0
    if fmt == 'c10':
        v = (w >> (10 * k)) & 1023
        return (v - 1024 if v & 512 else v) / 255.0
    raise Unsupported('raw ' + fmt)


def test_expr(t, v):
    sg = {'t': None, 'n': '%s<0.0' % v, 'p': '%s>0.0' % v}[t['sign']]
    z = {'t': None, 'z': '%s==0.0' % v, 'nz': '%s!=0.0' % v}[t['zero']]
    if t['combine'] == 'and':
        parts = [x for x in (sg, z) if x]
        return '(' + '&&'.join(parts) + ')' if parts else 'true'
    if sg is None or z is None:
        return 'true'
    return '(%s||%s)' % (sg, z)


class Gen:
    def __init__(s, P):
        s.P = P
        s.pd = [b for b in P['blocks'] if b['type_name'] == 'PROGDESC'][0]
        s.vs = s.pd['shader_type'] == 'VS'
        s.cells = {}       # (bank,n,sub) -> first-write format
        s.raw = {}         # (bank,n) -> known raw 32-bit value
        s.tags = {}        # (bank,n) -> 'f32' | 'f16' | 'u8' ...: last format written
        s.body = []
        s.warn = []
        s.sa_mode = False
        s.nt = 0
        s.preds = set()
        s.inc = [('inc', 1)] * 4
        s.base = [0] * 4
        s.samples = {}
        s.mism = {}

    # ---- symbol helpers
    def expr(s, y, e, b):
        n = gname(y['name'])
        arr = y['active_array_size'] > 1 or y.get('array_size', 0) > 1
        t = y['type']
        base = '%s[%d]' % (n, e) if arr else n
        if t in ('float', 'int', 'bool'):
            x = base
        elif t in ('mat2', 'mat3', 'mat4'):
            st = 2 if t == 'mat2' else 4
            x = '%s[%d][%d]' % (base, b // st, b % st)
        else:
            x = base + '.' + 'xyzw'[b]
        if t.startswith('i') or t == 'int':
            return 'float(%s)' % x
        if t.startswith('b'):
            return '(%s?1.0:0.0)' % x
        return x

    # ---- register file
    def bankname(s, b):
        return 'sa' if (s.sa_mode and b == 'pa') else b

    def cell(s, b, n, sub):
        if b not in ('r', 'pa', 'sa', 'o', 'i', 'g'):
            raise Unsupported('bank ' + b)
        s.cells.setdefault((b, n, sub), 1)
        return 'R%s%d_%d' % (b, n, sub)

    def lane_regs(s, b, n, fmt, k):
        if fmt == 'f32':
            return n + k, 0
        if fmt in ('f16', 'u16', 's16'):
            return n + k // 2, (k & 1) * 2
        if fmt in ('u8', 's8', 'o8', 'c10'):
            return n, k
        raise Unsupported('fmt ' + str(fmt))

    def tagclass(s, fmt):
        return {'f32': 'f32', 'f16': 'h', 'u16': 'h', 's16': 'h', 'u8': 'b', 's8': 'b', 'o8': 'b', 'c10': 'b'}[fmt]

    def read_lane(s, x, fmt, k, num=None):
        b0 = x['bank']
        n = x['num'] if num is None else num
        if 'index' in x:
            raise Unsupported('indexed operand')
        if b0 == 'i':
            return s.cell('i', n, k)
        if b0 == 'c':
            if fmt in ('u8', 'c10', 's8', 'o8'):
                w = isa.CONSTANTS[n]
                return lit(raw_view(w[0] | (w[1] << 32), 'c10' if fmt == 'c10' else 'u8', k))
            v = hwconst_f16(n) if fmt in ('f16', 'u16', 's16') else hwconst_f32(n)
            return lit(v[k])
        if b0 == '#':
            return '0.0'
        b = s.bankname(b0)
        rn, sub = s.lane_regs(b, n, fmt, k)
        if (b, rn) in s.raw:
            w = s.raw[(b, rn)]
            if fmt == 'c10':
                w |= s.raw.get((b, rn + 1), 0) << 32
            return lit(raw_view(w, fmt, k))
        t = s.tags.get((b, rn))
        c = s.cell(b, rn, sub)
        if t and t != s.tagclass(fmt):
            s.mism[c] = 'read %s%d as %s after %s' % (b, rn, fmt, t)
        return c

    def mod(s, v, x):
        if x.get('abs'):
            v = 'abs(%s)' % v
        if x.get('neg'):
            v = '(-%s)' % v
        return v

    def lanes(s, x, fmt, swz=None):
        sw = x.get('swizzle', 'xyzw') if swz is None else swz
        out = []
        for c in sw:
            if c in SPECIAL:
                out.append(s.mod(lit(SPECIAL[c]), x))
            else:
                out.append(s.mod(s.read_lane(x, fmt, 'xyzw'.index(c)), x))
        while len(out) < 4:
            out.append('0.0')
        return out

    def scalar(s, x, fmt):
        return s.mod(s.read_lane(x, fmt, x.get('comp', 0)), x)

    def clampf(s, v, fmt):
        if fmt == 'u8':
            return 'clamp(%s,0.0,1.0)' % v
        if fmt == 'c10':
            return 'clamp(%s,-2.0,2.0)' % v
        return v

    def write(s, d, vals, fmt, out):
        """vals: lane expressions; out: list receiving the assignments."""
        if d is None or d.get('invert'):
            return
        b0, n = d['bank'], d['num']
        if 'index' in d:
            raise Unsupported('indexed dest')
        if b0 == 'c':
            return
        for k, c in enumerate('xyzw'):
            if c not in d['mask']:
                continue
            if b0 == 'i':
                out.append('%s=%s;' % (s.cell('i', n, k), vals[k]))
                continue
            b = s.bankname(b0)
            rn, sub = s.lane_regs(b, n, fmt, k)
            s.materialize(b, rn, fmt, out)
            s.tags[(b, rn)] = s.tagclass(fmt)
            out.append('%s=%s;' % (s.cell(b, rn, sub), s.clampf(vals[k], fmt)))

    def materialize(s, b, rn, fmt, out):
        """A register with a known raw value is about to be partly written: the untouched part must survive."""
        w = s.raw.pop((b, rn), None)
        if w is None:
            return
        cl = s.tagclass(fmt)
        lanes = {'f32': [(0, 0)], 'h': [(0, 0), (2, 1)], 'b': [(0, 0), (1, 1), (2, 2), (3, 3)]}[cl]
        vf = {'f32': 'f32', 'h': 'f16', 'b': 'c10' if fmt == 'c10' else 'u8'}[cl]
        for sub, k in lanes:
            out.append('%s=%s;' % (s.cell(b, rn, sub), lit(raw_view(w, vf, k))))

    def temp(s, expr, pre):
        s.nt += 1
        t = 't%d' % s.nt
        for c, m in s.mism.items():
            if c in expr:
                s.warn.append(m)
        pre.append('float %s=%s;' % (t, expr))
        return t

    # ---- instructions. Each op appends to pre (computations) and post (writes): dual issue reads before it writes
    def alu(s, d, fmt, f, pre, post, nsrc=None):
        n = nsrc or (3 if 'mad' in d['op'] else 2)
        src = [s.lanes(x, fmt) for x in d['srcs'][:n]]
        s.finish(d, fmt, [f(*[x[k] for x in src]) for k in range(4)], pre, post)

    def finish(s, d, fmt, exprs, pre, post):
        t = d.get('test')
        dest = d.get('dest')
        need = set('xyzw'.index(c) for c in (dest['mask'] if dest and not dest.get('invert') else ''))
        if t:
            ch = t.get('chan')
            if 'pdest' in t:
                if ch in ('c0', 'c1', 'c2', 'c3'):
                    need.add(int(ch[1]))
                else:
                    need |= {0, 1, 2, 3}
            else:
                need |= {0, 1, 2, 3}
        vals = ['0.0'] * 4
        for k in sorted(need):
            vals[k] = s.temp(exprs[k], pre)
        if not t:
            s.write(dest, vals, fmt, post)
            return
        if 'pdest' in t:
            s.write(dest, vals, fmt, post)
            p = t['pdest']
            s.preds.add(p)
            tests = [test_expr(t, vals[k]) for k in range(4)]
            if ch in ('c0', 'c1', 'c2', 'c3'):
                post.append('p%d=%s;' % (p, tests[int(ch[1])]))
            elif ch == 'andall':
                post.append('p%d=%s;' % (p, '&&'.join(tests)))
            elif ch == 'orall':
                post.append('p%d=%s;' % (p, '||'.join(tests)))
            elif ch == 'and02':
                post.append('p%d=%s&&%s;' % (p, tests[0], tests[2]))
            elif ch == 'or02':
                post.append('p%d=%s||%s;' % (p, tests[0], tests[2]))
            else:
                raise Unsupported('test chan %s' % ch)
        else:
            # .num / .bmsk: test result to register. Non-zero per lane when the test holds. On an i dest all lanes are written.
            res = ['(%s?1.0:0.0)' % test_expr(t, vals[k]) for k in range(4)]
            # the encoding has no mask field: all lanes of the destination are written (64 bits outside the i registers)
            dd = dict(dest, mask='xyzw' if dest['bank'] == 'i' or fmt == 'f16' else 'xy')
            if t.get('mask') not in ('num', 'byte'):
                raise Unsupported('test mask %s' % t.get('mask'))
            s.write(dd, res, fmt, post)

    def compute(s, d, pre, post):
        op = d['op']
        A = lambda fmt, f, n=None: s.alu(d, fmt, f, pre, post, n)
        mad = lambda a, b, c: '%s*%s+%s' % (a, b, c)
        mul = lambda a, b: '%s*%s' % (a, b)
        add = lambda a, b: '%s+%s' % (a, b)
        sub = lambda a, b: '%s-%s' % (a, b)
        mn = lambda a, b: 'min(%s,%s)' % (a, b)
        mx = lambda a, b: 'max(%s,%s)' % (a, b)
        frc = lambda a, b: '%s-floor(%s)' % (a, b)
        wfmt = 'f16' if d.get('wide') else 'f32'
        tb = {'vmad': ('f32', mad), 'vf16mad': ('f16', mad), 'vmul': ('f32', mul), 'vf16mul': ('f16', mul), 'vadd': ('f32', add),
              'vf16add': ('f16', add), 'vsub': ('f32', sub), 'vf16sub': ('f16', sub), 'vmin': ('f32', mn), 'vmax': ('f32', mx),
              'vf16min': ('f16', mn), 'vf16max': ('f16', mx), 'vfrc': ('f32', frc), 'vf16frc': ('f16', frc),
              'vdsx': ('f32', lambda a, b: 'dFdx(%s)' % a), 'vdsy': ('f32', lambda a, b: 'dFdy(%s)' % a),
              'vf16dsx': ('f16', lambda a, b: 'dFdx(%s)' % a), 'vf16dsy': ('f16', lambda a, b: 'dFdy(%s)' % a)}
        if op in tb:
            A(*tb[op])
            return
        mad34 = {'vmad3': (mad, 3), 'vmad4': (mad, 3), 'vmul3': (mul, 2), 'vmul4': (mul, 2), 'vadd3': (add, 2), 'vadd4': (add, 2),
                 'vsub3': (sub, 2), 'vsub4': (sub, 2), 'vmov3': (lambda a: a, 1), 'vmov4': (lambda a: a, 1)}
        if op in mad34:
            f, n = mad34[op]
            A(wfmt, f, n)
            return
        if op in ('vdp3', 'vdp4', 'vdp', 'vf16dp'):
            fmt = 'f16' if op == 'vf16dp' else wfmt if op in ('vdp3', 'vdp4') else 'f32'
            n = 3 if op == 'vdp3' else 4
            a, b = s.lanes(d['srcs'][0], fmt), s.lanes(d['srcs'][1], fmt)
            v = '+'.join('%s*%s' % (a[k], b[k]) for k in range(n))
            s.finish(d, fmt, [v] * 4, pre, post)
            return
        if op in ('vssq3', 'vssq4'):
            a = s.lanes(d['srcs'][0], wfmt)
            v = '+'.join('%s*%s' % (a[k], a[k]) for k in range(3 if op == 'vssq3' else 4))
            s.finish(d, wfmt, [v] * 4, pre, post)
            return
        if op in ('vrcp', 'vrsq', 'vlog', 'vexp', 'frcp', 'frsq', 'flog', 'fexp'):
            x = d['srcs'][0]
            sf = x.get('fmt', 'f32')
            df = d['dest'].get('fmt', 'f32') if d.get('dest') else 'f32'
            if op[0] == 'f':
                sf = df = wfmt
            a = s.scalar(x, sf)
            v = {'rcp': '1.0/%s' % a, 'rsq': '1.0/sqrt(abs(%s))' % a, 'log': 'log2(abs(%s))' % a, 'exp': 'pow(2.0,%s)' % a}[op[-3:]]
            s.finish(d, df, [v] * 4, pre, post)
            return
        if op in ('fmad', 'fadd', 'fmul', 'fsubflr'):
            a = [s.scalar(x, wfmt) for x in d['srcs']]
            v = {'fmad': lambda: mad(*a[:3]), 'fadd': lambda: add(*a[:2]), 'fmul': lambda: mul(*a[:2]), 'fsubflr': lambda: frc(*a[:2])}[op]()
            s.finish(d, wfmt, [v] * 4, pre, post)
            return
        if op == 'vmov':
            fmt = {'f32': 'f32', 'f16': 'f16', 'c10': 'c10', 'i32': 'f32', 'i16': 'f16', 'i10': 'c10', 'i8': 'u8'}.get(d.get('iformat'), 'f32')
            s.finish(d, fmt, s.lanes(d['srcs'][0], fmt), pre, post)
            return
        if op in ('vmovc', 'vmovcu8'):
            fmt = {'f32': 'f32', 'f16': 'f16', 'c10': 'c10', 'i32': 'f32', 'i16': 'f16', 'i10': 'c10', 'i8': 'u8'}.get(d.get('iformat'), 'f32')
            t = d['test']
            c, a, b = d['srcs'][:3]
            sw = b.get('swizzle', 'xyzw')
            cv = s.lanes(c, fmt, 'xyzw')
            av, bv = s.lanes(a, fmt, sw), s.lanes(b, fmt, sw)
            vals = ['(%s?%s:%s)' % (test_expr(t, cv[k]), av[k], bv[k]) for k in range(4)]
            d2 = dict(d)
            d2.pop('test', None)
            s.finish(d2, fmt, vals, pre, post)
            return
        if op.startswith('vpck'):
            s.vpck(d, pre, post)
            return
        if op in ('or', 'and', 'xor'):
            s.bits(d, pre, post)
            return
        if op == 'limm':
            b = s.bankname(d['dest']['bank'])
            s.raw[(b, d['dest']['num'])] = d['srcs'][0]['num'] & 0xffffffff
            return
        if op in ('sop2wm', 'sop2', 'sop3', 'lrp1', 'lrp2', 'fpma'):
            s.colour(d, pre, post)
            return
        if op in ('fpadd8', 'fpsub8'):
            a, b = d['srcs'][0], d['srcs'][1]
            f = (lambda x: x.get('fmt', 'u8'))
            av, bv = s.lanes(dict(a, swizzle='xyzw'), f(a)), s.lanes(dict(b, swizzle='xyzw'), f(b))
            sym = '+' if op == 'fpadd8' else '-'
            s.finish(d, 'u8', ['%s%s%s' % (av[k], sym, bv[k]) for k in range(4)], pre, post)
            return
        if op in ('wdf', 'idf', 'nop', 'setfc', 'asop2', 'lock', 'release'):
            return
        raise Unsupported('op ' + op)

    def vpck(s, d, pre, post):
        m = d['op'][4:]
        df = sf = None
        for f in ('c10', 'f32', 'f16', 'u16', 's16', 'u8', 's8', 'o8'):
            if m.startswith(f):
                df, sf = f, m[len(f):]
                break
        srcs = d['srcs']
        x = srcs[0]
        sw = srcs[-1].get('swizzle', x.get('swizzle', 'xyzw'))
        scale = 'scale' in d['flags']
        if sf == 'f32':
            if x['bank'] == 'i':
                v = s.lanes(dict(x, swizzle='xyzw'), 'f32')
            else:
                a = s.lanes(dict(x, swizzle='xyzw'), 'f32')
                b = s.lanes(dict(srcs[1], swizzle='xyzw'), 'f32')
                v = [a[0], a[1], b[0], b[1]]
        else:
            v = s.lanes(dict(x, swizzle='xyzw'), sf)
        out = [lit(SPECIAL[c]) if c in SPECIAL else v['xyzw'.index(c)] for c in sw]
        out += ['0.0'] * (4 - len(out))
        # cells keep u8/c10 normalised (1.0 == 255). Without .scale a conversion is numeric: 255.0 <-> 255.
        norm_s, norm_d = sf in ('u8', 'c10', 's8', 'o8'), df in ('u8', 'c10', 's8', 'o8')
        if not scale:
            if norm_d and not norm_s:
                out = ['(%s/255.0)' % e for e in out]
            elif norm_s and not norm_d:
                out = ['(%s*255.0)' % e for e in out]
        s.finish(d, df, out, pre, post)

    def bits(s, d, pre, post):
        a, b = d['srcs'][0], d['srcs'][1]
        dest = d['dest']
        if 'index' in a or 'index' in b or 'index' in dest:
            raise Unsupported('indexed bits')
        dn = s.bankname(dest['bank'])
        dr = dest['num']

        def rawof(x):
            if x['bank'] == '#':
                return x['num'] & 0xffffffff
            if x['bank'] == 'c':
                return isa.constant_word(x['num'])
            return s.raw.get((s.bankname(x['bank']), x['num']))
        ra, rb = rawof(a), rawof(b)
        if b.get('not') and rb is not None:
            rb = ~rb & 0xffffffff
        op = d['op']
        if ra is not None and rb is not None:
            v = {'or': ra | rb, 'and': ra & rb, 'xor': ra ^ rb}[op]
            for sub in range(4):
                s.cells.pop((dn, dr, sub), None) if False else None
            s.raw[(dn, dr)] = v
            s.tags.pop((dn, dr), None)
            return
        # one side is an unknown register
        reg, other = (a, rb) if ra is None else (b, ra)
        if op == 'or' and other == 0 or op == 'and' and other == 0xffffffff or op == 'xor' and other == 0:
            s.copy(reg, dn, dr, pre, post)
            return
        if op == 'and' and other == 0:
            s.raw[(dn, dr)] = 0
            return
        if op == 'and' and other in (0xffff, 0xffff0000):
            s.copy(reg, dn, dr, pre, post, subs=(0, 1) if other == 0xffff else (2, 3))
            return
        if op == 'or' and ra is None and rb is None:
            # merge of two registers holding different halves/bytes
            s.warn.append('or of two registers')
            s.copy(a, dn, dr, pre, post)
            s.copy(b, dn, dr, pre, post, only_defined=True)
            return
        raise Unsupported('bit op %s with %s' % (op, other))

    def copy(s, x, dn, dr, pre, post, subs=(0, 1, 2, 3), only_defined=False):
        b = s.bankname(x['bank'])
        n = x['num']
        for sub in subs:
            if (b, n, sub) in s.cells or (not only_defined and sub == 0):
                t = s.temp(s.cell(b, n, sub), pre)
                post.append('%s=%s;' % (s.cell(dn, dr, sub), t))
        if (b, n) in s.tags:
            s.tags[(dn, dr)] = s.tags[(b, n)]
        s.raw.pop((dn, dr), None)

    def colour(s, d, pre, post):
        op = d['op']
        sel = d['sels']
        srcs = d['srcs']
        rd = lambda x: s.lanes(dict(x, swizzle='xyzw'), x.get('fmt', 'u8'))

        def S(c, k, v0, v1, v2):
            nm = c['sel']
            tb = {'zero': '0.0', 'one': '1.0'}
            if nm in tb:
                e = tb[nm]
            elif nm in ('s0', 's1', 's2'):
                v = {'s0': v0, 's1': v1, 's2': v2}[nm]
                e = v[k] if v else '0.0'
            elif nm in ('s0a', 's1a', 's2a'):
                v = {'s0a': v0, 's1a': v1, 's2a': v2}[nm]
                e = v[3] if v else '0.0'
            elif nm == 'asat':
                e = 'min(%s,1.0-%s)' % ((v1 or v0)[3], v2[3])
            else:
                raise Unsupported('sel ' + nm)
            return '(1.0-%s)' % e if c.get('complement') else e

        def blend(opn, a, b, fa, fb):
            return {'add': '%s*%s+%s*%s' % (a, fa, b, fb), 'sub': '%s*%s-%s*%s' % (a, fa, b, fb), 'min': 'min(%s,%s)' % (a, b), 'max': 'max(%s,%s)' % (a, b)}[opn]
        fmt = d['dest'].get('fmt', 'u8')
        res = []
        if op == 'sop2wm':
            va, vb = rd(srcs[0]), rd(srcs[1])
            for k in range(4):
                res.append(blend(sel[2 if k < 3 else 3]['sel'], va[k], vb[k], S(sel[0], k, None, va, vb), S(sel[1], k, None, va, vb)))
            bm = d['dest'].get('bytemask', 15)
            dest = dict(d['dest'], mask=''.join(c for j, c in enumerate('xyzw') if bm & (1 << j)))
        elif op == 'sop2':
            va, vb = rd(srcs[0]), rd(srcs[1])
            for k in range(3):
                res.append(blend(sel[2]['sel'], va[k], vb[k], S(sel[0], k, None, va, vb), S(sel[1], k, None, va, vb)))
            co = d['coissue']['sels']
            res.append(blend(co[2]['sel'], va[3], vb[3], S(co[0], 3, None, va, vb), S(co[1], 3, None, va, vb)))
            dest = dict(d['dest'], mask='xyzw')
        elif op == 'fpma':
            v0, v1, v2 = rd(srcs[0]), rd(srcs[1]), rd(srcs[2])
            for k in range(3):
                res.append('%s*%s+%s' % (S(sel[1], k, v0, v1, v2), S(sel[2], k, v0, v1, v2), S(sel[0], k, v0, v1, v2)))
            res.append('%s*%s+%s' % (S(sel[4], 3, v0, v1, v2), S(sel[5], 3, v0, v1, v2), S(sel[3], 3, v0, v1, v2)))
            dest = dict(d['dest'], mask='xyzw')
        elif op == 'sop3':
            # inferred: rgb = src1*csel1 OP src2*csel2 with selectors over all three sources; ImageAnimationBlend is mix(src1,s0,s2)
            v0, v1, v2 = rd(srcs[0]), rd(srcs[1]), rd(srcs[2])
            for k in range(3):
                res.append(blend(sel[2]['sel'], v1[k], v2[k], S(sel[0], k, v0, v1, v2), S(sel[1], k, v0, v1, v2)))
            co = d['coissue']['sels']
            if d['coissue']['op'] == 'alrp':
                res.append('mix(%s,%s,%s)' % (S(co[0], 3, v0, v1, v2), S(co[1], 3, v0, v1, v2), v0[3]))
            else:
                res.append(blend(co[2]['sel'], v1[3], v2[3], S(co[0], 3, v0, v1, v2), S(dict(co[1], sel=co[1]['sel'] + 'a') if co[1]['sel'] in ('s0', 's1', 's2') else co[1], 3, v0, v1, v2)))
            dest = dict(d['dest'], mask='xyzw')
        elif op in ('lrp1', 'lrp2'):
            # inferred: rgb = mix(csel0, csel1, csel2); alpha as in asop over src1/src2. Icon_LA gives src2*src0, alpha=src1.a
            v0, v1, v2 = rd(srcs[0]), rd(srcs[1]), rd(srcs[2])
            for k in range(3):
                a, b, f = S(sel[0], k, v0, v1, v2), S(sel[1], k, v0, v1, v2), S(sel[2], k, v0, v1, v2)
                res.append('mix(%s,%s,%s)' % (a, b, f))
            co = d['coissue']['sels']
            res.append(blend(co[2]['sel'], v1[3], v2[3], S(co[0], 3, v0, v1, v2), S(co[1], 3, v0, v1, v2)))
            dest = dict(d['dest'], mask='xyzw')
        else:
            raise Unsupported(op)
        s.finish(dict(d, dest=dest), fmt, res, pre, post)

    # ---- one instruction with predicate, repeat and MOE state
    def inst(s, w0, w1):
        d = decode(w0, w1)
        s.mism = {}
        if not d['known']:
            raise Unsupported(d['why'])
        op = d['op']
        if op == 'smlsi':
            s.inc = d['steps']
            return
        if op == 'smbo':
            s.base = d['bases']
            return
        if op in ('smr', 'smoa'):
            raise Unsupported(op)
        out = []
        rep = d['repeat']
        if rep > 1 or any(s.base) or any(i != ('inc', 1) for i in s.inc):
            unit = 2 if d['pairs'] else 1
            slots = {3: (0, 1, 2), 2: (1, 2), 1: (1,)}.get(len(d['srcs']), (0, 1, 2))
            if op in ('vmad', 'vf16mad', 'vmovc', 'vmovcu8'):
                slots = (0, 1, 2)

            def adv(x, slot, k):
                if x is None or 'num' not in x or x['bank'] in ('#', 'swizzle') or (x['bank'] == 'i' and not x.get('moe')):
                    return x
                m = s.inc[slot + 1 if slot >= 0 else 0]
                b = s.base[slot + 1 if slot >= 0 else 0]
                off = m[1] * k if m[0] == 'inc' else m[1][k % 4]
                return dict(x, num=x['num'] + (off + b) * unit)
            for k in range(rep):
                c = dict(d, repeat=1, dest=adv(d.get('dest'), -1, k), srcs=[adv(x, slots[j] if j < len(slots) else j, k) for j, x in enumerate(d['srcs'])])
                s.one(c, out)
        else:
            s.one(d, out)
        if not out:
            return
        p = d['pred']
        if p:
            if p == 'Pn':
                raise Unsupported('Pn')
            s.preds.add(int(p[-1]))
            s.body.append('if(%s){ %s }' % (p, ' '.join(out)))
        else:
            s.body.append('{ %s }' % ' '.join(out))

    def one(s, d, out):
        pre, post = [], []
        s.compute(d, pre, post)
        if d.get('coissue') and d['op'] not in ('sop2', 'sop3', 'lrp1', 'lrp2'):
            s.compute(dict(d['coissue'], flags=d['coissue'].get('flags', []), wide=d.get('wide')), pre, post)
        out += pre + post

    # ---- texture sampling
    def sampler_name(s, unit):
        for y in s.P['symbols']:
            if y.get('reg_class') == 'sampler' or y.get('reg_class_raw') == 2:
                n = max(1, y['active_array_size'])
                if y['location'] <= unit < y['location'] + n:
                    return (gname(y['name']) + ('[%d]' % (unit - y['location']) if n > 1 else '')), y['type']
        raise Unsupported('no sampler for unit %d' % unit)

    def tc_lanes(s, coord, n):
        if coord == 'pos':
            return ['gl_FragCoord.' + 'xyzw'[k] for k in range(n)]
        tc = int(coord[2:])
        return [s.fsin.get((tc, k), '0.0') for k in range(n)]

    def sample(s, b):
        name, typ = s.sampler_name(b['texture'])
        var = 'smp%d' % b['sample_id']
        s.smpvars.add(var)
        cube = typ == 'samplerCube'
        lod = None
        kind = 'plain'
        if b.get('base_smp'):
            d = decode(*b['base_smp'])
            sm = d['smp']
            c = sm['coord']
            fmt = c.get('fmt') or 'f32'
            dim = sm['dim'] if isinstance(sm['dim'], int) else {'1d': 1, '2d': 2, '3d': 3}[sm['dim']]
            kind = sm['kind']
            uv = [s.read_lane(c, fmt, k) for k in range(3 if cube else max(dim, 2))]
            if sm.get('lod'):
                l = sm['lod']
                lod = s.read_lane(l, l.get('fmt') or fmt, 0)
        else:
            uv = s.tc_lanes(b['coord'], 3 if cube else max(b['tex_dim'], 2))
            if b['flags'] & 2:
                raise Unsupported('projected sample')
        co = 'vec%d(%s)' % (len(uv), ','.join(uv))
        fn = 'textureCube' if cube else 'texture2D'
        if s.vs:
            call = '%sLod(%s,%s,%s)' % (fn, name, co, lod or '0.0')
        elif lod and kind == 'bias':
            call = '%s(%s,%s,%s)' % (fn, name, co, lod)
        else:
            call = '%s(%s,%s)' % (fn, name, co)
        s.body.append('%s=%s;' % (var, call))
        s.samples[b['sample_id']] = (var, b['swizzle_chans'])

    def unpack(s, b):
        var, chans = s.samples[b['sample_id']]
        for k, dd in enumerate(b['dests']):
            if not dd.get('used'):
                continue
            c = chans[k]
            e = '%s.%s' % (var, 'xyzw'[c]) if c < 4 else {4: '0.0', 5: '1.0'}.get(c, '0.0')
            rb = {'pa': 'pa', 'temp': 'r', 'r': 'r', 'output': 'o'}.get(dd['reg_type'], dd['reg_type'])
            bk = s.bankname(rb)
            f = dd['format'].lower()
            sub = dd['component']
            s.materialize(bk, dd['reg_num'], f, s.body)
            s.tags[(bk, dd['reg_num'])] = s.tagclass(f)
            s.body.append('%s=%s;' % (s.cell(bk, dd['reg_num'], sub), e))

    # ---- program structure
    def run(s):
        P, pd = s.P, s.pd
        s.smpvars = set()
        s.fsin = {}
        s.decl = []
        syms = list(psu._leaves(P['symbols']))
        const_expr = {}
        for y in syms:
            q = y['qualifier']
            ty = GLTYPE.get(y['type'], y['type'])
            n = gname(y['name'])
            arr = max(y['active_array_size'], y.get('array_size', 0) or 0)
            ad = '[%d]' % arr if arr > 1 else ''
            if y['name'].startswith('gl_'):
                pass
            elif q == 'uniform':
                s.decl.append('uniform %s %s%s;' % (ty, n, ad))
            elif q == 'attribute':
                s.decl.append('attribute %s %s;' % (ty, n))
            elif q in ('vertex_output', 'fragment_input'):
                s.decl.append('varying %s %s%s;' % (ty, n, ad))
            if y['qualifier'] == 'uniform' and y.get('reg_class_raw') == 1:
                for e, b, loc in psu.symbol_slots(y):
                    const_expr[loc] = None if y['name'].startswith('gl_') else s.expr(y, e, b)
            if q == 'fragment_input' and y.get('reg_class_raw') == 1 and not y['name'].startswith('gl_'):
                for e, b, loc in psu.symbol_slots(y):
                    s.fsin[(loc // 4, loc % 4)] = s.expr(y, e, b)
        head = []
        # constants: uniforms and literals
        constants = P['constants']
        for c in pd['reg_const_loads']:
            f, reg = c['format'], c['sa_reg']
            if f in ('STATIC', 'STATIC_6'):
                s.raw[('sa', reg)] = c['static_value']
                continue
            src = c['src']
            e = const_expr.get(src)
            if src not in const_expr:
                e = lit(constants[src])
            elif e is None:
                e = '0.0'   # gl_PMXPosAdjust: gl_FragCoord.y = abs(adj.y - pos.y); on the host pos is already GL's window y
            if f == 'F32':
                s.tags[('sa', reg)] = 'f32'
                head.append('%s=%s;' % (s.cell('sa', reg, 0), e))
            elif f == 'F16':
                s.tags[('sa', reg)] = 'h'
                head.append('%s=%s;' % (s.cell('sa', reg, c['dest_shift'] // 8), e))
            elif f == 'C10':
                s.tags[('sa', reg)] = 'b'
                if c['src_shift']:
                    continue
                head.append('%s=clamp(%s,-2.0,2.0);' % (s.cell('sa', reg, c['dest_shift'] // 10), e))
            elif f == 'U8':
                s.tags[('sa', reg)] = 'b'
                head.append('%s=clamp(%s,0.0,1.0);' % (s.cell('sa', reg, c['dest_shift'] // 8), e))
            else:
                raise Unsupported('const load ' + f)
        if pd.get('mem_const_loads'):
            raise Unsupported('memory constants')
        # inputs
        if s.vs:
            for y in syms:
                if y['qualifier'] == 'attribute' and y.get('reg_class_raw') == 1 and not y['name'].startswith('gl_'):
                    for e, b, loc in psu.symbol_slots(y):
                        s.tags[('pa', loc)] = 'f32'
                        head.append('%s=%s;' % (s.cell('pa', loc, 0), s.expr(y, e, b)))
        else:
            for i in pd['ps_inputs']:
                if i['kind'] != 'iterated' or str(i['coord']).startswith('v') or i['flags'] & 8:
                    continue
                co = i['coord']
                vals = s.tc_lanes(co, i['num_comps'])
                f = i['format']
                for k in range(i['num_comps']):
                    if f == 'F32':
                        s.tags[('pa', i['pa'] + k)] = 'f32'
                        head.append('%s=%s;' % (s.cell('pa', i['pa'] + k, 0), vals[k]))
                    elif f == 'F16':
                        s.tags[('pa', i['pa'] + k // 2)] = 'h'
                        head.append('%s=%s;' % (s.cell('pa', i['pa'] + k // 2, (k & 1) * 2), vals[k]))
                    elif f in ('U8', 'C10'):
                        s.tags[('pa', i['pa'])] = 'b'
                        head.append('%s=%s;' % (s.cell('pa', i['pa'], k), vals[k]))
                    else:
                        raise Unsupported('input format ' + str(f))
        s.body = head
        # secondary update program first (the driver runs it once per draw; it only depends on uniforms)
        blocks = [b for b in P['blocks'] if b['type_name'] not in ('PROGDESC',)]
        sa = [b for b in blocks if b.get('program') == 'sa_update']
        main = [b for b in blocks if b.get('program') != 'sa_update']
        s.sa_mode = True
        for b in sa:
            if b['type_name'] == 'HWCODE':
                s.set_moe(b)
                for w in b['instructions']:
                    s.inst(*w)
            else:
                s.block(b)
        s.sa_mode = False
        branchy = any(b['type_name'] == 'BRANCH' for b in main)
        if branchy:
            s.emit_cfg(main)
        else:
            for b in main:
                s.block(b)
        tail = s.outputs(syms)
        return s.assemble(tail)

    def set_moe(s, b):
        out = []
        base = []
        for o in b['moe']['operands']:
            if o['mode'] == 'increment':
                out.append(('inc', o['increment']))
            else:
                sw = o['swizzle']
                out.append(('swz', [(sw >> (2 * i)) & 3 for i in range(4)]))
            base.append(o['base'])
        s.inc = out
        s.base = base

    def block(s, b):
        t = b['type_name']
        if t == 'HWCODE':
            s.set_moe(b)
            for w in b['instructions']:
                s.inst(*w)
        elif t == 'SAMPLE':
            s.sample(b)
        elif t == 'SAMPLE_UNPACK':
            s.unpack(b)
        elif t in ('LABEL', 'END'):
            pass
        else:
            raise Unsupported('block ' + t)

    def emit_cfg(s, main):
        """Branches: a pc-driven loop over segments split at labels and after each branch or END."""
        targets = {b['label_id'] for b in main if b['type_name'] == 'BRANCH' and b['has_target']}
        segs = [[]]
        lab2seg = {}
        for b in main:
            t = b['type_name']
            if t == 'LABEL':
                if b['label_id'] in targets:
                    if segs[-1]:
                        segs.append([])
                    lab2seg[b['label_id']] = len(segs) - 1
                continue
            segs[-1].append(b)
            if t in ('BRANCH', 'END'):
                segs.append([])
        out = s.body
        code = []
        for i, seg in enumerate(segs):
            s.body = []
            term = False
            for b in seg:
                t = b['type_name']
                if t == 'BRANCH':
                    d = decode(*b['instruction'])
                    if d['op'] == 'lapc':
                        s.body.append('pc=link;')
                    elif d['op'] in ('br', 'ba'):
                        go = []
                        if 'savelink' in d['flags']:
                            go.append('link=%d;' % (i + 1))
                        go.append('pc=%d;' % lab2seg[b['label_id']])
                        if d['pred']:
                            s.preds.add(int(d['pred'][-1]))
                            s.body.append('if(%s){ %s } else { pc=%d; }' % (d['pred'], ' '.join(go), i + 1))
                        else:
                            s.body.append(' '.join(go))
                    else:
                        raise Unsupported('branch ' + d['op'])
                    term = True
                elif t == 'END':
                    s.body.append('pc=-1;')
                    term = True
                else:
                    s.block(b)
            if not term:
                s.body.append('pc=%d;' % (i + 1))
            code.append((i, s.body))
        s.body = out
        s.body.append('int pc=0; int link=-1;')
        s.body.append('for(int it=0;it<2048;it++){')
        s.body.append(' if(pc<0) break;')
        first = True
        for i, c in code:
            s.body.append(' %sif(pc==%d){' % ('' if first else 'else ', i))
            s.body += c
            s.body.append(' }')
            first = False
        s.body.append(' else break;')
        s.body.append('}')

    def outputs(s, syms):
        tail = []
        P, pd = s.P, s.pd
        if s.vs:
            tail.append('gl_Position=vec4(%s);' % ','.join(s.read_lane({'bank': 'o', 'num': 0}, 'f32', k) for k in range(4)))
            tc_dims = P['tc_dims'] if 'tc_dims' in P else P['header']['tc_dims']
            for y in syms:
                if y['name'] == 'gl_PointSize':
                    tail.append('gl_PointSize=%s;' % s.read_lane({'bank': 'o', 'num': 4 + sum(tc_dims)}, 'f32', 0))
                if y['qualifier'] == 'vertex_output' and y.get('reg_class_raw') == 1 and not y['name'].startswith('gl_'):
                    for e, b, loc in psu.symbol_slots(y):
                        tc, comp = loc // 4, loc % 4
                        tail.append('%s=%s;' % (s.expr(y, e, b), s.read_lane({'bank': 'o', 'num': 4 + sum(tc_dims[:tc]) + comp}, 'f32', 0)))
        else:
            ty = pd.get('ps_result_type')
            f = str(pd.get('ps_result_fmt')).lower()
            num = pd.get('ps_result_num')
            bank = {'pa': 'pa', 'temp': 'r', 'r': 'r', 'output': 'o', 'o': 'o'}.get(ty, ty)
            if f not in ('u8', 'f16', 'f32', 'c10'):
                raise Unsupported('ps result ' + f)
            x = {'bank': bank, 'num': num}
            tail.append('gl_FragColor=vec4(%s);' % ','.join(s.read_lane(x, f, k) for k in range(4)))
        return tail

    def assemble(s, tail):
        lines = ['#version 120']
        if s.vs and False:
            pass
        lines += s.decl
        lines.append('//VARYINGS')
        lines.append('void main(){')
        cells = sorted(s.cells)
        if cells:
            for i in range(0, len(cells), 12):
                lines.append(' float ' + ','.join('R%s%d_%d=0.0' % c for c in cells[i:i + 12]) + ';')
        for p in sorted(s.preds):
            lines.append(' bool p%d=false;' % p)
        for v in sorted(s.smpvars):
            lines.append(' vec4 %s=vec4(0.0);' % v)
        lines += [' ' + l for l in s.body]
        lines += [' ' + l for l in tail]
        lines.append(' //ENDMAIN')
        lines.append('}')
        return '\n'.join(lines) + '\n'


def decompile(b):
    P = psu.parse(b)
    g = Gen(P)
    src = g.run()
    return src, g, P
