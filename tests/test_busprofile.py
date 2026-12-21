import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
import busprofile


class BusProfileTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup)
        self.a = os.path.join(self.t.name, 'a.log'); self.b = os.path.join(self.t.name, 'b.log')
        with open(self.a, 'w') as f:
            for i in range(5): f.write('(%f) can0 1A0#00%02X\n' % (10 + i * 0.1, i))
            f.write('(11.0) can0 6F1#6322F190\n(11.1) can0 663#F162F190AA\nlixo\n')
        with open(self.b, 'w') as f: f.write('(10.0) can0 1A0#0000\n')

    def test_period_and_variation(self):
        e = busprofile.load(self.a)[(0x1A0, False)]
        self.assertEqual(e['n'], 5); self.assertAlmostEqual(busprofile.period_ms(e['ts']), 100, delta=1)
        self.assertIn('cV', busprofile.row((0x1A0, False), e))

    def test_diag_lists_every_ecu_and_who_is_silent(self):
        with open(self.a, 'a') as f: f.write('(12.0) can0 6F1#40023E00\n(12.1) can0 6F1#DF023E00\n')
        d = '\n'.join(busprofile.diag(busprofile.load(self.a)))
        self.assertIn('ECUs 0x40 0x63 0xDF', d); self.assertIn('sem resposta: 0x40', d); self.assertNotIn('resposta: 0x40 0xDF', d)

    def test_diag_and_diff(self):
        d = busprofile.diag(busprofile.load(self.a))
        self.assertTrue(any('ECUs 0x63' in x for x in d)); self.assertTrue(any('0x63' in x and 'resposta' in x for x in d))
        self.assertEqual(sorted(set(busprofile.load(self.a)) - set(busprofile.load(self.b))), [(0x663, False), (0x6F1, False)])


if __name__ == '__main__': unittest.main()
