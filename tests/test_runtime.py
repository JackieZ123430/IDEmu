import os as _os, unittest as _ut
if _os.name == 'nt': raise _ut.SkipTest('regrava o quadro já mapeado em memória e usa sockets unix (macOS/Linux)')
"""Runtime (idemu/runtime.py) sem QEMU: console do guest, QMP, quadro de vídeo, snapshot e a sequência de boot contra um QNX falso.

Nada aqui depende de tempo de parede: espera-se sempre por uma condição, com um limite folgado que só é atingido quando algo quebrou."""
import json
import os
import re
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from idemu import ipc, runtime  # noqa: E402

LIMIT = 30


def wait_for(cond, timeout=LIMIT):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return bool(cond())


def recv_until(s, needle):
    s.settimeout(LIMIT)
    buf = b''
    while needle not in buf:
        d = s.recv(4096)
        if not d:
            break
        buf += d
    return buf


class Proc(object):
    """Processo falso (QEMU/glhost)."""
    pid = 0

    def __init__(self, code=None):
        self.returncode, self.log = code, []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.log.append('terminate')

    def wait(self, t=None):
        self.log.append('wait')
        return 0

    def kill(self):
        self.log.append('kill')


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='rt')
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for k in [k for k in os.environ if k.startswith('IDEMU_')]:
            del os.environ[k]
        self.rt = self.make()

    def make(self, **env):
        rt = runtime.Runtime(os.path.join(self.dir, 'env'), dict({'id': 'e1'}, **env), run_root=os.path.join(self.dir, 'run'))
        for d in (rt.ctl, rt.img, rt.logd):
            os.makedirs(d, exist_ok=True)
        rt.t0 = time.time()
        self.addCleanup(rt.stop)
        return rt

    def images(self, rt=None):
        for n in ('boot.ifs', 'sda.img', 'sdb.img', 'shim.img'):
            with open(os.path.join((rt or self.rt).img, n), 'wb') as f:
                f.write(b'x' * 512)

    def binaries(self):
        """QEMU e glhost de mentira: a chave do snapshot faz stat dos dois (bin/ não vai no repositório)."""
        out = []
        for attr in ('QEMU_ARM', 'GLHOST'):
            p = os.path.join(self.dir, attr)
            with open(p, 'wb') as f:
                f.write(b'b')
            m = mock.patch.object(runtime, attr, p)
            m.start()
            self.addCleanup(m.stop)
            out.append(p)
        return out

    def frame(self, seq, w=4, h=2, busy=0, magic=0x52464449, rgb=None, pad=0):
        """Escreve o quadro como o renderizador faz, no mesmo arquivo."""
        data = struct.pack('<IIIII', magic, seq, w, h, busy) + bytes(12) + (rgb or bytes(range(w * h * 3))) + bytes(pad)
        with open(self.rt.frame_path, 'wb') as f:
            f.write(data)


class Muxes(Case):
    def mux(self, uart):
        path = ipc.addr(self.rt.run, 'shell.sock')
        m = runtime.ShellMux(uart, path)
        m.start()
        self.addCleanup(m.close)
        return m, path

    def client(self, m, path, n):
        c = ipc.connect(path, LIMIT)
        self.addCleanup(c.close)
        self.assertTrue(wait_for(lambda: len(m.clients) == n))
        return c

    def test_shell_mux_shares_one_uart(self):
        uart = ipc.addr(self.rt.run, 'ser2.sock')
        srv = ipc.listen(uart)
        self.addCleanup(srv.close)
        m, path = self.mux(uart)
        srv.settimeout(LIMIT)
        guest, _ = srv.accept()
        self.addCleanup(guest.close)
        self.assertTrue(wait_for(lambda: m.up))
        a, b = self.client(m, path, 1), self.client(m, path, 2)
        a.sendall(b'ls\n')
        self.assertEqual(recv_until(guest, b'\n'), b'ls\n')
        guest.sendall(b'bin lib\n')
        self.assertEqual((recv_until(a, b'\n'), recv_until(b, b'\n')), (b'bin lib\n', b'bin lib\n'))
        self.assertIn('bin lib', ''.join(m.tail))
        a.close()                                            # um cliente que sai não derruba o outro
        self.assertTrue(wait_for(lambda: len(m.clients) == 1))
        guest.sendall(b'etc\n')
        self.assertEqual(recv_until(b, b'\n'), b'etc\n')
        m.close()                                            # parar o ambiente encerra as sessões abertas
        self.assertEqual(recv_until(b, b'nunca'), b'')
        self.assertEqual(recv_until(guest, b'nunca'), b'')

    def test_console_mux_feed_and_write(self):
        got = []
        path = ipc.addr(self.rt.run, 'shell.sock')
        m = runtime.ConsoleMux(path, got.append)
        m.start()
        self.addCleanup(m.close)
        c = self.client(m, path, 1)
        m.feed(b'# ')
        self.assertEqual(recv_until(c, b'# '), b'# ')
        c.sendall(b'pidin\n')
        self.assertTrue(wait_for(lambda: b''.join(got) == b'pidin\n'))
        c.close()
        self.assertTrue(wait_for(lambda: not m.clients))
        m.feed(b'ok')                                        # sem clientes: só guarda no histórico
        self.assertEqual(''.join(m.tail), '# ok')


