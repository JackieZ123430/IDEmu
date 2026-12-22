#!/usr/bin/env python3
"""Screenshot regression test for IDEmu: iDrive 5, 6, 7 and 8 (stdlib only).

Boots an environment through the private API of a local IDEmu server, drives the HMI (keys, rotor, tilt, touch), grabs
GET /api/run/screen.png after each scene and compares it with a stored reference using a tolerant block diff.

  python3 tools/regression/screenshot_test.py --env f30-bmw --update     # store the references (look at them once)
  python3 tools/regression/screenshot_test.py --env f30-bmw              # compare
  python3 tools/regression/screenshot_test.py --env f30-bmw --spawn      # start (and stop) a private server on --port

The profile (id5, id6, id7, id8) is picked from the environment. References live in ~/.idemu-regression/<env>/ (--refs):
they are screenshots of the BMW HMI, i.e. firmware-derived, and must NEVER be stored in the repository.

Exit: 0 every scene matches (FLAKY = matched on a retry), 1 a scene differs, 2 no verdict (setup, boot, HMI restart, unstable
screen, missing or foreign reference). Full guide: docs/TESTING.md.
"""
import argparse
import contextlib
import functools
import http.client
import json
import os
import signal
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib

try:
    import fcntl
except ImportError:                                            # Windows
    fcntl = None

# ---- profiles -----------------------------------------------------------------------------------------------------------
# A scene is {"name", "steps", "mask"}; every scene starts from the profile's "home" steps, because the HMI remembers the focus of each list.
# Steps: {"key": code} {"rotor": n} {"tilt": "left"} {"tap": [x, y]} {"wait": s}. Tap and mask coordinates are fractions of the screen.
# Keys: 1 MENU, 2 BACK, 3 OPTION, 4 MEDIA, 5 MAP, 6 COM, 7 NAV, 8 controller press. After each input the tool waits for the screen to go quiet,
# so "wait" is only for content that arrives late. Lists clamp at both ends: TOP goes to the first entry before counting from it.
TOP, PUSH, BACK, MEDIA, MENU = {'rotor': -15}, {'key': 8}, {'key': 2}, {'key': 4}, {'key': 1}
PROFILES = {
    # BACK x 6 from inside MEDIA always ends on the main menu; MENU does not (on the main menu it opens "last used").
    'id5': {'home': [MEDIA] + [BACK] * 6 + [TOP], 'scenes': [
        {'name': 'home', 'steps': []},
        # My Vehicle (4th) -> Vehicle status (3rd) -> toolbar -> Check Control (3rd icon)
        {'name': 'checkcontrol', 'steps': [{'rotor': 3}, PUSH, TOP, {'rotor': 2}, PUSH, {'tilt': 'left'}, TOP, {'rotor': 2}, PUSH]},
        {'name': 'media', 'steps': [MEDIA, TOP]}]},
    'id6': {'home': [MEDIA] + [BACK] * 6 + [TOP], 'scenes': [
        # the Navigation tile is a live map, sometimes still black
        {'name': 'home', 'steps': [], 'mask': [[0.62, 0.08, 0.95, 0.97]]},
        # My Vehicle (5th tile) -> Vehicle status (4th) -> toolbar: counted from its end, the tyre icon at the top depends on the coding
        {'name': 'checkcontrol', 'steps': [{'rotor': 4}, PUSH, TOP, {'rotor': 3}, PUSH, {'tilt': 'left'}, {'rotor': 15}, {'rotor': -1}, PUSH]},
        {'name': 'media', 'steps': [MEDIA, TOP]}]},
    # every screen has the clock and status icons that come and go (and push their neighbours) at the top right
    'id7': {'home': [MEDIA, MENU, TOP], 'mask': [[0.70, 0.0, 1.0, 0.10]], 'scenes': [
        {'name': 'home', 'steps': [], 'mask': [[0.54, 0.13, 0.99, 0.51], [0.84, 0.62, 0.99, 0.90]]},      # clock widget, day of the month
        {'name': 'checkcontrol', 'steps': [{'rotor': 2}, PUSH, TOP, {'rotor': 1}, PUSH]},                  # CAR -> Vehicle status -> Check Control
        {'name': 'media', 'steps': [MEDIA, TOP]}]},
    # touch and controller together: the tiles of the menu are easier to reach by tap, the entries below the fold by rotor. Clock and status icons as on id7
    'id8': {'home': [MENU, TOP], 'mask': [[0.79, 0.0, 1.0, 0.10]], 'scenes': [
        # the wallpaper is animated and shines through the edges of the widgets and the bottom bar: compare the two widgets, or the media pop-up
        {'name': 'home', 'steps': [], 'mask': [[0.0, 0.0, 1.0, 0.04], [0.28, 0.0, 1.0, 0.89], [0.0, 0.0, 0.025, 0.89], [0.0, 0.81, 1.0, 0.93]]},
        # bottom bar: apps -> Vehicle -> Vehicle status (last tile) -> Check Control (last but one; tyres and oil above it depend on the coding)
        {'name': 'checkcontrol', 'steps': [{'tap': [0.55, 0.93]}, {'tap': [0.05, 0.70]}, {'rotor': 40}, PUSH, {'rotor': 15}, {'rotor': -1}, PUSH]},
        # twice: after a boot the focus is in the lower row, and the first turn stops at the end of the upper one
        {'name': 'media', 'steps': [MEDIA, TOP, TOP], 'mask': [[0.0, 0.0, 1.0, 0.25], [0.71, 0.0, 1.0, 0.89], [0.0, 0.71, 1.0, 0.89]]}]},
}


