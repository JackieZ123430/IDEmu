import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import car7, canbus


def sig(**kw):
    d = dict(vehicle_speed=0, engine_rpm=0, coolant_temp=20, parking_brake=0, seatbelt_driver=0, seatbelt_passenger=0, tire_pressure_fl=2.5,
             tire_pressure_fr=2.5, tire_pressure_rl=2.5, tire_pressure_rr=2.5, fuel_level=40, fuel_consumption=8, odometer=1000,
             door_driver=0, door_passenger=0, door_rear_driver=0, door_rear_passenger=0, hood_open=0, trunk_open=0)
    d.update(kw); return d


class Pack(unittest.TestCase):
    def field(self, name): return dict(car7.FIELDS)[name]

    def test_speed_big_endian(self):
        self.assertEqual(car7.pack(self.field('statusCarSpeed2'), sig(vehicle_speed=100)), '2710')     # 100 km/h * 100

    def test_range_tank_layout(self):          # u8 u8 u8 enum1 u16 u32 = 10 bytes
        h = car7.pack(self.field('statusRangeTankStatus'), sig(fuel_level=40, fuel_consumption=8, odometer=123456))
        self.assertEqual(len(h), 20)
        self.assertEqual(h, '28' + '00' + '00' + '00' + '01f4' + '0001e240')

    def test_handbrake_and_belts(self):
        self.assertEqual(car7.pack(self.field('statusHandBrake'), sig(parking_brake=1)), '02')
        self.assertEqual(car7.pack(self.field('statusHandBrake'), sig(parking_brake=0)), '01')
        self.assertEqual(car7.pack(self.field('statusBeltContacts2'), sig(seatbelt_driver=1)), '0100020202')

    def test_clamps(self):
        self.assertEqual(car7.pack(self.field('statusEngineSpeed2'), sig(engine_rpm=99999)), 'fffd')
        self.assertEqual(car7.pack(self.field('statusEngineTemperature'), sig(coolant_temp=90)), '8a8a')

    def test_only_changes_are_sent(self):
        last = {}
        first = car7.control_lines(sig(), last)
        self.assertEqual(len(first), len(car7.FIELDS) + 1)
        self.assertEqual(car7.control_lines(sig(), last), [])
        again = car7.control_lines(sig(vehicle_speed=50), last)
        self.assertEqual(again, ['set statusCarSpeed2 1388'])

    def test_real_canbus_signals_exist(self):
        c = canbus.CanBus()
        for n in car7.SIGNALS: c.get_signal(n)
        self.assertTrue(car7.control_lines(car7.signals_of(c)))


class CheckControl(unittest.TestCase):
    def test_empty(self): self.assertEqual(car7.cc_list(sig()), '00000000')

    def test_layout(self):          # layout conferido na tela do HMI em 2026-12-21
        name = 'Door open'.encode('utf-16-be').hex()
        self.assertEqual(car7.cc_list(sig(door_rear_driver=1)),
                         '0000002c' + '00000024' + '00000001' + '0067' + '00000016' + 'feff' + name + '0000' + '0001' + '02' + '00' + '00000000')

    def test_fits_fakesvc(self):    # tudo ativo: corta por prioridade, sem passar do valor máximo nem da linha do FIFO
        s = sig(coolant_temp=125, parking_brake=1, vehicle_speed=50, door_driver=1, hood_open=1, trunk_open=1, tire_pressure_rl=1.0, fuel_level=2)
        for lang in ('en_GB', 'pt_BR', 'de_DE', 'fr_FR'):
            h = car7.cc_list(s, lang)
            self.assertLessEqual(len(h) // 2, car7.CC_MAX); self.assertLessEqual(len('set ccList ' + h), 200); self.assertGreater(len(h), 8)
        for _, _, _, texts in car7.CC:
            for t in texts.values(): self.assertLessEqual(30 + 2 * len(t), car7.CC_MAX)

    def test_language(self):
        self.assertIn('Porta aberta'.encode('utf-16-be').hex(), car7.cc_list(sig(door_driver=1), 'pt_BR'))
        self.assertIn('Door open'.encode('utf-16-be').hex(), car7.cc_list(sig(door_driver=1), 'ja_JP'))


class Feeder(unittest.TestCase):
    class RT(object):
        state = 'running'; role = 'hu'
        def __init__(self): self.can = canbus.CanBus(); self.cmds = []
        def guest(self, c): self.cmds.append(c)

    def test_send_writes_fifo_once(self):
        rt = self.RT(); f = car7.Car7Feeder(rt)
        n = f.send(); self.assertEqual(n, len(car7.FIELDS) + 1)
        self.assertIn('1<>/run/fakesvc.ctl', rt.cmds[0]); self.assertIn('set statusCarSpeed2 ', rt.cmds[0])
        self.assertEqual(f.send(), 0); self.assertEqual(len(rt.cmds), 1)
        rt.can.set_signal('vehicle_speed', 80); self.assertEqual(f.send(), 1)

    def test_check_control_is_repeated(self):
        rt = self.RT(); f = car7.Car7Feeder(rt); f.send()
        def later(s): f._cc_t -= s; return f.send()
        self.assertEqual([later(f.CC_AFTER) for _ in range(4)], [1, 1, 0, 0])      # toda mudança (inclusive a lista vazia) é repetida CC_TIMES vezes
        self.assertEqual(later(f.CC_REPEAT), 0)                                    # vazia: não se repete mais
        rt.can.set_signal('door_driver', 1); self.assertEqual(f.send(), 1); self.assertEqual(f.send(), 0)
        self.assertEqual([later(f.CC_AFTER) for _ in range(3)], [1, 1, 0])
        self.assertEqual([later(f.CC_REPEAT) for _ in range(2)], [1, 1]); self.assertIn('set ccList ', rt.cmds[-1])      # com aviso ativo, sempre

    def test_rse_and_not_running_do_nothing(self):
        rt = self.RT(); rt.role = 'rse'; self.assertEqual(car7.Car7Feeder(rt).send(), 0)
        rt = self.RT(); rt.state = 'booting'; self.assertEqual(car7.Car7Feeder(rt).send(), 0); self.assertEqual(rt.cmds, [])


if __name__ == '__main__': unittest.main()
