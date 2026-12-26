"""No firmware, GPU, sockets or QEMU installation required."""
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from idemu import cic, runtime
from idemu.cic_power import Power
from idemu.cic_cpu import preferred_mask

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cic_patches', ROOT / 'src/cic/better/apply.py')
patches = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patches)


class TestPlacement(unittest.TestCase):
    def test_hybrid_never_expands_existing_mask(self):
        def row(idx, cpu_class, group=0, flags=0):
            return struct.pack('<IIIH6B12x', 32, 0, idx, group, idx, idx, 0, 0, cpu_class, flags)
        data = row(0, 1) + row(1, 1) + row(2, 0) + row(3, 1)
        self.assertEqual(preferred_mask(data, 0b1111), 0b1011)
        self.assertEqual(preferred_mask(data, 0b0111), 0b0011)
        self.assertEqual(preferred_mask(data, 0b0101), 0)
        self.assertEqual(preferred_mask(data + row(4, 1, flags=2), 31), 11)
        self.assertEqual(preferred_mask(data + row(0, 1, group=1), 31), 0)
        self.assertEqual(preferred_mask(data[:-1], 31), 0)
        self.assertEqual(preferred_mask(row(0, 0) + row(1, 0), 3), 0)

class TestDisplay(unittest.TestCase):
    def test_frame_protocol(self):
        def read(seq, writing):
            raw = struct.pack('<5I12x', 0x52464449, seq, 1, 1, writing) + b'rgb'
            return runtime.Runtime.frame_bytes(SimpleNamespace(_map=lambda: raw))
        self.assertEqual(read(4, 4), (4, 1, 1, b'rgb'))
        self.assertEqual(read(4, 0), (4, 1, 1, b'rgb'))
        self.assertIsNone(read(4, 5))
        self.assertIsNone(read(0, 0))

    def test_generation_changed_while_copying(self):
        class Changing(bytearray):
            def __getitem__(self, key):
                value = super().__getitem__(key)
                if isinstance(key, slice):
                    self[4] += 1
                return value
        raw = Changing(struct.pack('<5I12x', 0x52464449, 1, 1, 1, 0) + b'rgb')
        self.assertIsNone(runtime.Runtime.frame_bytes(SimpleNamespace(_map=lambda: raw)))

    def test_split_power_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Power(tmp)
            p.feed(b'STRT_MP: PHMIWrapper::HMIReady\nSTRT_MP: OPERAT')
            p.feed(b'ING STATE REACHED::0\r\n')
            self.assertEqual(p.read(), ('0', True))
            p.feed(b'STRT_MP: PHMIWrapper::HMIReady\n')
            self.assertFalse(p.off)
            p.feed(b'STRT_MP: PHMIWrapper::Shutdown\n')
            self.assertTrue(p.off)

    def test_rotary_ack_separate_from_first_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Power(tmp)
            rt = SimpleNamespace(kind='cic', disp=(1280, 480), _controller_at=None,
                                 zbe=SimpleNamespace(configured=False), _power=p)
            marks = {'HMIReady': 20, 'running': 21}
            def inspect(t):
                with patch.object(runtime.Runtime, 'status', return_value={
                        'state': 'running', 'marks': marks, 'uptime_s': t}):
                    return cic.CicRuntime.status(rt)
            self.assertEqual(inspect(22)['state'], 'booting')
            self.assertTrue(inspect(41)['cic_rotary_warning'])
            rt.zbe.configured = True
            self.assertTrue(inspect(42)['cic_rotary_ready'])
            self.assertEqual(inspect(44)['marks']['controller'], 42)
            self.assertNotIn('controller', marks)
            p.feed(b'STRT_MP: PHMIWrapper::Shutdown\n')
            self.assertFalse(inspect(45)['cic_rotary_ready'])


class TestBetterPatches(unittest.TestCase):
    def test_versioned_upgrade_is_scoped_and_checks_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = 'target/sh4/op_helper.c'
            target = root / name
            target.parent.mkdir(parents=True)
            target.write_bytes(b'v1\r\n')
            delta = root / 'upgrade.patch'
            manifest = {name: [patches.digest('base\n'), patches.digest('v2\n')]}
            (root / 'versions.json').write_text(json.dumps(manifest))
            header = f'--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-v1\n'
            delta.write_text(header + '+wrong\n')
            with patch.dict(patches.UPGRADES, {(name, patches.digest('v1\n')): delta.name}):
                with self.assertRaisesRegex(ValueError, 'invalid result'):
                    patches.prepare(root, root)
                self.assertEqual(target.read_bytes(), b'v1\r\n')
                delta.write_text(header + '+v2\n')
                self.assertEqual(patches.prepare(root, root), 1)
                self.assertEqual(target.read_bytes(), b'v2\n')
                self.assertEqual(patches.prepare(root, root), 0)

    def test_board_matches_release(self):
        versions = json.loads((patches.HERE / 'versions.json').read_text())
        for name in ('cic.c', 'cic_pci.c'):
            path = 'hw/sh4/' + name
            original = (ROOT / 'src/cic' / name).read_text(encoding='utf8')
            delta = (patches.HERE / (name + '.patch')).read_text(encoding='utf8')
            result = patches.apply_hunks(original, delta, path)
            self.assertEqual([patches.digest(original), patches.digest(result)], versions[path])
            self.assertNotIn('cc_texts150', result)
            self.assertNotIn('cic_start_profile', result)

    def test_reapply_and_refuse_drift_before_writing_any_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = {}
            for name in ('a.c', 'b.c'):
                manifest[name] = [patches.digest('old\n'), patches.digest('new\n')]
                (root / name).write_text('old\n')
                (root / (name + '.patch')).write_text(
                    f'--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-old\n+new\n')
            (root / 'versions.json').write_text(json.dumps(manifest))
            (root / 'b.c').write_text('edited\n')
            with self.assertRaises(ValueError):
                patches.prepare(root, root)
            self.assertEqual((root / 'a.c').read_text(), 'old\n')
            (root / 'b.c').write_text('old\n')
            self.assertEqual(patches.prepare(root, root), 2)
            self.assertEqual(patches.prepare(root, root), 0)

if __name__ == '__main__':
    unittest.main()