class QmpClient(Case):
    def serve(self, replies):
        """Monitor falso: saudação, e uma lista de linhas por comando recebido."""
        path = ipc.addr(self.rt.run, 'qmp.sock')
        srv = ipc.listen(path)
        self.addCleanup(srv.close)
        self.cmds = []

        def run():
            c, _ = srv.accept()
            f = c.makefile('r')
            c.sendall(b'{"QMP": {}}\n')
            for lines in [['{"return": {}}']] + replies:
                self.cmds.append(json.loads(f.readline()))
                c.sendall(''.join(x + '\n' for x in lines).encode())
            f.close()
            c.close()
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.addCleanup(t.join, LIMIT)
        q = runtime.Qmp(path, LIMIT)
        self.addCleanup(q.close)
        return q

    def test_commands_events_and_errors(self):
        q = self.serve([['{"event": "STOP"}', '{"return": {"status": "running"}}'], ['{"error": {"desc": "nope"}}']])
        self.assertEqual(q.cmd('query-status', a=1), {'status': 'running'})        # eventos assíncronos no meio são ignorados
        with self.assertRaisesRegex(RuntimeError, 'cont: nope'):
            q.cmd('cont')
        self.assertEqual([c['execute'] for c in self.cmds], ['qmp_capabilities', 'query-status', 'cont'])
        self.assertEqual(self.cmds[1]['arguments'], {'a': 1})

    def test_qemu_gone_is_an_error_not_a_hang(self):
        q = self.serve([])
        with self.assertRaises((RuntimeError, OSError)):
            q.cmd('query-status')


class Video(Case):
    def test_no_frame_yet(self):
        self.assertEqual((self.rt.frame_seq(), self.rt.frame_bytes(), self.rt.screen_png()), (0, None, (None, 0)))

    def test_frame_and_png(self):
        self.frame(7)
        self.assertEqual(self.rt.frame_seq(), 7)
        self.assertEqual(self.rt.frame_bytes(), (7, 4, 2, bytes(range(24))))
        png, seq = self.rt.screen_png()
        self.assertEqual(seq, 7)
        chunks, o = {}, 8
        while o < len(png):
            n, t = struct.unpack_from('>I4s', png, o)
            body = png[o + 8:o + 8 + n]
            self.assertEqual(struct.unpack_from('>I', png, o + 8 + n)[0], zlib.crc32(t + body) & 0xffffffff)
            chunks[t] = body
            o += 12 + n
        self.assertEqual(struct.unpack('>II', chunks[b'IHDR'][:8]), (4, 2))
        self.assertEqual(zlib.decompress(chunks[b'IDAT']), b'\0' + bytes(range(12)) + b'\0' + bytes(range(12, 24)))
        self.assertIs(self.rt.screen_png()[0], png)                               # mesmo quadro: não recomprime

    def test_bigger_surface_is_remapped(self):
        self.frame(1)
        self.assertEqual(self.rt.frame_bytes()[1:3], (4, 2))
        os.unlink(self.rt.frame_path)
        self.frame(2, w=8, h=4)
        self.assertEqual(self.rt.frame_bytes(), (2, 8, 4, bytes(range(96))))

    def test_invalid_or_truncated_frames(self):
        self.frame(3, magic=0x11111111)
        self.assertEqual((self.rt.frame_seq(), self.rt.frame_bytes()), (0, None))
        self.frame(3, w=100, h=100, rgb=b'abc')                                   # cabeçalho promete mais do que o arquivo tem
        self.assertIsNone(self.rt.frame_bytes())
        with open(self.rt.frame_path, 'wb') as f:
            f.write(b'DI')
        self.assertEqual((self.rt.frame_seq(), self.rt.frame_bytes()), (0, None))

    def test_frame_being_written(self):
        self.frame(3, busy=4)
        self.assertIsNone(self.rt.frame_bytes())                                  # escrita que não termina: sem quadro agora, em vez de travar ou dar erro
        self.assertEqual(self.rt.screen_png(), (None, 0))
        self.frame(4, busy=4, pad=1)
        self.assertEqual(self.rt.frame_bytes()[0], 4)

    def test_fps_counts_new_frames_of_the_last_seconds(self):
        self.frame(10)
        self.rt.frame_seq()
        self.assertEqual(self.rt._fps(), 0)                                       # o primeiro quadro visto não é "novo"
        with mock.patch.object(runtime.time, 'time', return_value=1000.0):
            self.frame(40, pad=1)
            self.rt.frame_seq()
            self.assertEqual(self.rt._fps(), 10.0)
        with mock.patch.object(runtime.time, 'time', return_value=1003.0):
            self.assertEqual(self.rt._fps(), 0)


