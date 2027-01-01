"""Ponte MOST do canal 25 (idemu/most.py): enquadramento, fila de envio, estado do boot rápido e valores do carro virtual. Sem guest e sem UART."""
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from idemu import mapsvc, most  # noqa: E402

M = most.MostMessage


class Link(object):
    """Enlace falso: guarda o que iria ao guest."""
    bridge_auto = True
    t0 = 0.0

    def __init__(self):
        self.sent, self.logs, self.written, self.registered = [], [], [], []
        self.cv = threading.Condition()

    def log(self, s):
        self.logs.append(s)

    def send(self, chan, payload, flags=0):
        with self.cv:
            self.sent.append((chan, bytes(payload)))
            self.cv.notify_all()

    def conn_write(self, conn, data):
        self.written.append((conn, bytes(data)))

    def sb_register(self, *a):
        self.registered.append(a)

    def wait_sent(self, n, timeout=20):
        with self.cv:
            return self.cv.wait_for(lambda: len(self.sent) >= n, timeout)

    def most(self):
        """Telegramas MOST enviados (mensagem 4 da ponte), decodificados."""
        return [M.parse(p, 24) for _, p in self.sent if struct.unpack_from('<H', p, 6)[0] == 4]


class Can(object):
    def __init__(self, **v):
        self.v = v

    def get_signal(self, n):
        return self.v.get(n)


class Gps(object):
    def __init__(self, **kw):
        self.s = dict({'fix': True, 'lat': 0.0, 'lon': 0.0, 'alt': 0.0, 'heading': 0.0, 'speed_kmh': 0.0, 'sats': 9, 'hdop': 0.9}, **kw)

    def state(self):
        return self.s


def frame(msgid, payload=b''):
    """Mensagem do `most` para o V850 (cabeçalho de 20 bytes + payload)."""
    h = bytearray(20)
    h[0] = 1
    struct.pack_into('<H', h, 2, 0x04f1)
    h[4], h[5] = 4, 5
    struct.pack_into('<HH', h, 6, msgid, 20 + len(payload))
    return bytes(h) + payload


def telegram(m):
    return frame(0x8001, b'\0\0\0\0' + m.pack())


def notify(fb, inst, fkt, listener=0x2001):
    return M(0x2002, listener, fb, inst, 1, M.OP_SET, struct.pack('>BHH', 1, listener, fkt))


class BridgeCase(unittest.TestCase):
    RATE = '0'                 # sem limitador: cada envio é síncrono, sem thread

    def setUp(self):
        env = mock.patch.dict(os.environ, {'IDEMU_MOST_RATE': self.RATE})
        env.start()
        self.addCleanup(env.stop)
        for k in ('IDEMU_MOST_DEVICES', 'IDEMU_NAV_DEVICES', 'IDEMU_PHONE_DEVICES', 'IDEMU_KOMBI_SKIP', 'IDEMU_NAV_SKIP', 'IDEMU_NAV_OVERRIDE', 'IDEMU_NAV_STATE'):
            os.environ.pop(k, None)
        self.link = Link()
        self.b = most.MostBridge(self.link)
        self.addCleanup(self.b.stop)


class Peers(unittest.TestCase):
    def test_connection_bookkeeping(self):
        link = Link()
        p = most.MostSipc(link)
        p.send(b'x')                                       # sem conexão: descarta em silêncio
        self.assertEqual((link.written, p.connected), ([], False))
        p.on_open(3)
        for i in range(45):
            p.on_data(3, bytes([i]) * 60)
        p.send(b'abc')
        p.send(b'd', conn=7)
        self.assertEqual(link.written, [(3, b'abc'), (7, b'd')])
        s = p.snapshot()
        self.assertEqual((s['bytes_from_guest'], s['bytes_to_guest'], s['connections']), (45 * 60, 4, 1))
        self.assertEqual(len(p.recent), 40)                # histórico limitado
        p.on_close(3)
        p.on_close(3)
        self.assertFalse(p.connected)

    def test_dsi_role_registration(self):
        link = Link()
        most.MostDsi(link).register()
        self.assertEqual(link.registered, [('MOSTSubSystemServer.DSYSMOSTServer', 5556, 4, 5, 0x7f000001)])


