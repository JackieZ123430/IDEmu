import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import car7, canbus


def sig(**kw):
    d = dict(vehicle_speed=0, engine_rpm=0, coolant_temp=20, parking_brake=0, seatbelt_driver=0, seatbelt_passenger=0, tire_pressure_fl=2.5,
             tire_pressure_fr=2.5, tire_pressure_rl=2.5, tire_pressure_rr=2.5, fuel_level=40, fuel_consumption=8, odometer=1000)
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
        self.assertEqual(len(first), len(car7.FIELDS))
        self.assertEqual(car7.control_lines(sig(), last), [])
        again = car7.control_lines(sig(vehicle_speed=50), last)
        self.assertEqual(again, ['set statusCarSpeed2 1388'])

    def test_real_canbus_signals_exist(self):
        c = canbus.CanBus()
        for n in car7.SIGNALS: c.get_signal(n)
        self.assertTrue(car7.control_lines(car7.signals_of(c)))


class Feeder(unittest.TestCase):
    class RT(object):
        state = 'running'; role = 'hu'
        def __init__(self): self.can = canbus.CanBus(); self.cmds = []
        def guest(self, c): self.cmds.append(c)

    def test_send_writes_fifo_once(self):
        rt = self.RT(); f = car7.Car7Feeder(rt)
        n = f.send(); self.assertEqual(n, len(car7.FIELDS))
        self.assertIn('1<>/run/fakesvc.ctl', rt.cmds[0]); self.assertIn('set statusCarSpeed2 ', rt.cmds[0])
        self.assertEqual(f.send(), 0); self.assertEqual(len(rt.cmds), 1)
        rt.can.set_signal('vehicle_speed', 80); self.assertEqual(f.send(), 1)

    def test_rse_and_not_running_do_nothing(self):
        rt = self.RT(); rt.role = 'rse'; self.assertEqual(car7.Car7Feeder(rt).send(), 0)
        rt = self.RT(); rt.state = 'booting'; self.assertEqual(car7.Car7Feeder(rt).send(), 0); self.assertEqual(rt.cmds, [])


if __name__ == '__main__': unittest.main()
