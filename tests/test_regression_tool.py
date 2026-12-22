import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'regression'))
import screenshot_test as S                        # noqa: E402

W, H = 320, 120


def img(fn):
    return S.encode_png(W, H, bytes(c for y in range(H) for x in range(W) for c in fn(x, y)))


def ui(shift=0, corner=0):
    """A synthetic screen with sharp edges (synthetic on purpose: real HMI captures may not be in the repository)."""
    def px(x, y):
        if x >= 290 and y < 20: return (corner,) * 3
        return (230, 230, 230) if (x // 8 + shift) % 4 == 0 else (20, 20, 30)
    return img(px)


UI, OTHER = ui(), ui(shift=2)


class CompareTest(unittest.TestCase):
    def test_png_roundtrip_and_filters(self):
        a = img(lambda x, y: (x % 256, y * 2 % 256, 40))
        w, h, ch, px = S.decode_png(a)
        self.assertEqual((w, h, ch, bytes(px[:3])), (W, H, 3, b'\0\0('))
        import struct, zlib
        def chunk(t, b): return struct.pack('>I', len(b)) + t + b + b'\0\0\0\0'
        rows = b'\1' + bytes((5, 5, 5, 1, 1, 1)) + b'\2' + bytes((1, 1, 1, 1, 1, 1))              # Sub, then Up
        p = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 2, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b'')
        self.assertEqual(bytes(S.decode_png(p)[3]), bytes((5, 5, 5, 6, 6, 6, 6, 6, 6, 7, 7, 7)))

    def test_tolerates_noise_but_not_another_screen(self):
        noisy = img(lambda x, y: tuple(v + (x * y) % 4 for v in ((230, 230, 230) if (x // 8) % 4 == 0 else (20, 20, 30))) if not (x >= 290 and y < 20) else (0, 0, 0))
        self.assertTrue(S.compare(UI, UI)[0]); self.assertTrue(S.compare(UI, noisy)[0]); self.assertFalse(S.compare(UI, OTHER)[0])

    def test_size_mismatch_fails(self):
        self.assertFalse(S.compare(UI, S.encode_png(10, 10, bytes(300)))[0])

    def test_mask_and_box(self):
        b = ui(corner=255)
        ok, frac, _, box = S.diff(UI, b)
        self.assertFalse(ok); self.assertGreater(box[0], .85); self.assertLess(box[3], .25)
        self.assertEqual(S.compare(UI, b, max_bad_frac=0.0, mask=[[.88, 0, 1, .2]])[:2], (True, 0.0))
        with self.assertRaises(ValueError): S.compare(UI, b, mask=[[0, 0, 1, 1]])

    def test_blank_is_black_or_background_only(self):
        self.assertTrue(S.is_blank(img(lambda x, y: (0, 0, 0))))
        self.assertTrue(S.is_blank(img(lambda x, y: (x // 4, x // 4, 60))))       # gradient: the HMI background without a menu
        self.assertTrue(S.is_blank(img(lambda x, y: (240 * (x // 2 % 2),) * 3 if x > 270 and y < 14 else (0, 0, 0))))       # only the clock
        self.assertFalse(S.is_blank(UI))


class ProfileTest(unittest.TestCase):
    def test_pick(self):
        for env, want in (({'coding': {'hmi_version': 'id5'}}, 'id5'), ({'coding': {'hmi_version': 'id6_light'}}, 'id6'), ({'kind': 'mgu7', 'role': 'hu'}, 'id7'), ({'kind': 'mgu22'}, 'id8')):
            self.assertEqual(S.pick_profile(env), want); self.assertIn(want, S.PROFILES)
        for env in ({'kind': 'cic'}, {'kind': 'mgu7', 'role': 'rse'}, {}):
            with self.assertRaises(S.NoVerdict): S.pick_profile(env)

    def test_profiles_are_well_formed(self):
        for name, p in S.PROFILES.items():
            self.assertTrue(p['home'], name); self.assertIn('home', [s['name'] for s in p['scenes']])
            for st in p['home'] + [x for s in p['scenes'] for x in s['steps']]:
                self.assertEqual(len(st), 1); self.assertIn(next(iter(st)), ('key', 'rotor', 'tilt', 'tap', 'wait'))
            for m in [m for s in p['scenes'] for m in S.sc_mask(p, s)]:
                self.assertTrue(0 <= m[0] < m[2] <= 1 and 0 <= m[1] < m[3] <= 1, (name, m))


class SafetyTest(unittest.TestCase):
    def test_find_vm(self):
        ps = '  10 /x/bin/glhost /tmp/idemu-501/a/\n 11 /x/bin/qemu-system-arm -serial unix:/tmp/idemu-501/a-2/ser.sock\n 12 qemu-system-arm -serial unix:/tmp/idemu-501/a/ser.sock\n'
        self.assertEqual(S.find_vm(ps, '/idemu-501/a/'), '12'); self.assertIsNone(S.find_vm(ps, '/idemu-501/b/'))

    @unittest.skipUnless(shutil.which('git'), 'needs git')
    def test_refs_inside_a_repository_are_refused_unless_ignored(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        self.assertIsNone(S.in_git(os.path.join(d, 'refs')))
        subprocess.run(['git', 'init', '-q', d], check=True)
        self.assertTrue(S.in_git(os.path.join(d, 'refs')))
        with open(os.path.join(d, '.gitignore'), 'w') as f: f.write('/refs/\n')
        self.assertIsNone(S.in_git(os.path.join(d, 'refs')))

    @unittest.skipIf(S.fcntl is None, 'POSIX lock')
    def test_one_test_per_server(self):
        with S.only_one(1):
            with self.assertRaises(S.NoVerdict):
                with S.only_one(1): pass


class Fake(BaseHTTPRequestHandler):
    """A pretend IDEmu. `frames` is the list of screens the next grabs return (the last one repeats)."""
    def log_message(self, *a): pass

    def _send(self, b, ct='application/json', code=200):
        b = b if isinstance(b, bytes) else json.dumps(b).encode()
        self.send_response(code); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        s = self.server
        if self.path == '/api/run/status': self._send({'state': s.state, 'env': s.running, 'frame_seq': 5, 'boot_pct': 100, 'uptime_s': 9, 'kind': 'mgu22', 'hmi_exits': s.exits})
        elif self.path == '/api/run/screen.png': self._send(s.frames.pop(0) if len(s.frames) > 1 else s.frames[0], 'image/png')
        elif self.path.startswith('/api/env/'): self._send({'id': 't', 'kind': s.kind, 'coding': {'language': s.lang}})
        else: self._send({'error': 'x'}, code=404)

    def do_POST(self):
        s = self.server; body = self.rfile.read(int(self.headers.get('Content-Length', 0))).decode(); s.log.append((self.path, body))
        if self.path.endswith('/start'): s.state = 'running'; s.running = 't'
        if self.path.endswith('/stop'): s.state = 'stopped'
        if s.on_post: s.on_post(s)
        self._send({'ok': True})


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.srv = s = HTTPServer(('127.0.0.1', 0), Fake)
        s.state, s.running, s.exits, s.kind, s.lang, s.frames, s.log, s.on_post = 'running', 't', 0, 'mgu22', 'en_GB', [UI], [], None
        threading.Thread(target=s.serve_forever, args=(0.02,), daemon=True).start(); self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True); self.refs = os.path.join(self.d, 'refs')
        self.scenes = os.path.join(self.d, 'scenes.json')
        self.write_scenes({'home': [{'key': 1}], 'scenes': [{'name': 'one', 'steps': [{'rotor': 1}, {'tap': [.5, .5]}]}]})
        p = mock.patch.object(S, 'used_elsewhere', return_value=None); p.start(); self.addCleanup(p.stop)

    def write_scenes(self, d):
        with open(self.scenes, 'w') as f: json.dump(d, f)

    def run_tool(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = S.main(['--env', 't', '--port', str(self.srv.server_address[1]), '--refs', self.refs, '--scenes', self.scenes, '--settle', '0', '--pace', '0.02', *extra])
        return rc, out.getvalue()

    def store(self):
        self.assertEqual(self.run_tool('--update')[0], 0); self.assertTrue(os.path.exists(os.path.join(self.refs, 'one.png')))

    def test_store_pass_fail(self):
        self.store()
        self.assertIn(('/api/input/click', json.dumps({'x': W // 2, 'y': H // 2, 'down': True})), self.srv.log)
        rc, out = self.run_tool(); self.assertEqual(rc, 0, out); self.assertIn('1 PASS', out)
        self.srv.frames = [OTHER]
        rc, out = self.run_tool(); self.assertEqual(rc, 1, out); self.assertTrue(os.path.exists(os.path.join(self.refs, 'one.FAILED.png')))
        self.srv.frames = [UI]
        self.run_tool(); self.assertFalse(os.path.exists(os.path.join(self.refs, 'one.FAILED.png')))        # stale evidence goes away

    def test_retry_is_reported_as_flaky(self):
        self.store()
        with mock.patch.object(S.Api, 'stable_screen', lambda api, *a, **k: (api.screen(), True)):
            self.srv.frames = [UI, UI, OTHER, UI]                              # boot check, home, first try, retry
            rc, out = self.run_tool()
        self.assertEqual(rc, 0, out); self.assertIn('FLAKY', out); self.assertTrue(os.path.exists(os.path.join(self.refs, 'one.FLAKY.png')))
        self.run_tool(); self.assertFalse(os.path.exists(os.path.join(self.refs, 'one.FLAKY.png')))

    def test_missing_or_foreign_reference_is_no_verdict(self):
        rc, out = self.run_tool(); self.assertEqual(rc, 2, out); self.assertFalse(os.path.exists(os.path.join(self.refs, 'one.png')))
        self.store(); self.srv.lang = 'de_DE'
        rc, out = self.run_tool(); self.assertEqual(rc, 2, out); self.assertIn('another configuration', out)

    def test_unsettled_screen_is_never_stored(self):
        with mock.patch.object(S.Api, 'stable_screen', lambda api, *a, **k: (UI, False)):
            rc, out = self.run_tool('--update')
        self.assertEqual(rc, 2, out); self.assertIn('UNSTABLE', out); self.assertFalse(os.path.exists(os.path.join(self.refs, 'one.png')))

    def test_reference_needs_two_equal_visits(self):
        shots = iter([UI, UI, UI, OTHER] * 4)                                  # home, visit, home, other visit
        with mock.patch.object(S.Api, 'stable_screen', lambda api, *a, **k: (next(shots), True)):
            rc, out = self.run_tool('--update')
        self.assertEqual(rc, 2, out); self.assertFalse(os.path.exists(os.path.join(self.refs, 'one.png')))

    def test_hmi_restart_is_not_a_mismatch(self):
        self.store()
        def crash(s): s.exits += 1
        self.srv.on_post = crash; self.srv.frames = [OTHER]
        rc, out = self.run_tool(); self.assertEqual(rc, 2, out); self.assertIn('restarted', out); self.assertNotIn('FAIL', out)

    def test_blank_screen_is_no_verdict(self):
        self.store(); self.srv.frames = [img(lambda x, y: (0, 0, 0))]
        rc, out = self.run_tool(); self.assertEqual(rc, 2, out); self.assertIn('no UI', out)

    def test_only_stops_what_it_started(self):
        self.store(); self.run_tool('--stop'); self.assertNotIn('/api/env/t/stop', [p for p, _ in self.srv.log])
        self.srv.state = 'stopped'
        self.assertEqual(self.run_tool('--stop')[0], 0); self.assertIn('/api/env/t/stop', [p for p, _ in self.srv.log])

    def test_refuses_an_environment_in_use(self):
        self.store(); self.srv.state = 'stopped'; self.srv.log.clear()
        with mock.patch.object(S, 'used_elsewhere', return_value='42'):
            rc, out = self.run_tool()
        self.assertEqual(rc, 2); self.assertIn('42', out); self.assertEqual(self.srv.log, [])
        self.srv.state = 'running'; self.srv.running = 'other'
        rc, out = self.run_tool(); self.assertEqual(rc, 2); self.assertIn('other', out)

    def test_home_is_repeated_until_it_is_the_home_screen(self):
        api = S.Api('http://127.0.0.1:1', 0.01); prof = {'home': [{'key': 1}]}; sent = []
        for shots, anchor, want in (([OTHER, UI], (UI, []), 2), ([OTHER] * 9, (UI, []), 3), ([OTHER], None, 1)):
            shots = iter(shots); sent.clear(); api.anchor = anchor
            with mock.patch.object(api, 'step', sent.append), mock.patch.object(api, 'check_alive'), mock.patch.object(api, 'stable_screen', lambda *a: (next(shots), True)):
                api.go_home(prof, 12.0)
            self.assertEqual(len(sent), want)

    def test_unknown_scene_name(self):
        rc, out = self.run_tool('--only', 'typo'); self.assertEqual(rc, 2); self.assertIn('typo', out)


if __name__ == '__main__':
    unittest.main()
