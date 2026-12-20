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
* Scenes are `DEFAULT_SCENES` or a JSON file (`--scenes`; steps `key`, `rotor`, `tilt`, `wait`, `home`; optional `mask` = ignored screen rectangles as
  fractions). Key 8 is the controller press. Every default scene starts with the same `HOME` macro (MEDIA, 6 x BACK, rotor to the first tile)
  because the HMI remembers focus per list and the zoom of the home strip: without a canonical start the same steps give different screens.
  Lists clamp at both ends, so use `rotor -15` before a relative `rotor N` inside a submenu. The paths were verified on `f30-bmw` (iDrive 6, pt-BR
  menus, Check Control under Meu Veiculo > Status do veiculo); other generations or languages need their own `--scenes` file.
* The home scene masks the Navegacao tile (live map, sometimes still black when grabbed). Each capture is taken only when two grabs 0.7 s apart agree.
  An all-black frame is never stored or compared (the run fails after 30 s instead): a fast boot from a snapshot can leave the renderer black.
* Verified on f30-bmw: three consecutive runs pass with 0.0 % different cells; a wrong menu entry (35 %) and a moved list focus (38 %) fail with exit 1.
  A change below ~3 % of the screen (a clock digit, one icon) is tolerated by design: use `--max-bad 0` if you want to see it.
* Keep the vehicle state fixed (CAN scenario, language, clock hidden or tolerated) or the references will drift.
