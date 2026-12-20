# iDrive 5: HMI restarts and input lag (before/after)

## Problem 1: `HmiMain3D` crash-loops right after it starts (root cause: shim texture upload over-read)
Symptom: on a cold boot the HMI dies a few seconds after it starts (`IDEMU_HMI_EXIT 139`, sometimes 138), `boot.sh` restarts it 3 s later, and it stays up only after 5 to 13 tries
(or never, in a long loop). It happens with no input at all.

What the crash is (console, via the new `IDEMU_HMI_LOG` lines): `SIGSEGV code=1 fltno=5 ip=<ldqnx.so.2>@memcpy+0x1c4 ref=0x0b28e000..0x0b2a0000`, i.e. a `memcpy` that reads or
writes past the end of a mapping (the fault address is always page aligned and moves a few pages between runs). In every crashing run the last thing the HMI logs is the first
texture/shader work (`PROG ...`, `screen_create_event`, `genericMain entered`), right when the first frame is rendered.

Cause: `pixbpp()` in `src/shim/gles.c` counted `GL_RED` and `GL_RG` uploads as 4 bytes per pixel (and half-float as 4 bytes per component), so `glTexSubImage2D`/`glTexImage2D`
copied up to 4x the size of the guest's source buffer. Whether that over-read faults depends on what is mapped after the buffer, which depends on heap layout and thread timing, so it
looked like a load-sensitive startup race. The "file preparation was NOT complete" asserts I first blamed are in the log of the runs that survive as well (about 270 vs about 280 in the
crashing ones), so they are unrelated. Raising the priority of the HMI's `CPUprepare`/`IOprepare` threads (`slay -P`) did not change the crash rate and was dropped.

Fix: `1355cda` (cherry-picked from `fix/shim-texture-bpp`, where the same bug was found from the speller crash) corrects `pixbpp()`/`tsize()`, and `idemu/shim/lib/*.so*` are rebuilt from the
tree with `src/shim/build.sh` (needs `libc.so.3` from the firmware; the output links against it, it does not embed it).
The host-side half-float enum mapping in `src/glhost/host.c` (`d0f1681` on that branch) was not needed for this and is not included.

Before/after at the same, quiet host (load average 2.4 to 3.5), cold boot of `f30-idrive-5`, `hmi_restarts` from `GET /api/run/status`:
| shim libs | HMI exits before it stayed up | `running` after |
|---|---|---|
| committed (before) | 3 | 109 s |
| rebuilt from the same source, no bpp fix | 9+ and still looping at 2 minutes | not reached |
| rebuilt with the bpp fix | 0 | 27 s (39 s when `shim.img` had to be rebuilt) |

Soak with the fix (20 min, `input/rotor`, `input/tilt` and `input/click` at random 0.3 to 2 s gaps, 912 inputs): 0 inputs without a new frame, 0 errors, `hmi_restarts` stayed 0, QEMU RSS flat
(5.5 GB to 5.1 GB), glhost RSS 120 to 172 MB. Host load average 1.8 to 25 during the run (other sessions started emulators midway); latency per input: rotor median 53 / p90 84 ms,
tilt 51 / 79 ms, touch 62 / 94 ms, with rare spikes of 0.5 to 1.1 s under the load peak.

Residual (not fixed): sending `SIGKILL` to a healthy HMI (`slay -s KILL HmiMain3D`) makes the next instance fault once more, at a different `memcpy` call (`memcpy+0xec`, `ref=0x0b21e000`, same address
both times); the instance after that stays up. So a restart after an unclean exit still costs one extra crash, and a cold boot has not shown it. The caller is not known (no core file, no debugger
on the host); the next step is a second look at the other shim copy sites in `src/shim/gles.c` (client vertex arrays, `glReadPixels`) and at what the killed instance leaves behind.

The first cold boot of the day with the committed libs was clean, so the crash is probabilistic, not constant. A `slay -s KILL HmiMain3D` restart also came back clean with the fix.

## Problem 1b: the boot was called "ready" while the HMI was still crash-looping
`Runtime._boot_cold` counted the frames drawn by a dying HMI as "ready" and saved the fast-boot snapshot during the loop, so a fast boot could resume a broken state.
Fix (`idemu/runtime.py`): the console `IDEMU_HMI_EXIT` lines are counted (`hmi_restarts` in `GET /api/run/status`), every exit restarts the "ready" evaluation, and
a boot only becomes `running` (and snapshot-able) after `IDEMU_HMI_CALM` seconds (default 40) without an exit. This stays as a safety net for any other HMI crash.
`boot.sh` now also prints the first 30 lines of `/var/hmi.log` after a non-zero exit (`IDEMU_HMI_LOG ...` in `console.log`), which is how the fault above was read.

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