class Input(Case):
    def test_lines_sent_to_the_renderer(self):
        s = ipc.dgram_bind(ipc.addr(self.rt.ctl, 'input.sock'))
        self.addCleanup(s.close)
        s.settimeout(LIMIT)
        self.rt.key(runtime.KEYS['MENU'], 1)
        self.rt.rotor(-3)
        self.rt.rotor(0)                                                          # nada a mandar
        self.rt.rotor(2)
        self.assertEqual([s.recv(200) for _ in range(3)], [b'1 1 1', b'2 14 3', b'2 13 2'])
        for args, st in (((100, 50, True), 1), ((101, 50, True, True), 2), ((101, 50, False), 3)):
            self.rt.touch(*args)
            f = [int(x) for x in s.recv(200).split()]
            self.assertEqual((f[0], f[1], f[2] & 0xffff, f[2] >> 16), (40, st, args[0], 50))


class Snapshot(Case):
    def setUp(self):
        Case.setUp(self)
        self.images()
        self.binaries()
        p = mock.patch.object(ipc, 'IS_WIN', False)                               # no Windows o boot rápido é opcional
        if ipc.IS_WIN:
            os.environ['IDEMU_FASTBOOT'] = '1'
        else:
            p.start()
            self.addCleanup(p.stop)

    def save(self, key):
        os.makedirs(self.rt.snap_dir, exist_ok=True)
        with open(os.path.join(self.rt.snap_dir, 'key.json'), 'w') as f:
            json.dump({'key': key}, f)

    def test_key_follows_everything_the_snapshot_embeds(self):
        k = self.rt.snapshot_key()
        self.assertEqual(self.rt.snapshot_key(), k)
        self.save(k)
        self.assertTrue(self.rt.snapshot_valid())
        with mock.patch.dict(os.environ, {'IDEMU_CPU': 'outra'}):
            self.assertFalse(self.rt.snapshot_valid())
        with open(os.path.join(self.rt.img, 'shim.img'), 'ab') as f:               # recodificou: o snapshot antigo tem a codificação velha
            f.write(b'y')
        self.assertFalse(self.rt.snapshot_valid())
        os.unlink(os.path.join(self.rt.img, 'sda.img'))
        self.assertFalse(self.rt.snapshot_valid())

    def test_same_size_image_with_new_date_invalidates(self):
        self.save(self.rt.snapshot_key())
        os.utime(os.path.join(self.rt.img, 'shim.img'), (1000, 1000))
        self.assertFalse(self.rt.snapshot_valid())

    def test_damaged_info_and_drop(self):
        self.assertEqual(self.rt.snapshot_info(), {'valid': False, 'size': 0, 'enabled': True})
        self.save('x')
        with open(os.path.join(self.rt.snap_dir, 'key.json'), 'w') as f:
            f.write('{')
        i = self.rt.snapshot_info()
        self.assertEqual((i['valid'], i['size']), (False, 1))
        self.rt.drop_snapshot()
        self.assertFalse(os.path.exists(self.rt.snap_dir))
        self.rt.drop_snapshot()

    def test_enabled(self):
        self.assertFalse(self.make(fast_boot=False).fast_boot_enabled())
        os.environ['IDEMU_NO_SNAPSHOT'] = '1'
        self.assertFalse(self.rt.fast_boot_enabled())

    # --- gravação
    def prepare_save(self, migrate):
        rt = self.rt
        os.makedirs(rt.snap_dir)
        self.log = log = []
        for n in ('vm.bin.tmp', 'gl.rec.tmp'):
            with open(os.path.join(rt.snap_dir, n), 'w') as f:
                f.write(n)
        open(os.path.join(rt.ctl, 'glrec.done'), 'w').close()
        rt._drain = lambda t, early=False: b''
        rt.stop_ev.set()                                                          # pula a espera pelo HMI quieto

        class Q(object):
            def cmd(self, name, **a):
                log.append(name)
                return migrate if name == 'query-migrate' else {}

            def close(self):
                pass
        rt.qmp = Q()
        rt.v850 = mock.Mock()
        rt.v850.bridge.hold = lambda on: log.append('hold %s' % on)
        rt.v850.export_state.return_value = {'s': 1}
        rt._boot_key = 'k-do-boot'

    def test_save_order_and_files(self):
        self.prepare_save({'status': 'completed'})
        self.rt._save_snapshot()
        self.assertEqual(self.log, ['hold True', 'stop', 'migrate-set-parameters', 'migrate', 'query-migrate', 'cont', 'hold False'])
        self.assertEqual(sorted(os.listdir(self.rt.snap_dir)), ['gl.rec', 'host.json', 'key.json', 'vm.bin'])
        with open(os.path.join(self.rt.snap_dir, 'host.json')) as f:
            self.assertEqual(json.load(f), {'v850': {'s': 1}})
        with open(os.path.join(self.rt.snap_dir, 'key.json')) as f:
            self.assertEqual(json.load(f)['key'], 'k-do-boot')                    # a chave das imagens deste boot, não a de agora

    def test_failed_save_resumes_the_guest_and_is_not_valid(self):
        self.prepare_save({'status': 'failed', 'error-desc': 'disco cheio'})
        with self.assertRaisesRegex(RuntimeError, 'disco cheio'):
            self.rt._save_snapshot()
        self.assertEqual(self.log[-2:], ['cont', 'hold False'])
        self.assertFalse(os.path.exists(os.path.join(self.rt.snap_dir, 'key.json')))


