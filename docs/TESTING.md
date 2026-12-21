# Testing tools

| Tool | Needs firmware | Run |
|---|---|---|
| Unit tests | no | `python3 -m unittest discover -s tests` |
| Release package check | no | `python3 tools/release/check_release_zip.py dist/IDEmu-windows-x64.zip` |
| Screenshot regression | yes (a built environment) | `python3 tools/regression/screenshot_test.py --env <id>` |
| Windows CI | no | `.github/workflows/windows-smoke.yml`; manual list in [WINDOWS_SMOKE.md](WINDOWS_SMOKE.md) |

## Release package check
Exits 1 if a zip, tar or folder contains firmware-derived data: a path component named `mgu7`, `mgu22`, `cic`, `environments`,
`packages`, `PSdZData`, `cache`, or image/firmware files (`*.img`, `*.qcow2`, `*.swfl`, snapshots, `settings.json`).
`idemu/mgu7.py` is code and passes. `bin/glsl` and `bin/shader_index.txt` (the repo ignores them as a decompiled shader dump)
give a warning, or a failure with `--strict`. Run it before every release upload.

## Screenshot regression

Drives a real HMI (keys, rotor, tilt, touch) through the local server's API, grabs the screen and compares it with a reference
you stored earlier. Needs an environment you built from your own firmware. Standard library only.

```bash
python3 tools/regression/screenshot_test.py --env f30-bmw --port 8791 --spawn --update   # store references, then look at them
python3 tools/regression/screenshot_test.py --env f30-bmw --port 8791 --spawn            # compare
```

`--spawn` starts a private server and stops it, and the environment, at the end. Without it the tool uses the server already on
`--port` (8765 by default) and leaves the environment running unless you pass `--stop`; it never stops one it did not start.

### Results

| Exit | Lines | Meaning |
|---|---|---|
| 0 | `PASS`, `FLAKY` | Every scene matches. `FLAKY` needed a retry: fine once, worth a look if it repeats. |
| 1 | `FAIL` | The screen settled on something else, on every attempt. The line gives the area; the capture is `<scene>.FAILED.png` next to the reference. |
| 2 | `ERROR`, `UNSTABLE` | No verdict: boot failure, HMI restart, empty screen, a screen that never settles, no reference, or a reference for another configuration. |

### Profiles

The profile is chosen from the environment (`kind` and `coding.hmi_version`); `--profile` overrides it. CIC and the iDrive 7 rear
screen have none, so they need `--scenes`.

Each has three scenes: `home`, `checkcontrol` (the Check Control list) and `media`. Masked means not compared.

| Profile | Environment | Masked | Checked on |
|---|---|---|---|
| `id5` | NBTevo, `hmi_version` id5 | nothing | fast boot |
| `id6` | NBTevo, `hmi_version` id6 | map tile on `home` | fast boot |
| `id7` | MGU, head unit | clock and status icons; clock widget and day on `home` | boot from a snapshot |
| `id8` | MGU22 | clock and status icons; the animated wallpaper, so `home` compares only the two widgets and `media` only its pop-up | cold boot |

"Checked" means, on one environment of each: references stored, three runs that matched them, and one run with two paths changed on purpose that failed on
exactly those two scenes. Other codings, languages and displays are untested; the environments used pt_BR or en_GB.

Scene paths depend on the menus, so on the coding: an extra entry above the target moves it. Check the pictures after `--update`.

### Your own scenes

`--scenes file.json` takes a list of scenes, or an object that also replaces the profile's `home` and `mask`:

```json
{"home": [{"key": 4}, {"key": 1}, {"rotor": -15}],
 "mask": [[0.70, 0.0, 1.0, 0.10]],
 "scenes": [{"name": "settings", "steps": [{"rotor": 2}, {"key": 8}, {"rotor": -15}, {"rotor": 2}, {"key": 8}]}]}
```

* Steps: `key`, `rotor`, `tilt` (`up`, `down`, `left`, `right`), `tap` (`[x, y]`) and `wait` (seconds). Tap and mask coordinates are fractions of the screen.
* Keys: 1 MENU, 2 BACK, 3 OPTION, 4 MEDIA, 5 MAP, 6 COM, 7 NAV, 8 controller press. iDrive 7 ignores 5 and 7.
* `home` runs before every scene. The HMI remembers the focus of each list, so go to the top (`{"rotor": -15}`, lists clamp) before counting entries.
* `mask` hides live content: clocks, dates, maps, status icons.

### How it avoids false alarms

* After each input it waits for new frames and then for the drawing to stop. The wait grows with the slowest reaction seen in the run, so it follows
  a loaded host. `--pace 2` doubles every wait.
* Before counting entries it checks that the `home` steps really led to the stored home screen, and repeats them if not.
* A capture counts only when three grabs in a row agree. An empty screen (black, or background without a menu) is never compared.
* A scene that differs is retried from `home` (`--retries`, 2 by default). Reads are retried on timeouts; inputs never are.
* A reference is stored only when two separate visits to the scene agree.
* An HMI restart is detected and the scene repeated; if it keeps restarting the result is exit 2, not `FAIL`. On iDrive 5/6 a heavily loaded host does
  this (exit 138, the watchdog): close other emulators rather than raising `--pace`.
* It refuses an environment that another IDEmu is running, from any checkout: they share `/tmp/idemu-<uid>/<env>`. One test per server at a time.

Images are compared as a 48x27 grid of mean brightness: a cell differs when it moves by more than 12/255 (`--cell-tol`) and a scene fails when more than
1 % of the unmasked cells do (`--max-bad`), about 13 cells. A smaller change, such as one digit or a colour of equal brightness, is not seen.

### References stay out of git

References are screenshots of the BMW HMI, so they are firmware-derived: never commit or publish them. They live in `~/.idemu-regression/<env>/`, and
`--refs` refuses a folder that git would track. `meta.json` next to them records the profile, language and display. `--cold` rewrites the environment's snapshot.
