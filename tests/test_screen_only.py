from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "idemu" / "web"


class ScreenOnlyTest(unittest.TestCase):
    def test_run_page_uses_the_guest_frame_and_input(self):
        script = (WEB / "run.js").read_text(encoding="utf-8")
        self.assertIn("class: 'screen-only'", script)
        self.assertIn("/api/run/frame", script)
        self.assertIn("/api/input/click", script)
        self.assertIn("/api/input/key", script)
        self.assertIn("/api/input/rotor", script)
        for entry in ("bezelBox", "rotorSVG", "IDE.tabDefs", "IDE.rvc"):
            self.assertNotIn(entry, script)

    def test_removed_simulation_panels_are_not_loaded(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for script in ("camera.js", "cluster.js", "tabs.js"):
            self.assertNotIn(script, html)
            self.assertFalse((WEB / script).exists())