class Lifecycle(Case):
    def test_start_needs_every_image(self):
        self.images()
        os.unlink(os.path.join(self.rt.img, 'sdb.img'))
        with self.assertRaisesRegex(RuntimeError, 'sdb.img'):
            self.rt.start()
        self.assertEqual(self.rt.state, 'stopped')

    def test_start_runs_one_boot(self):
        self.images()
        go, boots = threading.Event(), []
        self.addCleanup(go.set)
        self.rt._boot = lambda: (boots.append(self.rt.want_cold), go.wait(LIMIT))
        stale = os.path.join(self.rt.run, 'velho')
        open(stale, 'w').close()
        self.rt.start(cold=True)
        self.rt.start()                                                            # já está subindo
        self.assertTrue(wait_for(lambda: boots))
        self.assertEqual((boots, self.rt.state, os.path.exists(stale)), ([True], 'booting', False))
        self.assertEqual(self.rt.status()['boot_step'], 'Iniciando')

    def test_no_process_is_born_after_stop(self):
        self.rt.stop()
        with mock.patch.object(runtime.subprocess, 'Popen') as popen, self.assertRaises(runtime.BootStopped):
            self.rt._spawn('q', ['x'])
        popen.assert_not_called()

    def test_spawned_process_is_killed_by_stop(self):
        p = self.rt._spawn('q', [sys.executable, '-c', 'import time; time.sleep(600)'])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        self.assertIs(self.rt.q, p)
        self.assertFalse(self.rt._dead())
        self.rt.stop()
        self.assertIsNotNone(p.poll())
        self.assertEqual((self.rt.q, self.rt.state), (None, 'stopped'))

    def test_stubborn_process_is_killed_and_services_closed(self):
        p = Proc()
        p.wait = mock.Mock(side_effect=runtime.subprocess.TimeoutExpired('q', 5))
        gps, can = mock.Mock(spec=['stop']), mock.Mock(spec=['stop'])
        gps.stop.side_effect = RuntimeError('x')                                   # um serviço que falha ao parar não impede os outros
        self.rt.q, self.rt.gps, self.rt.can = p, gps, can
        self.rt.stop()
        self.assertEqual(p.log, ['terminate', 'kill'])
        can.stop.assert_called_once_with()
        self.assertIsNone(self.rt.can)

    def test_dead_child_is_reported(self):
        self.rt.gl, self.rt.q = Proc(), Proc(code=3)
        self.assertTrue(self.rt._dead())
        self.assertEqual((self.rt.state, self.rt.err), ('error', 'QEMU encerrou (código 3)'))

    def boot(self, resume=None, cold=None, valid=True):
        rt, log = self.rt, []
        rt.want_cold = False
        rt.fast_boot_enabled = lambda: True
        rt.snapshot_valid = lambda: valid
        rt._boot_resume = lambda: (log.append('resume'), resume and resume())
        rt._boot_cold = lambda: (log.append('cold'), cold and cold())
        rt._boot()
        return log

    def test_fast_boot_falls_back_to_a_full_one(self):
        def bad():
            raise RuntimeError('snapshot ruim')
        os.makedirs(self.rt.snap_dir)
        self.assertEqual(self.boot(resume=bad), ['resume', 'cold'])
        self.assertFalse(os.path.exists(self.rt.snap_dir))
        self.assertTrue(any('snapshot ruim' in s for s in self.rt.con))
        self.assertNotEqual(self.rt.state, 'error')

    def test_boot_choice(self):
        self.assertEqual(self.boot(), ['resume'])
        self.assertEqual(self.boot(valid=False), ['cold'])

    def test_boot_error_is_shown(self):
        def bad():
            raise ValueError('quebrou')
        self.assertEqual(self.boot(cold=bad, valid=False), ['cold'])
        self.assertEqual((self.rt.state, self.rt.err), ('error', 'ValueError: quebrou'))
        self.assertEqual(self.rt.status()['error'], 'ValueError: quebrou')

    def test_stop_during_boot_is_not_an_error(self):
        def stopped():
            self.rt.stop()
            raise OSError('socket fechado')
        self.assertEqual(self.boot(resume=stopped), ['resume'])                    # nem erro, nem boot completo depois do "parar"
        self.assertEqual((self.rt.state, self.rt.err), ('stopped', None))

    def test_marks_keep_the_first_time(self):
        self.rt._mark('a')
        first = self.rt.marks['a']
        self.rt.t0 -= 100
        self.rt._mark('a')
        self.rt._mark('b')
        self.assertEqual(self.rt.marks['a'], first)
        with open(os.path.join(self.rt.logd, 'boot-timing.json')) as f:
            self.assertEqual(json.load(f), self.rt.marks)

    def test_status_when_stopped(self):
        s = self.make(net={'ssh_port': 1, 'can_port': 2, 'gps_port': 3}).status()
        self.assertEqual((s['state'], s['uptime_s'], s['ports'], s['frame_seq']), ('stopped', 0, {'ssh': 1, 'can': 2, 'gps': 3}, 0))
        json.dumps(s)


