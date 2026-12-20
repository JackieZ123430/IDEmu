#!/usr/bin/env python3
"""Screenshot regression test for a running IDEmu environment (stdlib only).

Boots an environment through the private API of a local IDEmu server, drives the HMI with
POST /api/input/key, /api/input/rotor, /api/input/tilt, grabs GET /api/run/screen.png after each scene and compares it
with a stored reference using a tolerant block diff (so clock digits, animations and GPU noise do not fail the run).

  python3 tools/regression/screenshot_test.py --env f30-bmw --update     # first run: store the references
  python3 tools/regression/screenshot_test.py --env f30-bmw              # later: compare
  python3 tools/regression/screenshot_test.py --env f30-bmw --spawn      # start `python3 -m idemu gui` on --port itself

References and failure captures live in ~/.idemu-regression/<env>/ (override with --refs). They are screenshots of the
BMW HMI, i.e. firmware-derived: they are NEVER stored in the repository (the default path is outside it, and
tools/regression/refs/ is git-ignored in case you point --refs there).

Scenes (--scenes file.json to override; a list of {"name", "steps"}); steps are
  {"key": 1}  {"rotor": 3}  {"tilt": "up|down|left|right"}  {"wait": 1.5}
Key codes: 1 MENU, 2 BACK, 3 OPTION, 4 MEDIA, 5 MAP, 6 COM, 7 NAV. Key 8 is the controller press. The built-in
"checkcontrol" path was verified on f30-bmw (iDrive 6, pt-BR menus); other generations/languages need their own --scenes file.
Exit: 0 all match, 1 mismatch, 2 setup/API error.
"""
import argparse
import json
import os
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib

# {"home": true} = canonical start: MEDIA, 6 x BACK, rotor to the first tile. The HMI remembers focus and the zoom of the home strip, so every
# scene must begin from the same place or the same steps give different screens. "mask" lists [x0, y0, x1, y1] fractions of the screen that are
# ignored (live content): here the Navegacao tile, a live map that is sometimes still black when the screenshot is taken.
HOME = [{'key': 4}, {'wait': 2}] + [{'key': 2}] * 6 + [{'wait': 2}, {'rotor': -8}, {'wait': 1.5}]
MAP_TILE = [0.62, 0.08, 0.95, 0.97]
DEFAULT_SCENES = [
    {'name': 'home', 'mask': [MAP_TILE], 'steps': HOME},
    # home -> rotor to "Meu Veiculo" (tile 5) -> press -> "Status do veiculo" (4th entry; the list remembers its focus, so go to the top first: lists clamp) -> press = Check Control. Verified on f30-bmw (iDrive 6, pt-BR).
    {'name': 'checkcontrol', 'steps': HOME + [{'rotor': 4}, {'wait': 1}, {'key': 8}, {'wait': 2}, {'rotor': -15}, {'wait': 1}, {'rotor': 3}, {'wait': 1}, {'key': 8}, {'wait': 2.5}]},
    {'name': 'media', 'steps': HOME + [{'key': 4}, {'wait': 2}]},
]