class Messages(BridgeCase):
    def test_message_round_trip(self):
        m = M(0x2001, 0x2002, 0xE0, 0, 0x509, M.OP_STATUS, b'\x01\x02\x03')
        raw = m.pack()
        self.assertEqual(len(raw), 25 + 3)
        r = M.parse(b'zz' + raw + b'lixo', 2)
        self.assertEqual(vars(r), vars(m))
        self.assertIn('0509', repr(r))

    def test_hello_registers_client_then_devices(self):
        self.b.on_message(frame(0x8003))
        self.assertEqual([struct.unpack_from('<H', p, 6)[0] for _, p in self.link.sent], [5])
        self.b.on_message(frame(0x8003))                   # o "hello" só conta uma vez
        self.assertEqual(len(self.link.sent), 1)
        self.b.on_message(frame(0x8000, struct.pack('<IH', 9, 0x2007)))
        self.assertEqual((self.b.CLIENT, self.b.device_id), (9, 0x2007))
        self.assertEqual([struct.unpack_from('<H', p, 6)[0] for _, p in self.link.sent], [5, 3, 2])
        for chan, p in self.link.sent:
            self.assertEqual((chan, struct.unpack_from('<H', p, 8)[0]), (25, len(p)))      # tamanho total no cabeçalho

    def devices(self):
        """Dispositivos registrados pelas mensagens 2: [(FBlock, instância)], e o maior lote."""
        out, big = [], 0
        for _, p in self.link.sent:
            if struct.unpack_from('<H', p, 6)[0] == 2:
                n = struct.unpack_from('<I', p, 26)[0]
                big = max(big, n)
                out += [(k >> 8, k & 255) for k in struct.unpack_from('<%dH' % n, p, 30)]
        return out, big

    def test_device_selection(self):
        B = most.MostBridge
        for env, want in (({}, B.CORE_DEVICES + B.NAV_DEVICES + B.PHONE_DEVICES),
                          ({'IDEMU_NAV_DEVICES': '0'}, B.CORE_DEVICES + B.PHONE_DEVICES),
                          ({'IDEMU_NAV_DEVICES': '0', 'IDEMU_PHONE_DEVICES': '0'}, B.CORE_DEVICES),
                          ({'IDEMU_MOST_DEVICES': 'none'}, ()),
                          ({'IDEMU_MOST_DEVICES': 'all'}, tuple(B.hmi_devices()))):
            self.link.sent.clear()
            with mock.patch.dict(os.environ, env):
                self.b.on_client_registered(2, 0x2002)
            got, big = self.devices()
            self.assertEqual(got, list(want), env)
            self.assertLessEqual(big, 40)                  # em lotes: um vetor grande demais não cabe na fila do guest

    def test_bad_input_never_raises(self):
        self.b.hello = {}
        self.b.on_message(b'\x01\x02')
        self.assertTrue(any('curta' in s for s in self.link.logs))
        self.b.on_message(frame(0x8001, b'\xff' * 29))      # n de dados absurdo: lê só o que existe
        with mock.patch.object(self.b, 'on_most', side_effect=ValueError('x')):
            self.b.on_message(telegram(M(1, 2, 3, 4, 5, M.OP_GET)))
        self.assertTrue(any('ilegível' in s for s in self.link.logs))
        for _ in range(100):
            self.b.on_message(frame(0x4000))
        self.assertLessEqual(len(self.b.msgs), 60)

    def test_subscription_gets_ack_and_initial_value(self):
        self.b.car.can = Can(vehicle_speed=12.34)
        self.b.on_message(telegram(notify(0x05, 0, 0x621)))
        ack, val = self.link.most()
        self.assertEqual((ack.func, ack.op, ack.dst, ack.src), (1, M.OP_STATUS, 0x2001, 0x2002))
        self.assertEqual((val.func, val.dst, val.data), (0x621, 0x2001, struct.pack('>H', 1234)))
        self.assertEqual(self.b.car.publish_all(), 0)      # o valor inicial já foi: nada a repetir
        self.assertEqual(self.b.publish(0x05, 0x999, b'', 0), 0)          # ninguém assinou

    def test_last_request_of_the_hmi_is_kept(self):
        for d in (b'\x01', b'\x02'):
            self.b.on_message(telegram(M(1, 2, 0xE0, 0, 0x777, M.OP_SETGET, d)))
        s = self.b.seen[(0xE0, 0, 0x777)]
        self.assertEqual((s['op'], s['data'], s['n']), (M.OP_SETGET, b'\x02', 2))

    def test_snapshot_is_serialisable(self):
        self.b.on_message(frame(0x8003, b'\x01'))
        self.b.on_message(telegram(notify(0x05, 0, 0x621)))
        s = json.loads(json.dumps(self.b.snapshot()))
        self.assertEqual((s['hello'], s['rx'], s['subscriptions'], s['tx_pending']), (True, 2, {'0500': [0x621]}, 0))