class Launch(Case):
    def launch(self, **kw):
        self.images()
        spawned = {}

        def spawn(attr, args, **k):
            spawned[attr] = (args, k.get('env'))
            for f in (k.get('stdout'),):
                f.close()
        self.rt._spawn = spawn
        ready = mock.patch.object(ipc, 'ready', return_value=True)
        with ready, mock.patch.object(runtime, 'Qmp') as qmp:
            sers = self.rt._launch(**kw)
        self.assertIs(self.rt.qmp, qmp.return_value)
        self.assertEqual(len(set(sers)), 3)
        return spawned

    def test_cold(self):
        s = self.launch(record=True)
        args, env = s['q']
        line = ' '.join(args)
        for want in ('boot.ifs,addr=0x80100000', 'sda.img,addr=0x60000000', 'sdb.img,addr=0x01000000', 'shim.img,addr=0x7f000000'):
            self.assertIn(want, line)
        self.assertEqual(args.count('-serial'), 4)                                  # a ordem dos seriais é a das UARTs do guest
        self.assertNotIn('-incoming', args)
        self.assertTrue(s['gl'][1]['GLHOST_RECORD'].endswith('gl.rec.tmp'))
        self.assertNotIn('GLHOST_REPLAY', s['gl'][1])
        self.assertEqual(env['OMAP5_GLSOCK'], s['gl'][1]['GLHOST_SOCK'])            # QEMU e renderizador no mesmo ponto

    def test_resume(self):
        s = self.launch(resume=True)
        args = s['q'][0]
        self.assertIn('-S', args)
        self.assertTrue(args[args.index('-incoming') + 1].endswith('vm.bin'))
        self.assertFalse([a for a in args if a.startswith('loader')])               # a memória vem do snapshot, não das imagens
        self.assertTrue(s['gl'][1]['GLHOST_REPLAY'].endswith('gl.rec'))

    def test_shim_address(self):
        self.assertEqual(self.rt._shim_addr(), (0x7e000000, 65536))                 # sem imagem: o endereço antigo
        for sectors, want in ((30720, (0x7f000000, 30720)), (65536, (0x7e000000, 65536))):
            with open(os.path.join(self.rt.img, 'shim.img'), 'wb') as f:
                f.truncate(sectors * 512)
            self.assertEqual(self.rt._shim_addr(), want)