class NoVerdict(Exception):
    """The run cannot say whether the screens regressed (exit 2)."""


class HmiRestarted(NoVerdict):
    pass


def pick_profile(env):
    """Profile name for an environment (GET /api/env/<id>). Unknown generations are an error, never a silent fallback to another one's scenes."""
    kind, ver = env.get('kind') or '', str((env.get('coding') or {}).get('hmi_version') or '')
    if kind == 'mgu7':
        if env.get('role') != 'rse': return 'id7'
    elif kind == 'mgu22': return 'id8'
    elif not kind:
        if ver.startswith('id5'): return 'id5'
        if ver.startswith('id6'): return 'id6'
    raise NoVerdict('no built-in scenes for this environment (kind=%r role=%r hmi_version=%r): pass --profile or --scenes' % (kind, env.get('role'), ver))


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
    if len(raw) < h * (stride + 1): raise ValueError('truncated PNG')
    if not any(raw[0:h * (stride + 1):stride + 1]):            # filter 0 on every row (what IDEmu writes): just drop the filter bytes
        return w, h, ch, b''.join([raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)] for y in range(h)])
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


CELLS = (48, 27)


@functools.lru_cache(maxsize=16)
def cells(png):
    """(w, h, mean luma per cell, luma range per cell) on a 48 x 27 grid: comparing means absorbs noise and 1-px shifts."""
    w, h, ch, px = decode_png(png)
    gx, gy = CELLS; n = gx * gy; sums, cnt, lo, hi = [0] * n, [0] * n, [255] * n, [0] * n
    sx, sy = max(1, w // 240), max(1, h // 135)                 # subsample: keeps pure Python fast on 2880x960
    cols = [(x * ch, min(gx - 1, x * gx // w)) for x in range(0, w, sx)]
    for y in range(0, h, sy):
        row = min(gy - 1, y * gy // h) * gx; base = y * w * ch
        for off, cx in cols:
            i = base + off
            v = (px[i] * 3 + px[i + 1] * 6 + px[i + 2]) // 10 if ch >= 3 else px[i]
            c = row + cx; sums[c] += v; cnt[c] += 1
            if v < lo[c]: lo[c] = v
            if v > hi[c]: hi[c] = v
    return w, h, [s / k if k else 0 for s, k in zip(sums, cnt)], [max(0, b - a) for a, b in zip(lo, hi)]


def masked(i, mask):
    gx, gy = CELLS; x, y = (i % gx + .5) / gx, (i // gx + .5) / gy
    return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in mask)


def is_blank(png):
    """True if the HMI has not drawn a UI yet: all black, or just a background gradient. Text and icons give cells with a wide luma range.
    The top right corner does not count: the clock is there before the rest."""
    gx = CELLS[0]
    return sum(1 for i, r in enumerate(cells(png)[3]) if r > 60 and not (i % gx >= 38 and i // gx < 4)) < 8


def compare(ref_png, new_png, cell_tol=12.0, max_bad_frac=0.01, mask=()):
    """Tolerant diff. A cell differs if its mean luma moved by more than cell_tol (0-255); the screens match when at most
    max_bad_frac of the unmasked cells differ. Different sizes never match. Returns (ok, bad_fraction, max_delta)."""
    return diff(ref_png, new_png, cell_tol, max_bad_frac, mask)[:3]


def diff(ref_png, new_png, cell_tol=12.0, max_bad_frac=0.01, mask=()):
    """compare() plus the bounding box of the difference as screen fractions (or None)."""
    (w, h, a, _), (w2, h2, b, _) = cells(ref_png), cells(new_png)
    if (w, h) != (w2, h2): return False, 1.0, 255.0, (0.0, 0.0, 1.0, 1.0)
    d = [(i, abs(x - y)) for i, (x, y) in enumerate(zip(a, b)) if not (mask and masked(i, mask))]
    if not d: raise ValueError('the mask covers the whole screen')
    bad = [i for i, v in d if v > cell_tol]; frac = len(bad) / len(d); gx, gy = CELLS; box = None
    if bad:
        xs, ys = [i % gx for i in bad], [i // gx for i in bad]
        box = (min(xs) / gx, min(ys) / gy, (max(xs) + 1) / gx, (max(ys) + 1) / gy)
    return frac <= max_bad_frac, frac, max(v for _, v in d), box


# ---- API client ---------------------------------------------------------------------------------------------------------
class Api:
    def __init__(self, base, pace=1.0):
        self.base = base.rstrip('/'); self.pace = pace; self.size = None; self.env = None; self.health0 = None; self.anchor = None; self.slowest = 0.0; self.settle = 30.0

    def call(self, path, body=None, raw=False, timeout=30):
        """One request. Reads are retried (a loaded host times out now and then); inputs never are: a repeated key press is a different test."""
        tries = 4 if body is None else 1
        for n in range(tries):
            try:
                req = urllib.request.Request(self.base + '/api/' + path, data=None if body is None else json.dumps(body).encode(),
                                             headers={'Content-Type': 'application/json'}, method='GET' if body is None else 'POST')
                with urllib.request.urlopen(req, timeout=timeout) as r: b = r.read()
                return b if raw else json.loads(b or b'{}')
            except urllib.error.HTTPError as e:
                if e.code == 404: raise
                try: why = json.loads(e.read()).get('error')
                except (ValueError, AttributeError, OSError): why = None
                raise NoVerdict('%s: HTTP %d %s' % (path, e.code, why or ''))
            except (OSError, http.client.HTTPException) as e:
                if n == tries - 1: raise NoVerdict('%s: %s' % (path, e))
                time.sleep(0.5 * (n + 1) * self.pace)

    def status(self): return self.call('run/status')

    # ---- did the HMI survive? ----
    def health(self):
        """(status, number of HMI exits). iDrive 8 counts them in the status; iDrive 5/6 print IDEMU_HMI_EXIT on the guest console."""
        st = self.status(); n = st.get('hmi_exits') or 0
        if not st.get('kind'):
            n = sum('IDEMU_HMI_EXIT' in str(x) for x in self.call('logs?name=guest&tail=100000').get('lines', []))
        return st, n

    def check_alive(self):
        st, n = self.health()
        if st.get('state') != 'running' or st.get('env') != self.env:
            raise NoVerdict('the environment stopped during the test: state %s, env %s, error %s' % (st.get('state'), st.get('env'), st.get('error')))
        if self.health0 is not None:
            st0, n0 = self.health0
            if n > n0 or st.get('uptime_s', 0) < st0.get('uptime_s', 0):
                self.health0 = (st, n)
                raise HmiRestarted('the HMI restarted during the test')
        self.health0 = (st, n)

    def recover(self):
        """After an HMI restart: wait for its UI, then take the new state as the baseline."""
        self.health0 = None; self.screen(timeout=180); time.sleep(self.settle * self.pace); self.health0 = self.health()

    # ---- input ----
    def step(self, s):
        if 'wait' in s: time.sleep(float(s['wait']) * self.pace); return
        seq = self.status().get('frame_seq', 0)
        if 'key' in s:
            self.call('input/key', {'code': s['key'], 'val': 1}); time.sleep(0.1); self.call('input/key', {'code': s['key'], 'val': 0})
        elif 'rotor' in s: self.call('input/rotor', {'delta': int(s['rotor'])})
        elif 'tilt' in s: self.call('input/tilt', {'dir': s['tilt']})
        elif 'tap' in s:
            w, h = self.size or cells(self.screen())[:2]
            p = {'x': int(s['tap'][0] * w), 'y': int(s['tap'][1] * h)}
            self.call('input/click', dict(p, down=True)); time.sleep(0.12); self.call('input/click', dict(p, down=False))
        else: raise NoVerdict('unknown step %r' % (s,))
        # A press or tap on a scene's path always changes the screen, but in two parts: the pressed look, a pause while the next screen loads, then
        # that screen. A rotor step at the end of a list, or BACK on the main menu, changes nothing.
        opens = 'tap' in s or s.get('key') == 8
        self.quiet(seq, react=8.0 if opens or 'tilt' in s else 2.0, still=2.5 if opens else 0.8)

    def quiet(self, seq, react=2.0, still=0.8, cap=8.0):
        """Wait for the reaction to an input: first a new frame, then `still` s without one. Some inputs change nothing, so the first wait
        ends after `react` s, or after 3x the slowest reaction seen in this run if that is longer (10 s at most): this follows the real speed
        of a loaded host, which fixed sleeps do not. Screens that never stop drawing go on `cap` s after the first frame."""
        t0 = t_chg = time.time(); first = None; react = max(react, min(10.0, 3 * self.slowest)); poll = 0.08 * min(1.0, self.pace)
        while True:
            time.sleep(poll); now = time.time(); cur = self.status().get('frame_seq', 0)
            if cur != seq:
                seq = cur; t_chg = now
                if first is None: first = now; self.slowest = max(self.slowest, now - t0)
            if first is None:
                if now - t0 > react * self.pace: return
            elif now - first > cap * self.pace or now - t_chg > still * self.pace: return

    # ---- screen ----
    def screen(self, timeout=30):
        """A screenshot with a UI on it; waits up to `timeout` s for the HMI to draw one."""
        t0 = time.time()
        while True:
            try:
                png = self.call('run/screen.png', raw=True)
                if not is_blank(png): self.size = cells(png)[:2]; return png
            except urllib.error.HTTPError: pass                # 404: no frame yet
            if time.time() - t0 > timeout * self.pace:
                if self.health0: self.check_alive()            # a restarting HMI also leaves the screen empty: say so, and let the scene be retried
                raise NoVerdict('no UI on the screen for %d s (black or background only): see logs/renderer.log of the environment' % (timeout * self.pace))
            time.sleep(0.5 * self.pace)

    def stable_screen(self, mask=(), cell_tol=12.0, timeout=15):
        """(png, settled): a screenshot once three grabs 0.6 s apart agree outside the mask."""
        prev = self.screen(); same = 0; t0 = time.time()
        while time.time() - t0 < timeout * self.pace:
            time.sleep(0.6 * self.pace); cur = self.screen()
            same = same + 1 if compare(prev, cur, cell_tol, 0.0, mask)[0] else 0
            if same == 2: return cur, True
            prev = cur
        return prev, False

    def capture(self, profile, sc, cell_tol):
        if not sc.get('no_home'): self.go_home(profile, cell_tol, verify=bool(sc['steps']))
        for s in sc['steps']: self.step(s)
        png, ok = self.stable_screen(sc_mask(profile, sc), cell_tol); self.check_alive()
        if ok and is_home(sc): self.anchor = png, sc_mask(profile, sc)
        return png, ok

    def go_home(self, profile, cell_tol, verify=True):
        """The home steps, again if they did not lead home: a loaded HMI may react to an input after the next one was sent, and counting
        entries from the wrong place ends on another screen. Without a known home screen (`anchor`) it only waits for the screen to settle.
        A home that never matches is left to the scenes to report."""
        for _ in range(3 if verify and self.anchor else 1):
            for s in profile['home']: self.step(s)
            if not verify: return
            mask = self.anchor[1] if self.anchor else profile.get('mask', ()); png, _ = self.stable_screen(mask, cell_tol)
            if not self.anchor or compare(self.anchor[0], png, cell_tol, 0.01, mask)[0]: return
            self.check_alive()

    # ---- environment ----
    def boot(self, env, timeout, cold):
        """Bring the environment up. Returns True if this call started it (so that only then it may be stopped)."""
        st = self.status(); self.env = env; started = False
        if st.get('state') in ('booting', 'running'):
            if st.get('env') != env: raise NoVerdict('this server is running %s; stop it or use another server (--port, --spawn)' % st.get('env'))
            print('environment %s already %s%s' % (env, st['state'], ' (--cold ignored)' if cold else ''))
        else:
            who = used_elsewhere(env)
            if who: raise NoVerdict('environment %s is in use by another IDEmu (pid %s): starting it here would break both' % (env, who))
            self.call('env/%s/start' % env, {'cold': bool(cold)}, timeout=180); started = True
        try:
            t0 = time.time(); last = ''
            while time.time() - t0 < timeout:
                st = self.status()
                if st.get('error') or st.get('state') not in ('booting', 'running'): raise NoVerdict('boot failed: %s' % (st.get('error') or st.get('state')))
                msg = st.get('boot_step') or ''
                if msg != last: print('  boot: %s %s%%' % (msg, st.get('boot_pct'))); last = msg
                if st.get('state') == 'running' and st.get('frame_seq', 0) > 0: self.health0 = self.health(); return started
                time.sleep(1)
            raise NoVerdict('the environment did not reach "running" within %d s' % timeout)
        except BaseException:
            if started: self.stop()
            raise

    def stop(self):
        try: self.call('env/%s/stop' % self.env, {}, timeout=90)
        except (NoVerdict, OSError) as e: print('could not stop %s: %s' % (self.env, e))


def is_home(sc): return not sc['steps'] and not sc.get('no_home')


def sc_mask(profile, sc): return list(profile.get('mask', ())) + list(sc.get('mask', ()))


def used_elsewhere(env):
    """pid of a VM already running this environment (any checkout: they share /tmp/idemu-<uid>/<env>), or None. iDrive 8 VMs also share one
    RAM object, but the server that starts the second one is the one that reports that."""
    if os.name == 'nt': return None
    try: out = subprocess.run(['ps', '-axww', '-o', 'pid=,command='], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError): return None
    return find_vm(out, '/idemu-%d/%s/' % (os.getuid(), env))


def find_vm(ps_out, needle):
    for line in ps_out.splitlines():
        pid, _, cmd = line.strip().partition(' ')
        if 'qemu-system' in cmd and needle in cmd: return pid
    return None


@contextlib.contextmanager
def only_one(port):
    """Two tests driving the same server would press each other's buttons."""
    f = open(os.path.join(tempfile.gettempdir(), 'idemu-regression-%d.lock' % port), 'w')
    try:
        if fcntl:
            try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError: raise NoVerdict('another regression test is using the server on port %d' % port)
        yield
    finally: f.close()


def server_up(api):
    try: urllib.request.urlopen(api.base + '/api/run/status', timeout=5).read(); return True
    except (OSError, http.client.HTTPException): return False


# ---- references ---------------------------------------------------------------------------------------------------------
def write(path, data):
    with open(path + '.tmp', 'wb') as f: f.write(data)
    os.replace(path + '.tmp', path)


def fingerprint(profile_name, env):
    """What the references depend on besides the code under test."""
    c = env.get('coding') or {}
    return {'profile': profile_name, 'language': c.get('language'), 'display': c.get('display'), 'hmi_version': c.get('hmi_version')}


def in_git(path):
    """The git work tree that would track files in `path`, or None (ignored paths are fine)."""
    d = os.path.abspath(path)
    while not os.path.exists(d): d = os.path.dirname(d)
    try:
        r = subprocess.run(['git', '-C', d, 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
        if r.returncode: return None
        probe = os.path.join(os.path.abspath(path), 'home.png')
        return None if subprocess.run(['git', '-C', d, 'check-ignore', '-q', probe]).returncode == 0 else r.stdout.strip()
    except OSError: return None


def visit(api, profile, sc, a):
    """One capture. An HMI restart says nothing about the screen, so it does not use up one of the scene's attempts; the third in a row ends the run."""
    for n in range(3):
        try: return api.capture(profile, sc, a.cell_tol)
        except HmiRestarted:
            if n == 2: raise
            print('  %s: the HMI restarted, trying again' % sc['name']); api.recover()


def run_scene(api, profile, sc, ref, a):
    """One scene with retries -> 'PASS' | 'FLAKY' | 'FAIL' | 'UNSTABLE'."""
    mask = sc_mask(profile, sc); res = 'UNSTABLE'; note = ''; fail = ref[:-4] + '.FAILED.png'; flaky = ref[:-4] + '.FLAKY.png'
    for f in (fail, flaky):                                    # evidence of an earlier run
        if os.path.exists(f): os.unlink(f)
    with open(ref, 'rb') as f: want = f.read()
    for n in range(a.retries + 1):
        png, settled = visit(api, profile, sc, a)
        ok, bad, mx, box = diff(want, png, a.cell_tol, a.max_bad, mask)
        note = 'different cells %.1f%% (max luma delta %.0f)' % (bad * 100, mx)
        if ok:                                                 # a match is a match, even if something small still moves
            if os.path.exists(fail): os.replace(fail, flaky)   # what the first try showed
            res = 'FLAKY' if n else 'PASS'; break
        res = 'FAIL' if settled else 'UNSTABLE'; write(fail, png)
        if box: note += ' in x %.2f-%.2f y %.2f-%.2f' % (box[0], box[2], box[1], box[3])
        if n < a.retries: print('  %s: %s %s, trying again' % (sc['name'], res, note)); time.sleep(10 * (n + 1) * a.pace)
    print('%-8s %-14s %s' % (res, sc['name'], note)); return res


def store_scene(api, profile, sc, ref, a):
    """Store a reference only if two independent visits to the scene give the same settled screen."""
    mask = sc_mask(profile, sc); prev = None; why = ''
    for n in range(a.retries + 2):
        png, settled = visit(api, profile, sc, a)
        if not settled: prev = None; why = 'the screen never settles (mask the moving part)'; continue
        if prev is not None:
            ok, bad, _, _ = diff(prev, png, a.cell_tol, a.max_bad, mask)
            if ok:
                write(ref, png)
                for f in (ref[:-4] + '.FAILED.png', ref[:-4] + '.FLAKY.png'):
                    if os.path.exists(f): os.unlink(f)
                print('STORED   %-14s %s' % (sc['name'], ref)); return 'STORED'
            why = 'two visits differ in %.1f%% of the cells' % (bad * 100)
        prev = png
    print('UNSTABLE %-14s not stored: %s' % (sc['name'], why)); return 'UNSTABLE'


def test(api, a):
    env = api.call('env/%s' % a.env); name = a.profile or (None if a.scenes else pick_profile(env))
    profile = dict(PROFILES[name]) if name else {'home': []}
    if a.scenes:
        with open(a.scenes) as f: d = json.load(f)
        profile.update(d if isinstance(d, dict) else {'scenes': d})
    scenes = profile['scenes']
    if a.only:
        want = a.only.split(','); unknown = set(want) - {s['name'] for s in scenes}
        if unknown: raise NoVerdict('unknown scene(s) %s; this profile has %s' % (', '.join(sorted(unknown)), ', '.join(s['name'] for s in scenes)))
        scenes = [s for s in scenes if s['name'] in want]
    refs = a.refs or os.path.join(os.path.expanduser('~'), '.idemu-regression', a.env); repo = in_git(refs)
    if repo: raise NoVerdict('--refs %s is tracked by the git repository %s: HMI screenshots are firmware-derived and must stay out of git' % (refs, repo))
    os.makedirs(refs, exist_ok=True); path = lambda s: os.path.join(refs, s['name'] + '.png')
    meta_f = os.path.join(refs, 'meta.json'); fp = fingerprint(name or 'custom', env)
    if not a.update:                                           # before the boot: these need no VM
        missing = [s['name'] for s in scenes if not os.path.exists(path(s))]
        if missing: raise NoVerdict('no reference for %s in %s: run once with --update' % (', '.join(missing), refs))
        if os.path.exists(meta_f):
            with open(meta_f) as f: old = json.load(f)
            if old != fp: raise NoVerdict('the references are for another configuration (%s, now %s): run --update' % (old, fp))
    started = api.boot(a.env, a.boot_timeout, a.cold)
    try:
        try: api.screen(timeout=180)                           # "running" comes before the first UI, by minutes on a loaded host
        except HmiRestarted: api.recover()
        if started: time.sleep(a.settle * a.pace)              # services start after the UI: until then menu entries are "not available"
        for sc in profile['scenes']:                           # comparing: the stored home screen says whether the home steps worked
            if is_home(sc) and not a.update and os.path.exists(path(sc)):
                with open(path(sc), 'rb') as f: api.anchor = f.read(), sc_mask(profile, sc)
        res = [(store_scene if a.update else run_scene)(api, profile, sc, path(sc), a) for sc in scenes]
        if a.update and 'STORED' in res: write(meta_f, json.dumps(fp, indent=1).encode())
    finally:
        if started and (a.stop or a.spawn): api.stop()
    print('%s [%s]: %s' % (a.env, name or 'custom', ', '.join('%d %s' % (res.count(r), r) for r in sorted(set(res)))))
    return 1 if 'FAIL' in res else 2 if 'UNSTABLE' in res else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--env', required=True, help='environment id, e.g. f30-bmw')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--spawn', action='store_true', help='start a private IDEmu server on --port and stop it (and the environment) at the end')
    ap.add_argument('--profile', choices=sorted(PROFILES), help='default: from the environment')
    ap.add_argument('--scenes', help='JSON file: a scene list, or an object with "home", "mask" and "scenes"')
    ap.add_argument('--only', help='comma-separated scene names')
    ap.add_argument('--refs', help='reference directory (default ~/.idemu-regression/<env>)')
    ap.add_argument('--update', action='store_true', help='store the captures as the new references')
    ap.add_argument('--retries', type=int, default=2, help='extra attempts per scene (default 2)')
    ap.add_argument('--pace', type=float, default=1.0, help='multiply every wait (2 = a host twice as slow)')
    ap.add_argument('--boot-timeout', type=int, default=600)
    ap.add_argument('--settle', type=float, default=30.0, help='seconds to wait after a boot, once there is a UI, before the first scene (default 30)')
    ap.add_argument('--cold', action='store_true', help='cold boot (this rewrites the environment snapshot)')
    ap.add_argument('--cell-tol', type=float, default=12.0, help='luma change (0-255) a grid cell may show before it counts as different')
    ap.add_argument('--max-bad', type=float, default=0.01, help='fraction of different cells tolerated')
    ap.add_argument('--stop', action='store_true', help='stop the environment at the end, if this run started it')
    a = ap.parse_args(argv)
    api = Api('http://127.0.0.1:%d' % a.port, a.pace); api.settle = a.settle; proc = None
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        with only_one(a.port):
            if a.spawn:
                if server_up(api): raise NoVerdict('--spawn: a server is already running on port %d' % a.port)
                proc = subprocess.Popen([sys.executable, '-m', 'idemu', 'gui', '--port', str(a.port), '--no-browser'], cwd=root)
            t0 = time.time()
            while not server_up(api):
                if time.time() - t0 > (30 if proc else 3) or (proc and proc.poll() is not None): raise NoVerdict('no IDEmu server at %s' % api.base)
                time.sleep(0.5)
            return test(api, a)
    except (NoVerdict, OSError, ValueError, KeyError) as e:
        print('ERROR: %s' % (e if not isinstance(e, KeyError) else 'missing field %s' % e)); return 2
    finally:
        if proc:
            proc.terminate()
            try: proc.wait(30)
            except subprocess.TimeoutExpired: proc.kill()


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))      # unwind, so that a killed run does not leave its server and VM behind
    sys.exit(main())
