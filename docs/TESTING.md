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
Boots an environment through the local server (`POST /api/env/<id>/start`, polling `GET /api/run/status`), sends
`/api/input/key`, `/api/input/rotor`, `/api/input/tilt`, grabs `GET /api/run/screen.png` for `home`, `checkcontrol` and `media`
and compares each with a stored reference. The diff is tolerant: both images are reduced to a 48x27 grid of mean brightness and
the test fails only if more than 3 % of the cells moved by more than 12/255 (`--max-bad`, `--cell-tol`). Size changes always fail.

```bash
python3 -m idemu gui --port 8765 --no-browser &      # or pass --spawn
python3 tools/regression/screenshot_test.py --env f30-bmw --update   # store references (check them by eye once)
python3 tools/regression/screenshot_test.py --env f30-bmw            # compare; exit 0 pass, 1 mismatch, 2 error
```

* References are BMW HMI screenshots, so they are firmware-derived: they live in `~/.idemu-regression/<env>/`, outside the repo,
  and `tools/regression/refs/` is git-ignored. Do not commit or publish them. Mismatches are written next to them as `<scene>.FAILED.png`.
* The scene steps are in `DEFAULT_SCENES` or a JSON file (`--scenes`). The `checkcontrol` path is a best-effort guess for iDrive 6 and
  has not been verified against a booted environment: adjust it once and re-run with `--update`.
* Keep the vehicle state fixed (CAN scenario, language, clock hidden or tolerated) or the references will drift.
