"""Decodificador de instruções do SGX (idemu/usc/isa.py). As palavras são montadas aqui, campo a campo; nenhuma vem do firmware."""
import os, random, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu.usc import isa


class IsaTest(unittest.TestCase):
    def test_multiply_add(self):
        w0 = 2 << 30 | 3 << 28 | 5 << 22 | 0 << 20 | 1 << 18 | 7 << 12 | 9 << 6 | 11
        d = isa.decode(w0, 0 << 27 | 1 << 21 | 4 << 13 | 1 << 12 | 3 << 7 | 1 << 5 | 2)
        self.assertEqual((d['known'], d['op'], d['dest']), (True, 'vmad', {'bank': 'pa', 'num': 10, 'mask': 'xy'}))
        a, b, c = d['srcs']
        self.assertEqual(a, {'bank': 'r', 'num': 14, 'swizzle': 'yzxw'})
        self.assertEqual(b, {'bank': 'pa', 'num': 18, 'neg': True, 'swizzle': 'xyzw'})
        self.assertEqual(c, {'bank': 'sa', 'num': 22, 'swizzle': 'xyzw'})

    def test_internal_registers_alias_the_last_temporaries(self):
        self.assertEqual(isa.register('r', 61, 6, True), {'bank': 'i', 'num': 1})
        self.assertEqual(isa.register('r', 59, 6, True), {'bank': 'r', 'num': 118})
        self.assertEqual(isa.register('pa', 61, 6, True), {'bank': 'pa', 'num': 122})

    def test_format_bit(self):
        self.assertEqual(isa.register('pa', 64 | 3, 7, False, True), {'bank': 'pa', 'num': 3, 'fmt': 'c10'})

    def test_literal_swizzle(self):
        self.assertEqual(isa.literal_swizzle(0 | 1 << 3 | 4 << 6 | 5 << 9), 'xy01')

    def test_dual_issue(self):
        w0 = 2 << 30 | 1 << 28 | 8 << 21 | 5 << 18 | 7 << 7 | 5          # vmov do banco pa + vmov de i0
        d = isa.decode(w0, 4 << 27 | 5 << 12 | 4 << 16)
        self.assertEqual((d['op'], d['dest'], d['srcs'][0]['bank'], d['srcs'][0]['num']), ('vmov3', {'bank': 'i', 'num': 1, 'mask': 'xyz'}, 'pa', 10))
        self.assertEqual((d['coissue']['op'], d['coissue']['dest']['num'], d['coissue']['srcs'][0]['bank']), ('vmov3', 16, 'i'))

    def test_source_slots(self):
        self.assertEqual(isa.source_slots(3, 1, 1), ([0, 3, 2], [1]))
        self.assertEqual(isa.source_slots(2, 2, 2), ([0, 1], [2, 3]))
        self.assertEqual(isa.source_slots(1, 3, 0), ([3], [0, 1, 2]))
        for bad in ((3, 2, 0), (2, 3, 0), (2, 1, 3)):
            self.assertRaises(isa.Unknown, isa.source_slots, *bad)

    def test_bitwise_immediate_rotates(self):
        d = isa.decode(2 << 28 | 0x7f, 10 << 27 | 1 << 16 | 1 << 3 | 8 << 6)
        self.assertEqual((d['op'], d['srcs'][1]), ('or', {'bank': '#', 'num': 0x7f00}))

    def test_register_steps(self):
        d = isa.decode(0xfe << 24 | 1 << 16 | 0b00110001 << 8 | 2, 31 << 27 | 2 << 24 | 1 << 20 | 2)
        self.assertEqual(d['steps'], [('inc', -2), ('inc', 1), ('swz', [1, 0, 3, 0]), ('inc', 2)])

    def test_constants(self):
        self.assertEqual(isa.hwconst_f32(12)[:2], [.5, .25]); self.assertEqual(isa.hwconst_f16(35), [2, 4, 8, 16]); self.assertAlmostEqual(isa.hwconst_f32(22)[0], 3.14159265, 6)
        self.assertRaises(isa.Unknown, isa.hwconst_f32, 50)

    def test_unknown_forms_are_refused_not_raised(self):
        self.assertFalse(isa.decode(0, 29 << 27)['known'])
        r = random.Random(1)
        for _ in range(20000):
            d = isa.decode(r.getrandbits(32), r.getrandbits(32)); self.assertIn('known', d)
            if d['known']: self.assertIn('op', d); self.assertGreaterEqual(d['repeat'], 1)


if __name__ == '__main__': unittest.main()