# ---- PNG decoding and tolerant comparison (no PIL/numpy needed) --------------------------------------------------------
def decode_png(data):
    """8-bit gray/RGB/RGBA/palette-less non-interlaced PNG -> (w, h, channels, bytearray rows concatenated)."""
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('not a PNG')
    pos, idat, w = 8, [], None
    while pos < len(data):
        n, typ = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]; pos += 12 + n
        if typ == b'IHDR':
            w, h, depth, ctype, _, _, inter = struct.unpack('>IIBBBBB', body)
            if depth != 8 or ctype not in (0, 2, 6) or inter:
                raise ValueError('unsupported PNG (need 8-bit gray/RGB/RGBA, non-interlaced)')
            ch = {0: 1, 2: 3, 6: 4}[ctype]
        elif typ == b'IDAT':
            idat.append(body)
        elif typ == b'IEND':
            break
    if w is None:
        raise ValueError('PNG without IHDR')
    raw = zlib.decompress(b''.join(idat)); stride = w * ch
    out = bytearray(h * stride); prev = bytearray(stride); p = 0
    for y in range(h):
        f = raw[p]; line = bytearray(raw[p + 1:p + 1 + stride]); p += 1 + stride
        if f == 1:
            for i in range(ch, stride): line[i] = (line[i] + line[i - ch]) & 255
        elif f == 2:
            for i in range(stride): line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride): line[i] = (line[i] + (((line[i - ch] if i >= ch else 0) + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0; b = prev[i]; c = prev[i - ch] if i >= ch else 0
                pa = abs(b - c); pb = abs(a - c); pc = abs(a + b - 2 * c)
                pr = a if pa <= pb and pa <= pc else b if pb <= pc else c
                line[i] = (line[i] + pr) & 255
        elif f > 4:
            raise ValueError('bad PNG filter')
        out[y * stride:(y + 1) * stride] = line; prev = line
    return w, h, ch, out


def encode_png(w, h, rgb):
    """RGB bytes -> PNG (used by the tests and to write diff captures)."""
    raw = b''.join(b'\x00' + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))
    def chunk(t, b): return struct.pack('>I', len(b)) + t + b + struct.pack('>I', zlib.crc32(t + b) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')


def grid(img, cells=(48, 27), mask=()):
    """Mean luma per cell of a cells[0] x cells[1] grid: the comparison runs on these, which absorbs noise and 1-px shifts."""
    w, h, ch, px = img
    gx, gy = cells; sums = [0] * (gx * gy); cnt = [0] * (gx * gy)
    step_x = max(1, w // 240); step_y = max(1, h // 135)        # subsample: keeps pure Python fast on 1920x720
    for y in range(0, h, step_y):
        cy = min(gy - 1, y * gy // h); base = y * w * ch
        for x in range(0, w, step_x):
            i = base + x * ch
            l = (px[i] * 3 + px[i + 1] * 6 + px[i + 2]) // 10 if ch >= 3 else px[i]
            c = cy * gx + min(gx - 1, x * gx // w); sums[c] += l; cnt[c] += 1
    out = [s / n if n else 0 for s, n in zip(sums, cnt)]
    for (x0, y0, x1, y1) in mask:                      # masked cells are forced to 0 so they never differ
        for cy in range(gy):
            for cx in range(gx):
                if x0 <= (cx + .5) / gx <= x1 and y0 <= (cy + .5) / gy <= y1: out[cy * gx + cx] = 0
    return out


def is_blank(png, thresh=6, frac=0.002):
    """True if (almost) every pixel is black: the HMI has not drawn yet (or the renderer is dead). Never store or compare such a frame."""
    w, h, ch, px = decode_png(png)
    g = grid((w, h, ch, px), (48, 27))
    return sum(1 for v in g if v > thresh) / len(g) <= frac


def compare(ref_png, new_png, cell_tol=12.0, max_bad_frac=0.03, mask=()):
    """Tolerant diff. A cell is "different" if its mean luma moved by more than cell_tol (0-255). The screens match when
    at most max_bad_frac of the cells differ. Different sizes never match. Returns (ok, bad_fraction, max_delta)."""
    a, b = decode_png(ref_png), decode_png(new_png)
    if (a[0], a[1]) != (b[0], b[1]):
        return False, 1.0, 255.0
    ga, gb = grid(a, mask=mask), grid(b, mask=mask)
    d = [abs(x - y) for x, y in zip(ga, gb)]
    bad = sum(1 for v in d if v > cell_tol) / len(d)
    return bad <= max_bad_frac, bad, max(d)


# ---- API client ---------------------------------------------------------------------------------------------------------
class Api:
    def __init__(self, base): self.base = base.rstrip('/')

    def call(self, path, body=None, raw=False, timeout=30):
        req = urllib.request.Request(self.base + '/api/' + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'}, method='GET' if body is None else 'POST')
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
        return b if raw else json.loads(b or b'{}')

    def status(self): return self.call('run/status')

    def step(self, s):
        if 'key' in s:
            self.call('input/key', {'code': s['key'], 'val': 1}); time.sleep(0.08); self.call('input/key', {'code': s['key'], 'val': 0})
        elif 'rotor' in s: self.call('input/rotor', {'delta': int(s['rotor'])})
        elif 'tilt' in s: self.call('input/tilt', {'dir': s['tilt']})
        elif 'wait' in s: time.sleep(float(s['wait'])); return
        elif s.get('home'):
            for h in HOME: self.step(h)
            return
        else: raise ValueError('unknown step %r' % (s,))
        time.sleep(0.15)

    def boot(self, env, timeout, cold):
        st = self.status()
        if st.get('state') in ('booting', 'running') and st.get('env') == env:
            print('environment %s already %s' % (env, st['state']))
        else:
            self.call('env/%s/start' % env, {'cold': bool(cold)})
        t0 = time.time(); last = ''
        while time.time() - t0 < timeout:
            st = self.status()
            if st.get('error'): raise RuntimeError('boot error: %s' % st['error'])
            msg = '%s %s%%' % (st.get('boot_step'), st.get('boot_pct'))
            if msg != last: print('  boot: %s' % msg); last = msg
            if st.get('state') == 'running' and st.get('frame_seq', 0) > 0: return st
            time.sleep(2)
        raise TimeoutError('environment did not reach "running" within %ds' % timeout)

    def stable_screen(self, timeout=12, cell_tol=12.0):
        """Screenshot once two grabs 0.7 s apart agree (animations done); the last one after `timeout` s anyway."""
        prev = self.screen(); t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(0.7); cur = self.screen()
            if compare(prev, cur, cell_tol, 0.0)[0]: return cur
            prev = cur
        return prev

    def screen(self, timeout=30):
        """A non-blank screenshot; waits up to `timeout` s for the HMI to draw something."""
        t0 = time.time()
        while True:
            try:
                png = self.call('run/screen.png', raw=True)
                if not is_blank(png): return png
            except urllib.error.HTTPError as e:
                if e.code != 404: raise
            if time.time() - t0 > timeout:
                raise RuntimeError('the screen stayed black for %ds (HMI not drawing; check the environment, logs/renderer.log)' % timeout)
            time.sleep(0.5)


def wait_server(api, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try: api.status(); return
        except (urllib.error.URLError, ConnectionError, OSError): time.sleep(0.5)
    raise RuntimeError('no IDEmu server at %s' % api.base)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--env', required=True, help='environment id, e.g. f30-bmw')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--spawn', action='store_true', help='start the IDEmu server on --port (and stop it at the end)')
    ap.add_argument('--refs', help='reference directory (default ~/.idemu-regression/<env>)')
    ap.add_argument('--update', action='store_true', help='store the captures as the new references')
    ap.add_argument('--scenes', help='JSON file with the scene list')
    ap.add_argument('--only', help='comma-separated scene names')
    ap.add_argument('--boot-timeout', type=int, default=600)
    ap.add_argument('--settle', type=float, default=3.0, help='seconds to wait after boot before the first scene')
    ap.add_argument('--cold', action='store_true', help='cold boot (no snapshot)')
    ap.add_argument('--cell-tol', type=float, default=12.0, help='luma change (0-255) a grid cell may show before it counts as different')
    ap.add_argument('--max-bad', type=float, default=0.03, help='fraction of different cells tolerated')
    ap.add_argument('--stop', action='store_true', help='stop the environment when done')
    a = ap.parse_args(argv)

    refs = a.refs or os.path.join(os.path.expanduser('~'), '.idemu-regression', a.env)
    os.makedirs(refs, exist_ok=True)
    scenes = json.load(open(a.scenes)) if a.scenes else DEFAULT_SCENES
    if a.only: scenes = [s for s in scenes if s['name'] in a.only.split(',')]
    api = Api('http://127.0.0.1:%d' % a.port); proc = None
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    rc = 0
    try:
        if a.spawn:
            proc = subprocess.Popen([sys.executable, '-m', 'idemu', 'gui', '--port', str(a.port), '--no-browser'], cwd=root)
        wait_server(api)
        api.boot(a.env, a.boot_timeout, a.cold)
        time.sleep(a.settle)
        for sc in scenes:
            for s in sc['steps']: api.step(s)
            png = api.stable_screen(cell_tol=a.cell_tol); ref = os.path.join(refs, sc['name'] + '.png')
            if a.update or not os.path.exists(ref):
                open(ref, 'wb').write(png); print('STORED  %s -> %s' % (sc['name'], ref)); continue
            ok, bad, mx = compare(open(ref, 'rb').read(), png, a.cell_tol, a.max_bad, sc.get('mask', ()))
            print('%s  %-14s different cells %.1f%% (max luma delta %.0f)' % ('PASS' if ok else 'FAIL', sc['name'], bad * 100, mx))
            if not ok:
                rc = 1; fail = os.path.join(refs, sc['name'] + '.FAILED.png'); open(fail, 'wb').write(png)
        if a.stop: api.call('env/%s/stop' % a.env, {})
    except (RuntimeError, TimeoutError, urllib.error.URLError, OSError, ValueError) as e:
        print('ERROR: %s' % e); rc = 2
    finally:
        if proc: proc.terminate()
    return rc


if __name__ == '__main__':
    sys.exit(main())
