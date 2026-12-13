# iDrive 8: boot that never finishes ("stuck at 95%")

Issue #30 (Windows, x86 PC, iDrive 8 stops at 95% until the one-hour timeout).

## What the 95% means

The progress bar during an iDrive 8 boot is **a time estimate, not measured progress**: `MguRuntime._boot_thread` (`idemu/mgu.py`) raises it with the elapsed time and caps it
at 95% (about 11 minutes on TCG, 1 minute on HVF/WHPX). It reaches 100% only when the renderer (`mguhost`) has written its **second frame** (`frame_seq() >= 2`). A bar
parked at 95% therefore only says "the HMI has not drawn yet"; it does not say where the boot is.

What the reporters measured (`IDEMU-HB` lines from the guest console): the HMI (`Hmi8`) is alive, 57 threads, `VmRSS` flat at ~604 MB for an hour, `qemu-system-aarch64.exe` at 3-5% CPU.
That is a guest that is **idle and waiting**, not one that is computing slowly (a TCG guest that is still booting keeps a few cores busy). On macOS the same HMI draws about
15 s after start and its RSS goes past 700 MB, so the Windows runs stop before the first frame. The logs shared in the issue were not enough to say what the HMI waits for.

## What changed in the code (diagnostics only; no behaviour change)

* While booting, every 30 s the host writes **`<environment>/logs/boot-diag.txt`**: platform, acceleration (`tcg`/`whpx`/`hvf`), elapsed time, the renderer frame counter, whether QEMU
  and the renderer are alive, free commit memory (Windows), the `IDEMU_*` variables, the guest milestones (coding applied, HMI started, HMI exits, last `IDEMU-HB`) and the last lines of
  `console.log`, `renderer.log` and `qemu.log`. It is also written on any boot error and when the deadline expires.
* Every 30 s the IDEmu console prints where the boot really is when it changes ("guest system still starting", "HMI started, waiting for the first frame", "HMI started but not drawing,
  memory flat at N kB for 120 s", "the HMI died N times"); once the bar reaches 95% its text says "looks stuck: see logs/boot-diag.txt". The same hint is printed when the deadline
  expires, and the timeout error names `logs/boot-diag.txt`.
* In the guest (`tools/mgu/guest_boot.sh`, picked up on the next start, no image rebuild): when `Hmi8` is alive but its `VmRSS` has not changed for 2 minutes the console gets an
  `IDEMU-STALL` block: the tail of `/tmp/hmi.log`, the tail of the `mediaapp`, `NavController`, `persod`, `devicemanager` and `pim` logs, where each `Hmi8` thread sleeps (`wchan`), load and free memory.
  It repeats every 5 minutes.
* `GET /api/logs?name=diag` returns `boot-diag.txt`.

## What to send when it stalls

1. `logs/boot-diag.txt`, `logs/console.log` (the `IDEMU-STALL` block is in it), `logs/renderer.log`, `logs/qemu.log` from the environment folder.
2. Start with `IDEMU_MGU_DLT=1` and, in a debug start (`tools/mgu/run.py --debug`), the HMI log goes to the console as well.
3. Say which acceleration the diag file reports (`acceleração:`). On an x86 PC it is `tcg`; `whpx` only exists on Windows on ARM.

## Related

`docs/IDRIVE8-MEDIAONOFF.md` (branch `investigate/idrive8-mediaonoff`) documents a different, already understood stall: the media stack waits for `mediaonoff`. That one does not stop the HMI
from drawing on macOS (the Media menu just has no USB source), so it is **not** a proven cause of the Windows 95%; it is the best lead to compare against once an `IDEMU-STALL`
dump is available (look for `mediaapp` lines in it).