class FakeQnx(object):
    """Console do guest: responde a cada comando com o eco e o código de saída; o boot.sh anuncia as fases."""
    def __init__(self, sock, on_boot, mute=()):
        self.s, self.on_boot, self.mute, self.cmds = sock, on_boot, mute, []
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        buf = b''
        try:
            while True:
                d = self.s.recv(4096)
                if not d:
                    return
                buf += d
                while b'\n' in buf:
                    ln, buf = buf.split(b'\n', 1)
                    ln = ln.decode()
                    m = re.search(r'^(.*); echo (IDEMU_OK\d+)_\$\?$', ln)
                    if not m:
                        self.s.sendall(b'\r\n# ')
                        continue
                    self.cmds.append(m.group(1))
                    self.s.sendall(ln.encode() + b'\r\n')                            # eco do tty: contém o marcador, mas não o código
                    if 'boot.sh' in ln:
                        self.on_boot(self.s)
                    self.s.sendall(b'%s_0\r\n# ' % m.group(2).encode())
        except OSError:
            pass


class Console(Case):
    def pair(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.setblocking(False)
        self.rt.cons, self.rt.conlog = a, open(os.path.join(self.rt.logd, 'console.log'), 'wb')
        self.addCleanup(self.rt.conlog.close)
        return b

    def test_sh_waits_for_the_exit_code_not_the_echo(self):
        guest, out = self.pair(), []
        t = threading.Thread(target=lambda: out.append(self.rt._sh('mount x', LIMIT)), daemon=True)
        t.start()
        guest.sendall(recv_until(guest, b'\n'))                                      # o tty ecoa a linha, com o marcador, bem antes de o comando acabar
        self.assertTrue(wait_for(lambda: any('IDEMU_OK1_$?' in x for x in self.rt.con)))
        t.join(0.1)
        self.assertEqual(out, [])
        guest.sendall(b'IDEMU_OK1_1\r\n')
        t.join(LIMIT)
        self.assertIn('IDEMU_OK1_1', out[0])

    def test_sh_uses_a_new_marker_each_time(self):
        FakeQnx(self.pair(), None)
        out = self.rt._sh('ls /fs', LIMIT)
        self.assertRegex(out, r'IDEMU_OK1_0')
        self.assertRegex(self.rt._sh('ls', LIMIT), r'IDEMU_OK2_0')                   # marcador novo a cada comando
        self.assertTrue(any('IDEMU_OK1_0' in x for x in self.rt.con))
        with open(os.path.join(self.rt.logd, 'console.log'), 'rb') as f:
            self.assertIn(b'IDEMU_OK2_0', f.read())

    def test_closed_console_ends_the_read(self):
        self.pair().close()
        self.assertEqual(self.rt._drain(LIMIT), b'')                                 # QEMU fechou o serial: volta na hora

    def test_sh_gives_up(self):
        self.pair()
        self.assertEqual(self.rt._sh('trava', 0.05), '')
        self.rt.q = Proc(code=1)
        self.assertEqual(self.rt._sh('morto', LIMIT), '')                            # QEMU morto: não espera o prazo

    def test_guest_alive_ignores_the_echo(self):
        srv = ipc.listen(ipc.addr(self.rt.run, 'shell.sock'))
        self.addCleanup(srv.close)
        answer = []

        def shell():
            for _ in range(2):
                c, _a = srv.accept()
                ln = recv_until(c, b'\n')
                c.sendall(ln)
                if answer:
                    c.sendall(ln.replace(b'echo ', b'').replace(b'""', b''))
                recv_until(c, b'nunca')
                c.close()
        t = threading.Thread(target=shell, daemon=True)
        t.start()
        self.assertFalse(self.rt._guest_alive(0.6))                                   # só o eco do tty: o shell não rodou nada
        answer.append(1)
        self.assertTrue(self.rt._guest_alive(LIMIT))
        t.join(LIMIT)


class ColdBoot(Console):
    """_boot_cold inteiro contra o QNX falso, da espera pelo prompt até "em execução"."""
    def boot(self, on_boot, record=False):
        rt = self.rt
        self.images()
        srv = ipc.listen(ipc.addr(rt.run, 'ser.sock'))
        self.addCleanup(srv.close)
        self.qnx = []

        def guest():
            c, _ = srv.accept()
            self.addCleanup(c.close)
            self.qnx.append(FakeQnx(c, on_boot))
        threading.Thread(target=guest, daemon=True).start()
        rt.fast_boot_enabled = lambda: record
        rt.snapshot_key = lambda: 'k'
        rt._launch = lambda **k: (ipc.addr(rt.run, 'ser.sock'), 'ser2', 'ser1')
        rt._start_services = lambda *a: None
        rt._profile = lambda: None
        rt.q, rt.gl = Proc(), Proc()
        rt.state, rt._lastseq = 'booting', None
        t = threading.Thread(target=rt._boot_cold, daemon=True)
        t.start()
        self.addCleanup(t.join, LIMIT)
        self.addCleanup(rt.stop_ev.set)
        return t

    def stages(self, sock):
        self.frame(5)
        for s in ('services', 'hmi', 'up'):
            sock.sendall(b'IDEMU_STAGE %s\r\n' % s.encode())

    def test_reaches_running_when_the_home_screen_is_drawn(self):
        self.boot(self.stages)
        self.assertTrue(wait_for(lambda: 'stage_up' in self.rt.marks))
        self.assertEqual(self.rt.state, 'booting')                                    # HMI no ar mas sem quadros novos: ainda não está pronto
        self.assertTrue(wait_for(lambda: self.rt._lastseq == 5))
        self.frame(50)
        self.assertTrue(wait_for(lambda: self.rt.state == 'running'))
        self.assertEqual((self.rt.pct, self.rt.boot_kind), (100, 'cold'))
        self.assertLessEqual({'console', 'prompt', 'stage_services', 'stage_hmi', 'stage_up', 'ready', 'running'}, set(self.rt.marks))
        cmds = self.qnx[0].cmds
        mounts = [i for i, c in enumerate(cmds) if c.startswith('mount')]
        self.assertEqual(len(mounts), 3)
        self.assertLess(max(i for i, c in enumerate(cmds) if c.startswith(('devb-ram', 'waitfor'))), mounts[0])      # discos antes de montar
        self.assertIn('boot.sh', cmds[-1])

    def test_failed_snapshot_does_not_block_the_boot(self):
        saved = []

        def save():
            saved.append(self.rt.state)
            raise RuntimeError('sem espaço')
        self.rt._save_snapshot = save
        self.boot(self.stages, record=True)
        self.assertTrue(wait_for(lambda: 'stage_up' in self.rt.marks and self.rt._lastseq == 5))
        self.frame(50)
        self.assertTrue(wait_for(lambda: self.rt.state == 'running'))
        self.assertEqual(saved, ['booting'])
        self.assertTrue(any('sem espaço' in s for s in self.rt.con))

    def test_qemu_dying_ends_the_boot(self):
        def die(sock):
            self.rt.q.returncode = 1
        t = self.boot(die)
        t.join(LIMIT)
        self.assertFalse(t.is_alive())
        self.assertEqual((self.rt.state, self.rt.err), ('error', 'QEMU encerrou (código 1)'))


class Resume(Case):
    def prepare(self, alive=True):
        rt = self.rt
        os.makedirs(rt.snap_dir)
        with open(os.path.join(rt.snap_dir, 'host.json'), 'w') as f:
            json.dump({'v850': {'x': 1}}, f)
        srv = ipc.listen(ipc.addr(rt.run, 'ser.sock'))
        self.addCleanup(srv.close)
        states, self.log = ['inmigrate', 'inmigrate', 'paused'], []

        def cmd(name, **a):
            self.log.append(name)
            return {'status': states.pop(0)} if name == 'query-status' else {}
        rt.qmp = mock.Mock(cmd=cmd)
        rt._launch = lambda **k: (self.log.append(k), (ipc.addr(rt.run, 'ser.sock'), 's2', 's1'))[1]
        rt._start_services = lambda s2, s1, host: self.log.append(host)
        rt._profile = lambda: None
        rt._guest_alive = lambda t: alive
        rt.state = 'booting'
        p = mock.patch.object(ipc, 'ready', return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def test_services_are_restored_before_the_cpu_runs(self):
        self.prepare()
        self.rt._drain = lambda t: self.rt.stop_ev.set()
        self.rt._boot_resume()
        self.assertEqual(self.log, [{'resume': True}] + ['query-status'] * 3 + [{'v850': {'x': 1}}, 'cont'])
        self.assertEqual((self.rt.state, self.rt.boot_kind, self.rt.pct), ('running', 'fast', 100))

    def test_silent_guest_is_rejected(self):
        self.prepare(alive=False)
        with self.assertRaisesRegex(RuntimeError, 'não respondeu'):
            self.rt._boot_resume()
        self.assertNotEqual(self.rt.state, 'running')


class Services(Case):
    def test_failure_of_one_service_is_logged(self):
        with mock.patch('idemu.canbus.CanBus', side_effect=OSError('porta ocupada')):
            self.rt._start_sim()
        self.assertTrue(any('porta ocupada' in s for s in self.rt.con))
        self.assertIsNone(self.rt.can)

    def test_services_wire_the_car_to_the_hmi(self):
        rt = self.make(net={'can_port': 11, 'gps_port': 12})
        rt.ser4 = 's4'
        with mock.patch('idemu.canbus.CanBus') as can, mock.patch('idemu.gps.GpsSim') as gps, mock.patch('idemu.v850.V850Link') as link, \
                mock.patch.object(runtime.mapsvc, 'MapService') as mp, mock.patch.object(runtime, 'ShellMux'), mock.patch.object(runtime.catalog, 'load_settings', return_value={}), \
                mock.patch('idemu.sshbridge.SshBridge') as ssh:
            ssh.return_value.start.return_value = (True, 'ok')
            rt._start_services('s2', 's1', {'v850': {'x': 1}})
            car = link.return_value.bridge.car
            self.assertEqual([c[0] for c in link.return_value.method_calls][:2], ['import_state', 'start'])      # o estado salvo entra antes de o enlace falar com o guest
            self.assertIs(car.gps, gps.return_value)
            self.assertIs(car.map, mp.return_value)
            car.attach_can.assert_called_once_with(can.return_value)
            self.assertEqual((can.call_args[1]['tcp_port'], gps.call_args[1]['tcp_port']), (11, 12))
            rt.stop()
            self.assertIsNone(rt.can)

    def test_simulators_start_once(self):
        with mock.patch('idemu.canbus.CanBus') as can, mock.patch('idemu.gps.GpsSim') as gps:
            self.rt._start_sim()
            self.rt._start_sim()
        self.assertEqual((can.call_count, gps.call_count), (1, 1))
        self.assertIs(gps.call_args[1]['can'], can.return_value)

    def test_data_channel_sends_only_the_newest_of_each_id(self):
        path = ipc.addr(self.rt.run, 'ser1.sock')
        srv = ipc.listen(path)
        self.addCleanup(srv.close)
        can, gps = mock.Mock(), mock.Mock()
        d = runtime.DataChannel(path, can, gps, self.rt)
        frame, nmea = d._frame, d._nmea
        self.rt.state = 'running'
        for v in (b'\x01', b'\x02'):
            frame(0, 0x130, v, False, 'n', 'tx')
        frame(0, 0x1B4, b'\xff', False, 'n', 'tx')
        nmea('$GPRMC,1\r\n')
        nmea('$GPRMC,2\r\n')
        d.start()
        self.addCleanup(d.close)
        can.on_frame.assert_called_once()
        gps.on_nmea.assert_called_once()
        srv.settimeout(LIMIT)
        c, _ = srv.accept()
        self.addCleanup(c.close)
        self.assertEqual(sorted(recv_until(c, b'$GPRMC,2\n').decode().split('\n')), ['', 'C 130 02', 'C 1B4 ff', 'G $GPRMC,2'])


if __name__ == '__main__':
    unittest.main()
