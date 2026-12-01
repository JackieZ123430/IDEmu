# Windows smoke test

Run on a clean Windows 10/11 x64 machine after downloading `IDEmu-windows-x64.zip` from a release.
The checks in section A also run on every push in GitHub Actions (`.github/workflows/windows-smoke.yml`).

## A. Automated (no firmware needed)
- [ ] `python -m unittest discover -s tests` is OK (tests that need `sh`, `openssl` or symlinks are skipped).
- [ ] `windows\Package.ps1 -NoBinaries` produces `dist\IDEmu-windows-x64-nobin.zip`.
- [ ] `python tools\release\check_release_zip.py <zip>` prints `ok` (no `mgu7`, `mgu22`, `cic`, `environments`, `packages`, images or snapshots inside).
- [ ] The embedded `python\python.exe -c "import idemu.server"` works from the unzipped folder.

## B. Package (manual, on the real release zip)
- [ ] The zip unpacks to a folder without long-path errors; `python tools\release\check_release_zip.py IDEmu-windows-x64.zip` is `ok`.
- [ ] `bin\` has `qemu-system-arm.exe` and `glhost.exe` plus their DLLs; `LICENSE`, `NOTICE`, `README.md` are present.
- [ ] `IDEmu.bat` opens the web interface (default `http://127.0.0.1:8765`) without installing anything; SmartScreen/firewall prompts are expected once.

## C. With your own firmware (manual)
- [ ] Interface: pick the PSdZData/SWFL folder, create an environment, build (iDrive 6 ~1 min), cold boot (~3 min).
- [ ] The HMI appears with the home tiles; the rotor turns and the focus moves; MENU/BACK/MEDIA buttons respond.
- [ ] Check Control opens; Media opens.
- [ ] Stop and restart the environment: no orphan `qemu-system-*.exe` or `glhost.exe` in Task Manager.
- [ ] `python tools\regression\screenshot_test.py --env <id>` passes against your local references (see [TESTING.md](TESTING.md)).
- [ ] Repeat for CIC and iDrive 7 if you ship them; iDrive 8 is slow under TCG (see [WINDOWS.md](WINDOWS.md)).

If something fails, attach `environments\<id>\logs\renderer.log` and `qemu.log` (they may contain firmware paths: review before posting).
