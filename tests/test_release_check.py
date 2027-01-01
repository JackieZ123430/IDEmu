import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'release'))
import check_release_zip as C                      # noqa: E402


def mkzip(names):
    f = tempfile.NamedTemporaryFile(suffix='.zip', delete=False); f.close()
    with zipfile.ZipFile(f.name, 'w') as z:
        for n in names:
            z.writestr(n, b'x')
    return f.name


class ReleaseCheckTest(unittest.TestCase):
    def run_check(self, names):
        p = mkzip(names)
        try:
            return C.check(p)
        finally:
            os.unlink(p)

    def test_clean_package(self):
        bad, warn = self.run_check(['IDEmu/idemu/mgu7.py', 'IDEmu/idemu/cic.py', 'IDEmu/idemu/most.py', 'IDEmu/bin/qemu-system-arm.exe',
                                    'IDEmu/docs/V850.md', 'IDEmu/python/python312.dll', 'IDEmu/idemu/__init__.py'])
        self.assertEqual((bad, warn), ([], []))

    def test_firmware_dirs_fail(self):
        for n in ('IDEmu/mgu7/guest/rootfs.bin', 'IDEmu/mgu22/x', 'IDEmu/cic/image', 'IDEmu/environments/f30/env.json',
                  'IDEmu/packages/swfl.bin', 'IDEmu/PSdZData/x', 'IDEmu/idemu/environments/a'):
            self.assertTrue(self.run_check([n])[0], n)

    def test_own_source_folders_pass(self):
        bad, warn = self.run_check(['IDEmu/src/mgu22/', 'IDEmu/src/mgu22/usbfake/', 'IDEmu/src/mgu22/usbfake/libudev.map', 'IDEmu/src/cic/a.c'])
        self.assertEqual((bad, warn), ([], []))
        for n in ('IDEmu/src/mgu22/Image', 'IDEmu/src/mgu22/Image.bin', 'IDEmu/src/mgu22/coding.tab', 'IDEmu/x/src/mgu22/a.c', 'IDEmu/src/cic/disk.img'):
            self.assertTrue(self.run_check([n])[0], n)

    def test_images_fail(self):
        for n in ('IDEmu/idemu/shim.img', 'IDEmu/a/disk.qcow2', 'IDEmu/a/x.swfl', 'IDEmu/settings.json'):
            self.assertTrue(self.run_check([n])[0], n)

    def test_shader_dump_is_warning(self):
        bad, warn = self.run_check(['IDEmu/bin/glsl/a.frag', 'IDEmu/bin/shader_index.txt'])
        self.assertEqual(bad, []); self.assertEqual(len(warn), 2)

    def test_exit_code(self):
        p = mkzip(['IDEmu/cic/a'])
        try:
            self.assertEqual(C.main([p]), 1)
        finally:
            os.unlink(p)
        p = mkzip(['IDEmu/idemu/a.py'])
        try:
            self.assertEqual(C.main([p]), 0)
        finally:
            os.unlink(p)


if __name__ == '__main__':
    unittest.main()
