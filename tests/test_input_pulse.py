"""Runtime.pulse: teclas pulsadas em ordem, sem prender quem chama (iDrive 5/6: /api/input/tilt)."""
import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import runtime


class PulseTest(unittest.TestCase):
    def make(self):
        rt = runtime.Runtime('/nonexistent/env', {'id': 't'}, run_root='/nonexistent/run')
        rt.log = []
        rt.key = lambda code, val: rt.log.append((code, val))
        return rt

    def test_returns_immediately(self):
        rt = self.make(); t = time.time()
        rt.pulse(9, 0.2)
        self.assertLess(time.time() - t, 0.1)
        rt.stop_ev.set()

    def test_pulses_do_not_overlap(self):
        rt = self.make()
        rt.pulse(12, 0.03); rt.pulse(12, 0.03); rt.pulse(11, 0.03)
        end = time.time() + 3
        while len(rt.log) < 6 and time.time() < end: time.sleep(0.01)
        rt.stop_ev.set()
        self.assertEqual(rt.log, [(12, 1), (12, 0), (12, 1), (12, 0), (11, 1), (11, 0)])

    def test_status_reports_hmi_restarts(self):
        rt = self.make(); rt.hmi_restarts = 3
        self.assertEqual(rt.status()['hmi_restarts'], 3)


if __name__ == '__main__':
    unittest.main()
