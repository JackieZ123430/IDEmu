import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'regression'))
import screenshot_test as S                        # noqa: E402

W, H = 320, 120


def img(fn):
    return S.encode_png(W, H, bytes(c for y in range(H) for x in range(W) for c in fn(x, y)))


class CompareTest(unittest.TestCase):
    def test_roundtrip_and_identical(self):
        a = img(lambda x, y: (x % 256, y * 2 % 256, 40))
        w, h, ch, px = S.decode_png(a)
        self.assertEqual((w, h, ch, px[:3]), (W, H, 3, bytearray((0, 0, 40))))
        self.assertTrue(S.compare(a, a)[0])

    def test_tolerates_noise_and_small_patch(self):
        base = img(lambda x, y: (60, 60, 90) if x < 200 else (200, 200, 210))
        noisy = img(lambda x, y: ((60 + (x * y) % 5), 60, 90) if x < 200 else (200, 198, 210))
        clock = img(lambda x, y: (255, 255, 255) if (x > 290 and y < 10) else ((60, 60, 90) if x < 200 else (200, 200, 210)))
        self.assertTrue(S.compare(base, noisy)[0])
        self.assertTrue(S.compare(base, clock)[0])

    def test_detects_different_screen(self):
        a = img(lambda x, y: (60, 60, 90) if x < 200 else (200, 200, 210))
        b = img(lambda x, y: (200, 60, 60) if y < 60 else (20, 20, 20))
        self.assertFalse(S.compare(a, b)[0])

    def test_size_mismatch_fails(self):
        a = img(lambda x, y: (1, 2, 3)); b = S.encode_png(10, 10, bytes(300))
        self.assertFalse(S.compare(a, b)[0])


class MaskTest(unittest.TestCase):
    def test_mask_ignores_live_region(self):
        a = img(lambda x, y: (60, 60, 90))
        b = img(lambda x, y: (250, 250, 250) if (x > 220 and y < 100) else (60, 60, 90))
        self.assertFalse(S.compare(a, b, max_bad_frac=0.0)[0])
        self.assertTrue(S.compare(a, b, max_bad_frac=0.0, mask=[[0.6, 0.0, 1.0, 0.95]])[0])

    def test_default_scenes_are_self_contained(self):
        for sc in S.DEFAULT_SCENES:
            self.assertEqual(sc['steps'][:len(S.HOME)], S.HOME)


class Fake(BaseHTTPRequestHandler):
    log = []
    png = None

    def log_message(self, *a): pass

    def _send(self, b, ct='application/json'):
        self.send_response(200); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.path == '/api/run/status': self._send(b'{"state":"running","env":"t","frame_seq":5,"boot_pct":100}')
        elif self.path == '/api/run/screen.png': self._send(Fake.png, 'image/png')
        else: self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0)); Fake.log.append((self.path, self.rfile.read(n).decode())); self._send(b'{"ok":true}')


class EndToEndTest(unittest.TestCase):
    def test_store_then_compare_against_fake_server(self):
        import tempfile
        Fake.png = img(lambda x, y: (60, 60, 90)); Fake.log = []
        srv = HTTPServer(('127.0.0.1', 0), Fake); threading.Thread(target=srv.serve_forever, daemon=True).start()
        refs = tempfile.mkdtemp()
        args = ['--env', 't', '--port', str(srv.server_address[1]), '--refs', refs, '--only', 'media', '--settle', '0']
        try:
            self.assertEqual(S.main(args), 0)                      # stores
            self.assertTrue(os.path.exists(os.path.join(refs, 'media.png')))
            self.assertEqual(S.main(args), 0)                      # same screen: passes
            Fake.png = img(lambda x, y: (250, 250, 250))
            self.assertEqual(S.main(args), 1)                      # different screen: fails
            self.assertTrue(os.path.exists(os.path.join(refs, 'media.FAILED.png')))
        finally:
            srv.shutdown()
        self.assertTrue(any(p == '/api/input/key' for p, _ in Fake.log))


if __name__ == '__main__':
    unittest.main()


class BlankTest(unittest.TestCase):
    def test_blank_detection(self):
        self.assertTrue(S.is_blank(img(lambda x, y: (0, 0, 0))))
        self.assertFalse(S.is_blank(img(lambda x, y: (60, 60, 90))))