class Queue(BridgeCase):
    """Limitador de envio: o guest tem fila finita, então o que espera é o valor mais novo de cada propriedade."""
    RATE = '500'

    def status(self, fkt, data):
        self.b.send_most(M(1, 2, 0x05, 0, fkt, M.OP_STATUS, data))

    def test_newest_status_replaces_the_pending_one_in_place(self):
        self.b.hold(True)
        self.status(0x621, b'\x01')
        self.status(0x228, b'\x02')
        self.b.send(5)
        self.status(0x621, b'\x03')
        self.assertEqual(self.b.snapshot()['tx_pending'], 3)
        self.assertEqual(self.link.sent, [])               # em pausa nada sai (o QEMU está salvando o estado)
        self.b.hold(False)
        self.assertTrue(self.link.wait_sent(3))
        self.assertEqual([(m.func, m.data) for m in self.link.most()], [(0x621, b'\x03'), (0x228, b'\x02')])
        self.assertEqual(struct.unpack_from('<H', self.link.sent[2][1], 6)[0], 5)

    def test_pause_during_the_limiter_wait(self):
        """hold() chega enquanto o thread espera a vez: o quadro tem de ficar na fila, senão iria ao guest com o QEMU salvando o estado."""
        real, paused = time.sleep, threading.Event()

        def sleep(t):
            if threading.current_thread().name == 'most-tx' and not paused.is_set():
                self.b._hold = True
                paused.set()
            real(t)
        with mock.patch('time.sleep', sleep):
            for _ in range(self.b.BURST + 6):              # mais do que a rajada livre: o limitador entra em ação
                self.b.send(5)
            self.assertTrue(paused.wait(20))
            n = len(self.link.sent)
            self.assertFalse(self.link.wait_sent(n + 1, 0.1))
        self.b.hold(False)
        self.assertTrue(self.link.wait_sent(self.b.BURST + 6))

    def test_acks_of_different_properties_are_not_merged(self):
        self.b.hold(True)
        for fkt in (0x621, 0x228):
            self.b.send_most(M(1, 2, 0x05, 0, 1, M.OP_STATUS, struct.pack('>BHH', 1, 1, fkt)))
        self.assertEqual(self.b.snapshot()['tx_pending'], 2)

    def test_state_survives_a_snapshot(self):
        self.b.hold(True)
        self.b.on_message(frame(0x8003))
        self.b.on_client_registered(5, 0x2009)
        self.b.car.can = Can(odometer=100.0)
        self.b.on_message(telegram(notify(0xE0, 0, 0x509)))
        self.b.on_message(telegram(notify(0x05, 0, 0x777)))
        self.b.car.avg_speed, self.b.car.avg_cons = 40.0, 7.0
        self.b.car._trip()
        state = json.loads(json.dumps(self.b.export_state()))            # vai para host.json
        n = self.b.snapshot()['tx_pending']
        self.assertGreater(n, 0)

        link = Link()
        c = most.MostBridge(link)
        self.addCleanup(c.stop)
        c.import_state(state)
        self.assertEqual((c.CLIENT, c.device_id, c.subs, c.car._sent), (5, 0x2009, self.b.subs, self.b.car._sent))
        self.assertEqual((c.car.avg_speed, c.car.avg_cons, c.car.trip_start, c.car.trip_odo), (40.0, 7.0, self.b.car.trip_start, 100.0))
        self.assertEqual(set(c._acked), set(self.b._acked))
        self.assertTrue(link.wait_sent(n))                 # o que estava na fila ao salvar sai depois de restaurar
        self.assertEqual([p for _, p in link.sent], [bytes.fromhex(f) for f in state['pending']])
        c.on_message(frame(0x8003))                        # já registrado: um "hello" não recomeça o registro
        self.assertFalse([p for _, p in link.sent[n:] if struct.unpack_from('<H', p, 6)[0] == 5])

    def test_send_error_does_not_kill_the_pump(self):
        real, fails = self.link.send, [OSError('fechou')]

        def send(*a):
            if fails:
                raise fails.pop()
            real(*a)
        self.link.send = send
        self.status(0x621, b'\x01')
        self.b.send(5)
        self.assertTrue(self.link.wait_sent(1))
        self.assertEqual(fails, [])

    def test_stop_ends_the_thread(self):
        before = set(threading.enumerate())                # outros módulos de teste podem ter pontes próprias vivas
        self.b.send(5)
        self.assertTrue(self.link.wait_sent(1))
        mine = [t for t in set(threading.enumerate()) - before if t.name == 'most-tx']
        self.assertEqual(len(mine), 1)
        self.b.stop()
        mine[0].join(20)
        self.assertFalse(mine[0].is_alive())
        self.b.send(5)
        self.assertEqual(self.b.snapshot()['tx_pending'], 1)              # ninguém mais tira da fila


