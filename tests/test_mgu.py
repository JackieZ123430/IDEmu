"""iDrive 8: partes que não precisam do firmware."""
import os, struct, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import mgu


class CpioTest(unittest.TestCase):
    def test_entries_are_aligned_and_terminated(self):
        d = mgu._cpio([('idemu', 0o40755, b''), ('idemu.sh', 0o100755, b'abc')])
        self.assertEqual(d[:6], b'070701')
        self.assertIn(b'TRAILER!!!', d)
        self.assertEqual(len(d) % 4, 0)
        p = d.index(b'idemu.sh\0')
        self.assertEqual(d[(p + 9 + 3) & ~3:((p + 9 + 3) & ~3) + 3], b'abc')


class DtbTest(unittest.TestCase):
    def test_placeholder_for_initrd_end_exists(self):
        d = open(os.path.join(mgu.TOOLS, 'virt_mgu22.dtb'), 'rb').read()
        self.assertIn(struct.pack('>II', 0xdeadbeef, 0xfeedf00d), d)


class AngleTest(unittest.TestCase):
    def test_env_var_wins(self):
        old = os.environ.get('IDEMU_ANGLE'); os.environ['IDEMU_ANGLE'] = '/x/y'
        try: self.assertEqual(mgu.find_angle(), '/x/y')
        finally:
            if old is None: del os.environ['IDEMU_ANGLE']
            else: os.environ['IDEMU_ANGLE'] = old


class BootDiagTest(unittest.TestCase):
    LOG = ['== coding applied 12', 'IDEMU-HMI-START', 'IDEMU-HB VmRSS: 600000 kB threads=57 up=40', 'IDEMU-HB VmRSS: 604460 kB threads=57 up=70',
           'IDEMU-HB VmRSS: 604460 kB threads=57 up=100', 'IDEMU-HB VmRSS: 604460 kB threads=57 up=130', 'IDEMU-HB VmRSS: 604460 kB threads=57 up=160']

    def test_milestones(self):
        m = mgu.console_milestones(self.LOG)
        self.assertTrue(m['coding'] and m['hmi_start']); self.assertEqual(m['hmi_exits'], 0)
        self.assertEqual(m['rss_kb'][-1], 604460)

    def test_hint_reports_flat_rss_and_diag_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = mgu.MguRuntime(tmp, {'id': 'teste-mgu'}); os.makedirs(rt.logd, exist_ok=True)
            rt.state = 'booting'; rt.t0 = 0; rt.marks = {}; rt.step = 'x'; rt.pct = 95
            open(os.path.join(rt.logd, 'console.log'), 'w').write('\n'.join(self.LOG))
            self.assertIn('memória parada em 604460 kB', rt._hint())
            rt.write_diag('teste')
            t = open(os.path.join(rt.logd, 'boot-diag.txt'), encoding='utf-8').read()
            self.assertIn('estimativa por tempo', t); self.assertIn('hmi_start=True', t)


class CommandTest(unittest.TestCase):
    def test_input_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = mgu.MguRuntime(tmp, {'id': 'teste-mgu'})
            sent = []; rt.send_cmd = sent.append
            rt.key(7, 1); rt.key(7, 0); rt.rotor(-2); rt.rotor(0)
            rt.touch(10, 20, True); rt.touch(11, 21, True, True); rt.touch(11, 21, False)
            self.assertEqual(sent, ['k 7 1 0 1', 'k 7 0 0 1', 'r -2', 'd 10 20', 'm 11 21', 'u'])

    def test_status_reports_kind_and_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(tmp + '/logs')
            open(tmp + '/logs/console.log', 'wb').write(b'x IDEMU-HMI-EXIT a\nIDEMU-HMI-EXIT b\n')
            rt = mgu.MguRuntime(tmp, {'id': 'teste-mgu'})
            s = rt.status()
            self.assertEqual((s['kind'], s['disp'], s['hmi_exits']), ('mgu22', [2880, 960], 2))


if __name__ == '__main__':
    unittest.main()
