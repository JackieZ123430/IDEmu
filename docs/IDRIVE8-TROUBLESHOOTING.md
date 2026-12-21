# iDrive 8: boot that never finishes ("stuck at 95%")

Issue #30 (Windows on an x86 PC): the bar stops at 95% until the one-hour timeout.

## What the 95% means

The bar is **a time estimate, not measured progress**: `MguRuntime._boot_thread` (`idemu/mgu.py`) raises it with the elapsed time and caps it at 95%. It reaches 100% only when the
renderer (`mguhost`) has published its second frame. A bar parked at 95% only says that the HMI has not drawn yet.

## What the reporter's logs show

From the `console.log` and `renderer.log` posted in the issue (29 Nov 2026):

| Log | Seen | A boot that draws |
|---|---|---|
| `console.log`, touch line | `toque em` with **nothing after it** | `toque em /dev/input/eventN` |
| `renderer.log`, channels | **one** `canal novo`, opened by a secondary thread (pid 216, tid 411) | three or more: touch (`idemuinput`), HMI commands (`libidemuhmi.so`), GL |
| `renderer.log`, GL | no `ChooseConfig`, `CreateContext`, `superficie` or `quadro` | all of them |
| `console.log`, `IDEMU-HB` | HMI alive, 57 threads, memory flat at 605208 kB, no `IDEMU-HMI-EXIT` | memory keeps moving |

So the renderer, ANGLE and QEMU were fine and did find a guest channel. The boot stops **inside the guest, before the HMI's first EGL call**:

* `idemuinput` (IDEmu's touchscreen helper) had not created its device when the boot script looked, **and never opened its channel in the whole hour**. It was therefore not just slow: it most
  likely exited or never ran.
* The HMI never asked EGL for anything. `idemuwl`, IDEmu's minimal Wayland server, is started the same way as `idemuinput`; without it the HMI has nowhere to draw. That it also failed
  is the best explanation, but **it is not proven**: the old script sent the output of both helpers to files inside the guest, so the logs cannot say.

Both are executables that the image builder compiles on the user's PC. The one channel that was found most likely belongs to `libidemuhmi.so`, a shared library from the same build.

## What changed

* `tools/mgu/guest_boot.sh` waited a fixed second for each helper. It now waits until the touch device and the Wayland socket exist (up to 30 s each), which matters on slow TCG hosts.
* If a helper exits, the console says so with its status and last output: `IDEMU-HELPER-EXIT idemuwl status=...`. If one is not ready in time: `IDEMU-HELPER-MISSING`.
* If `idemuwl` exits, the boot **fails at once with that reason** instead of waiting for an hour.
* Every 30 s, and on any error, IDEmu writes `<environment>/logs/boot-diag.txt`: where the boot is, acceleration, processes, channels and GL state, and the end of the three logs. The home folder is
  replaced by `~`. It is also at `GET /api/logs?name=diag`.
* When the HMI's memory is flat for 2 minutes, the bar says "looks stuck: see logs/boot-diag.txt" and the guest prints an `IDEMU-STALL` block (helper, HMI and daemon logs, and where each HMI thread sleeps).

The script is read at every start, so no image rebuild is needed. None of this was run on Windows; the shell block and the log analysis have unit tests, which use the reporter's log lines.

## What to try and what to send

1. Start again with this version and attach `logs/boot-diag.txt` and `logs/console.log`.
2. If a helper exited, rebuild the iDrive 8 image. [PR #28](https://github.com/herrbimmer/IDEmu/pull/28) reports a working native Windows boot (i9-13900HX, firmware `007_023_004`), with the guest built by
   Zig 0.15.2 through `IDEMU_MGU_ZIG`. It is the only Windows boot reported to work so far, so it is worth trying with that toolchain.