class BadRate(BridgeCase):
    RATE = 'rápido'

    def test_invalid_rate_falls_back(self):
        self.b.send(5)
        self.assertEqual(self.b._rate, most.MostBridge.RATE)
        self.assertTrue(self.link.wait_sent(1))


class CarValues(BridgeCase):
    def st(self, fb, inst, fkt):
        return self.b.car.status_for(fb, inst, fkt)

    def test_position_extremes_fit_the_fields(self):
        for lat, lon in ((90.0, 180.0), (-90.0, -180.0), (0.0, 0.0)):
            self.b.car.gps = Gps(lat=lat, lon=lon, alt=99999.0, speed_kmh=99999.0, heading=359.9, sats=200, hdop=99.0)
            self.assertEqual([len(self.st(*k)) for k in ((0x52, 0, 0x243), (0x52, 0, 0x440), (0xCD, 3, 0x20b), (0xCD, 3, 0x202), (0xCD, 3, 0x203))], [13, 23, 15, 8, 7])
        self.b.car.gps = Gps(heading=359.9)
        self.assertEqual(self.st(0xCD, 3, 0x203)[0], 0)     # 360 graus volta a zero em vez de estourar o byte

    def test_raw_gps(self):
        self.b.car.gps = Gps(lat=45.0, lon=-90.0, alt=-12.4, heading=270.0, sats=9, hdop=1.2)
        with mock.patch('time.gmtime', return_value=time.struct_time((2026, 12, 21, 13, 14, 15, 0, 0, 0))):
            v = struct.unpack('>iiBBBhBhHBBBBB', self.st(0x52, 0, 0x440))
        self.assertEqual(v, (2 ** 29, -2 ** 30, 3, 9, 11, -12, 12, 270, 2026, 12, 21, 13, 14, 15))

    def test_no_fix_and_no_gps(self):
        self.assertIsNone(self.st(0xCD, 3, 0x202))
        self.b.car.gps = Gps(fix=False)
        self.assertEqual(self.st(0xCD, 3, 0x202), b'\xff' * 8)
        self.assertEqual(self.st(0x52, 0, 0x440)[8], 0)
        self.b.car.gps = object()                          # simulador parado ou quebrado: sem valor, sem exceção
        self.assertIsNone(self.st(0xCD, 3, 0x202))
        self.assertIsNone(self.st(0xCD, 3, 0x999))

    def test_terminal_state_reaches_clamp_and_power(self):
        for ts, first, on in ((0, 6, False), (65, 8, True), (69, 12, True), (85, 13, True)):
            self.b.car.can = Can(terminal_state=ts)
            c = self.st(0x05, 0, 0x21f)
            self.assertEqual((c[0], c[1:]), (first, bytes((ts >= 69, ts >= 85))), ts)
            self.assertEqual((self.st(0xD1, 2, 0x430), self.st(0xD1, 2, 0x434)), (b'\x03', b'\x63') if on else (b'\0', b'\0'))

    def test_key_and_reverse(self):
        self.b.car.can = Can(key_present=0, gear_position=1)
        self.assertEqual((self.st(0xD1, 2, 0xc10), self.st(0x05, 0, 0x224)), (bytes(4), bytes(6)))
        self.assertEqual((self.st(0x05, 0, 0x22c), self.st(0x05, 0, 0x228), self.st(0x05, 0, 0xcc2)), (b'\1', b'\1', b'\1'))

    def test_speed_is_clamped(self):
        for v, want in ((-5, 0), (9999, 0xFFFF)):
            self.b.car.can = Can(vehicle_speed=v)
            self.assertEqual(self.st(0x05, 0, 0x621), struct.pack('>H', want))

    def test_broken_can_reads_as_default(self):
        self.b.car.can = object()
        self.assertEqual(self.st(0x05, 0, 0x621), b'\0\0')

    def test_bluetooth_is_enabled_but_idle(self):
        self.assertEqual((self.st(0x54, 0, 0x200), self.st(0x54, 0, 0xC0B), self.st(0x54, 0, 0x111)), (b'\1', b'\0\0', None))

    def test_map_scales(self):
        d = self.st(0xDA, 1, 0x21f)
        rows = [struct.unpack_from('>HBI', d, 3 + 7 * i) for i in range((len(d) - 3) // 7)]
        self.assertEqual([r[2] for r in rows[:-1]], list(mapsvc.SCALES_M))
        self.assertEqual(rows[-1], (0xFFFF, 0, 0))

    def test_map_requests_drive_the_map_service(self):
        calls = []
        self.b.car.map = mock.Mock(set=lambda **k: calls.append(k))
        ask = lambda fkt, op, d=b'': self.b.on_message(telegram(M(0x2002, 0x2001, 0xDA, 1, fkt, op, d)))
        self.b.hello = {}
        ask(0x220, M.OP_SET, b'\x05')
        ask(0x221, M.OP_SETGET, b'\x01')
        ask(0x220, M.OP_SET, b'\xf0')                      # escala fora da lista: a última
        self.assertEqual(calls, [{'zoom': mapsvc.ZOOMS[5]}, {'headup': True}, {'zoom': mapsvc.ZOOMS[-1]}])
        self.assertEqual([m.func for m in self.link.most()], [0x220, 0x221, 0x220])
        self.link.sent.clear()
        ask(0x21f, M.OP_SET, b'\x00')                      # só leitura
        self.assertEqual(self.link.sent, [])
        ask(0x21f, M.OP_GET)
        self.assertEqual(self.link.most()[0].data, self.st(0xDA, 1, 0x21f))
        self.assertFalse(self.b.car.map_set(2, 0x220, M.OP_SET, b'\x01'))                   # outra instância

    def test_scale_before_any_request(self):
        self.assertEqual(self.st(0xDA, 1, 0x220), struct.pack('>BI', 2, mapsvc.SCALES_M[2]))
        self.assertEqual(self.st(0xDA, 1, 0x21e), struct.pack('>BI', 2, 100))

    def test_debug_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'o.json')
            with open(p, 'w') as f:
                json.dump({'cd:202': '0102'}, f)
            with mock.patch.dict(os.environ, {'IDEMU_NAV_OVERRIDE': p, 'IDEMU_NAV_SKIP': '20b', 'IDEMU_NAV_STATE': '0x1'}):
                self.b.car.gps = Gps()
                self.assertEqual((self.st(0xCD, 3, 0x202), self.st(0xCD, 3, 0x20b), self.st(0x52, 0, 0x23c)), (b'\1\2', None, b'\1'))
                with open(p, 'w') as f:
                    f.write('{')
                self.assertEqual(len(self.st(0xCD, 3, 0x202)), 8)                          # arquivo inválido: valor normal

    def test_missing_defaults_file(self):
        with mock.patch.object(most.MostCar, '_DEFAULTS', None), mock.patch('json.load', side_effect=ValueError):
            self.assertIsNone(self.st(0xD1, 4, 0x123))

    def test_feed_thread_survives_errors(self):
        """Um valor ruim numa volta não pode parar velocidade e marcha para sempre."""
        self.b.subs[(0x05, 0)] = {0x621: 0x2001}
        real, fails = self.b.car.publish_all, [ValueError('fora da faixa')]

        def flaky():
            if fails:
                raise fails.pop()
            return real()
        self.b.car.publish_all = flaky
        self.b.car.attach_can(Can(vehicle_speed=50.0, fuel_consumption=8.0))
        self.assertTrue(self.link.wait_sent(1))
        self.b.stop()
        self.assertEqual(self.link.most()[0].data, struct.pack('>H', 5000))
        self.assertTrue(any('fora da faixa' in s for s in self.link.logs))
        self.assertGreater(self.b.car.avg_speed, 0)


if __name__ == '__main__':
    unittest.main()
