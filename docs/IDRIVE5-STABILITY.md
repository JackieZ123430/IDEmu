# iDrive 5: HMI restarts and input lag (before/after)

## Problem 1: the HMI crash-loops at startup and the boot was called "ready" anyway
- On a cold boot of an iDrive 5 environment, `HmiMain3D` often dies right after starting (SIGSEGV/SIGBUS, console shows `IDEMU_HMI_EXIT 138/139`;
  the guest log has "file preparation was NOT complete" asserts, so it looks like a startup race that gets worse when the host CPU is contended).
  `boot.sh` restarts it every ~3 s of death, and after 5 to 13 restarts it stays up. It happens with no input at all.
- `Runtime._boot_cold` counted the frames drawn by the dying HMI as "ready" and saved the fast-boot snapshot during the loop.
- Reproduced twice from a worktree and once from the main checkout (host load average 11 to 18, other emulators running). Not reproduced on 2026-12-01 at lighter load.

Fix (`idemu/runtime.py`): the console `IDEMU_HMI_EXIT` lines are counted (`hmi_restarts` in `GET /api/run/status`), every exit restarts the "ready" evaluation, and
a boot only becomes `running` (and snapshot-able) after `IDEMU_HMI_CALM` seconds (default 40) without an exit. Observed: 7 restarts, `ready` at 225 s instead of ~80 s.
The root cause of the HMI crash itself is **not** fixed.

## Problem 2: `input/tilt` held the request for 80 ms
The web UI sends input through one serial queue, so every tilt delayed the next input by 80 ms. `Runtime.pulse()` now sends press and release from one
ordered worker thread (pulses never overlap) and the request returns at once.

## Measurements (same environment, stable HMI, `/api/input/*` + `/api/run/status`; host load ~16 before, ~7 after, so treat the rotor numbers as equal within noise)
| metric | before | after |
|---|---|---|
| `input/tilt` response time | 84 ms (81-86) | <1 ms |
| 5 tilts + 1 rotor, serial client | 420 ms | 1 ms |
| rotor to new frame, 20 trials | median 47, p90 86, max 153 ms, 0 missed | median 38, p90 55, max 120 ms, 0 missed |

Not changed: the guest input thread polls every 15 ms (`src/shim/hook.c`, `input_pump`), which is fine next to the ~40 ms frame time.
A soak taken while the HMI was crash-looping (38 of 56 inputs without a frame) measured the crash loop, not the input path, and is not used.
