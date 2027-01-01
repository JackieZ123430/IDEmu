"""iDrive 8: partes que não precisam do firmware."""
import os, struct, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import mgu
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from isolated_run import setUpModule, tearDownModule  # noqa: E402,F401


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
    # console.log e renderer.log reais da issue #30 (Windows, TCG): sem dispositivo de toque, um canal só e nenhuma chamada GL
    LOG = ['[   30.060612][    T1] Run /idemu.sh as init process', '== coding applied 3845', 'toque em ', 'IDEMU-HMI-START', '/ # IDEMU-HB VmRSS: 411708 kB threads=49 up=66.47',
           'IDEMU-HB VmRSS: 620404 kB threads=57 up=368.77'] + ['IDEMU-HB VmRSS: 605208 kB threads=57 up=%d' % (400 + 30 * i) for i in range(6)]
    REN = ['[mguhost] ANGLE EGL 1.5 pronto (tipo 0x3208), RAM 12288 MiB', '[mguhost] QEMU pid 18848, RAM em 0x21959370000', '[mguhost] canal novo pid 216 tid 411 em 0x329ea8000']

    def runtime(self, tmp, console, renderer):
        rt = mgu.MguRuntime(tmp, {'id': 'teste-mgu'}); os.makedirs(rt.logd, exist_ok=True)
        rt.state = 'booting'; rt.t0 = 0; rt.marks = {}; rt.step = 'x'; rt.pct = 95
        for n, l in (('console.log', console), ('renderer.log', renderer)):
            with open(os.path.join(rt.logd, n), 'w', encoding='utf-8') as f: f.write('\n'.join(l) + '\n')
        return rt

    def test_issue_30_logs(self):
        m = mgu.console_milestones(self.LOG); r = mgu.renderer_milestones(self.REN)
        self.assertTrue(m['coding'] and m['hmi_start']); self.assertEqual((m['hmi_exits'], m['touch'], m['dead']), (0, '', {}))
        self.assertEqual(r, {'channels': 1, 'gl': False, 'frame': False}); self.assertEqual(mgu.flat_seconds(m['rss_kb']), 150)
        with tempfile.TemporaryDirectory() as tmp:
            rt = self.runtime(tmp, self.LOG, self.REN); h = rt._hint()
            for part in ('não pediu nada ao EGL', 'toque não existia', 'parada há 150 s'): self.assertIn(part, h)
            with open(os.path.join(rt.logd, 'qemu.log'), 'w') as f: f.write(os.path.expanduser('~') + '/bin/qemu: aviso\n')
            rt.write_diag('teste')
            with open(os.path.join(rt.logd, 'boot-diag.txt'), encoding='utf-8') as f: t = f.read()
            self.assertIn(h, t); self.assertIn('estimativa por tempo', t); self.assertIn('~/bin/qemu', t); self.assertNotIn(os.path.expanduser('~'), t)

    def test_healthy_boot_and_dead_helper(self):
        ren = self.REN + ['[mguhost] ChooseConfig: 4', '[mguhost] superficie 1 2880x960 -> 0x1 err 0', '[mguhost] quadro 1 (exportacao media 0.00 ms)']
        self.assertEqual(mgu.renderer_milestones(ren), {'channels': 1, 'gl': True, 'frame': True})
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn('segundo quadro', self.runtime(tmp, ['toque em /dev/input/event0', 'IDEMU-HMI-START'], ren)._hint())
            self.assertIn('idemuwl', self.runtime(tmp, ['IDEMU-HELPER-EXIT idemuwl status=139 ', 'IDEMU-HMI-START'], self.REN)._hint())

    def test_flat_seconds(self):
        self.assertEqual([mgu.flat_seconds(x) for x in ([], [5], [4, 5], [5, 5, 5])], [0, 0, 0, 60])


@unittest.skipIf(os.name == 'nt', 'precisa de sh')
class GuestHelpersTest(unittest.TestCase):
    """O trecho do guest_boot.sh que sobe os auxiliares, rodado no sh do host com programas falsos."""
    def boot(self, inp, wl):
        with open(os.path.join(mgu.TOOLS, 'guest_boot.sh'), encoding='utf-8') as f: s = f.read()
        s = s[s.index('# auxiliares do IDEmu'):s.index('# pen drive virtual')]
        with tempfile.TemporaryDirectory(dir='/tmp') as t:
            for n, body in (('idemuinput', inp), ('idemuwl', wl)):
                with open(t + '/' + n, 'w') as f: f.write('#!/bin/sh\n' + body.replace('@', t) + '\n')
                os.chmod(t + '/' + n, 0o755)
            s = s.replace('/tmp/', t + '/').replace('/idemu/', t + '/').replace('/sys/class/input', t + '/sys').replace('$i -ge 30', '$i -ge 4')
            r = subprocess.run(['sh', '-c', 'H=/x; XDG_RUNTIME_DIR=%s\n%s\necho fim' % (t, s)], capture_output=True, text=True, timeout=60)
            return r.stdout, r.stderr
    TOUCH = 'mkdir -p @/sys/event7/device; echo cid-touchscreen > @/sys/event7/device/name'
    SOCK = 'exec "%s" -c "import socket,time; s=socket.socket(socket.AF_UNIX); s.bind(\'@/wayland-0\'); time.sleep(%%s)"' % sys.executable

    def test_slow_helpers_are_waited_for(self):
        out, err = self.boot('sleep 2; ' + self.TOUCH + '; sleep 1', 'sleep 2; ' + self.SOCK % 1)
        self.assertIn('toque em /dev/input/event7', out); self.assertNotIn('MISSING', out); self.assertIn('fim\n', out, err)

    def test_dead_and_missing_helpers_are_reported(self):
        out, _ = self.boot('echo sem uinput; exit 1', 'sleep 5')
        m = mgu.console_milestones(out.splitlines())
        self.assertIn('status=1 sem uinput', m['dead']['idemuinput']); self.assertEqual(m['missing'], ['idemuinput', 'idemuwl']); self.assertEqual(m['touch'], '')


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
