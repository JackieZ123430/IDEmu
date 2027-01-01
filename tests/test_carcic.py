"""CIC: CAN simulado -> telegramas MOST de Vehicle (05.0), Kombi (E0.0), unidades (10.1) e estado de energia (D1.2)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from idemu import carcic, cic         # noqa: E402


class Can(object):
    def __init__(self, **kw): self.v = dict(terminal_state=69, key_present=1, fuel_level=40, fuel_consumption=7.5, vehicle_speed=80, **kw)
    def get_signal(self, n): return self.v.get(n)


def zbe():
    """VirtualZBE sem socket: guarda os comandos que iriam ao QEMU."""
    z = cic.VirtualZBE.__new__(cic.VirtualZBE); z.sent = []; z.send_cmd = z.sent.append; z.language = 1
    return z


class CarCicTest(unittest.TestCase):
    def setUp(self):
        self.z = zbe(); self.c = carcic.CicCar(self.z); self.c.can = Can()

    def status(self, fb, inst, fkt):
        """Payloads dos Status enviados, na ordem."""
        return [bytes.fromhex(s[2:])[12:] for s in self.z.sent if s[2:].find('0102%02x%02x%04x0c01' % (fb, inst, fkt)) == 8]

    def test_telegram(self):
        self.z.status(0xD1, 2, 0x430, b'\3')
        self.assertEqual(self.z.sent, ['t 000d02000102d10204300c0103'])

    def test_announce_instance_zero(self):
        self.c.announce()
        self.assertEqual(self.z.sent, ['t 000c07010001000001020500', 't 000c0701000100000102e000', 't 000c07010001000001021001'])

    def test_power_state_follows_the_terminal(self):
        self.c.announce(); self.c.publish_all()
        self.assertEqual(self.status(0xD1, 2, 0x430), [b'\3'])
        self.c.can.v['terminal_state'] = 0; self.c.publish_all()
        self.assertEqual(self.status(0xD1, 2, 0x430), [b'\3', b'\0'])

    def test_range_follows_the_tank_and_only_changes_are_sent(self):
        self.c.announce(); self.c.publish_all(); n = len(self.status(0xE0, 0, 0x504)); self.assertEqual(n, 1)
        self.c.can.v['fuel_level'] = 20; self.c.publish_all()
        a, b = self.status(0xE0, 0, 0x504)
        self.assertIn((533).to_bytes(2, 'big'), a); self.assertIn((266).to_bytes(2, 'big'), b)
        self.assertEqual(len(self.status(0x10, 1, 0x222)), 1)         # as unidades não mudaram: não repete

    def test_lengths(self):
        for fb, inst, fkt, n in ((5, 0, 0x22d, 10), (5, 0, 0xc12, 11), (5, 0, 0xc1f, 12), (0xE0, 0, 0x515, 11), (0x10, 1, 0x202, 9), (0x10, 1, 0x222, 9), (0x10, 1, 0x200, 1)):
            self.assertEqual(len(self.c.status_for(fb, inst, fkt)), n, '%02x.%d %03x' % (fb, inst, fkt))
        self.assertEqual(self.c.status_for(0x10, 1, 0x222)[3], 2)       # relógio de 24 h

    def test_unknown_blocks_are_left_alone(self):
        self.assertIsNone(self.c.status_for(0x40, 1, 0x450)); self.assertIsNone(self.c.status_for(0x10, 1, 0x201))
        self.assertIsNone(self.c.status_for(0xD1, 2, 0xc10))

    def test_subscription_is_acknowledged(self):
        d = bytes.fromhex('0100000224')
        self.c.on_subscribe(5, 0, [0x224], d)
        self.assertEqual(self.status(5, 0, 0x001), [d]); self.assertEqual(len(self.status(5, 0, 0x224)), 1)


if __name__ == '__main__':
    unittest.main()
