"""Tradução dos shaders do firmware (idemu/shaders.py), com pacotes e tradutor falsos: nada de firmware nos testes."""
import os, sys, tempfile, types, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import shaders


class ShadersTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.d = self.t.name; self.addCleanup(self.t.cleanup)
        self.sw = os.path.join(self.d, 'hmi.swfl'); open(self.sw, 'wb').close()

    def fake_extract(self, path, out, select, progress=None):
        for n, b in (('a_vertex.shd', b'V1'), ('b.shd', b'F1'), ('copy.shd', b'F1'), ('broken.shd', b'X')):
            self.assertTrue(select('opt/hmi/ID5/data/ro/common', n, {}))
            p = os.path.join(out, 'opt/hmi/ID5/data/ro/common', n); os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'wb') as f: f.write(b)
        self.assertFalse(select('x', 'a.png', {}))

    @staticmethod
    def fake_decompile(b):
        if b == b'X': raise ValueError('não suportado')
        return '#version 120', types.SimpleNamespace(vs=b[:1] == b'V'), None

    def run_it(self):
        with mock.patch.object(shaders.swfl, 'extract', self.fake_extract), mock.patch.object(shaders.decomp, 'decompile', self.fake_decompile):
            return shaders.generate({'swfl': {'hmi': self.sw}}, self.d, log=lambda m: None)

    def test_generate(self):
        self.assertFalse(shaders.ready(self.d))
        self.assertEqual(self.run_it(), (2, 3))                       # o repetido conta uma vez; o que falha não derruba o resto
        self.assertTrue(shaders.ready(self.d)); d, idx = shaders.paths(self.d)
        self.assertEqual(sorted(x.split('.')[-1] for x in os.listdir(d)), ['done', 'frag', 'txt', 'vert'])
        with open(idx) as f: L = f.read().splitlines()
        self.assertEqual(len(L), 3); self.assertTrue(all(x.split(' ')[1].startswith('common/') for x in L))
        self.assertEqual([x for x in os.listdir(self.d) if x.startswith('glsl-')], [])

    def test_new_version_regenerates(self):
        self.run_it()
        with mock.patch.object(shaders, 'VERSION', 'x'): self.assertFalse(shaders.ready(self.d))

    def test_no_packages(self):
        self.assertIsNone(shaders.generate({'swfl': {'hmi': '/nao/existe'}}, self.d)); self.assertIsNone(shaders.generate({}, self.d))


if __name__ == '__main__': unittest.main()
