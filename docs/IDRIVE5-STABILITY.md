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

Second over-read (the residual after `SIGKILL`): GL does not pad the last row of an upload or readback, but `glTexSubImage2D`, `glTexImage2D` and `glReadPixels` copied `row*h` bytes with
`row` rounded up to the unpack/pack alignment, i.e. up to 7 bytes past the end of the guest buffer (and `glReadPixels` wrote that much past the guest's buffer). They now copy
`row*(h-1)+w*bpp` and zero the padding in the packet. Before this change a `slay -s KILL HmiMain3D` was followed by a second fault at `memcpy+0xec`, `ref=0x0b21e000` (2 of 3 kills);
after it, 3 kills gave 3 exits (all 137, mine) and no fault, and a 150 s input run (116 inputs) had no misses (host load ~3).

Audited and left alone: `glBufferSubData`/`glBufferData` (size-checked), client vertex arrays (`send_client_attribs` copies `(first+count-1)*stride+elem`, which the GL contract guarantees),
uniforms, shader source. The `glDrawElements` index fallback listed here before is fixed, see below.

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

## Power-on crash, glhost memory, index fallback, input delivery (2026-12-21)

**Power-on crash on a loaded host.** `auto_power_on()` called the HMI's `power_set` a fixed 200 ticks after the home screen registered. `power_set` reads the home pointer from `main unit + MAIN_HOME_OFFSET`;
on a slow boot the HMI has not stored it yet (0 or garbage), so every instance died at `ip=002f6100` (SIGBUS/SIGSEGV) right after the `auto power on` log line. `power_ready()` in `src/shim/hook.c`
now waits until that pointer is the home object (after 60 s it goes ahead as before). Forcing the race with 1 tick instead of 200: without the wait 4 crashes in 75 s, with it 0 and the menu comes up.
The wait only applies when `power_set`'s own code loads
the pointer from that offset, so a profile with another layout keeps the old behaviour. Booted on iDrive 5 only; iDrive 6 and the 18-03 profile were not.

**glhost memory.** Two separate things:
- Leak, fixed: the shim's GL ids restart at 1 with each HmiMain3D, and glhost overwrote the id map without deleting the old objects, so every HMI restart leaked its textures, buffers and programs. An old object is now freed when its id comes back, so the total is bounded by the peak rather than cleared at each restart.
  Footprint over two restarts: 65 -> 73 -> 94 MB before, 116 -> 109 -> 119 MB after, with the number of live objects unchanged.
- During use the footprint follows the menus the HMI has loaded; no glhost leak was seen, and live textures levelled off in the last 3 of 12 minutes. 12 minutes of input: 50 -> 77 -> 136 -> 137 live textures, 72 -> 68 -> 113 -> 117 MB (439 inputs; the 12 without a new frame were all in the first 3 minutes, sent while the HMI was still booting at load 99; slowest responses 2 to 4.5 s, under load). A `glshot.req` now also logs the live object counts.

**`glDrawElements` with client vertex arrays.** The shim tracked at most 512 index buffers; for any other it assumed a maximum index of 65535 and copied 64K vertices from the client pointer. There is no limit
now, and if the indices are still unknown or out of range the draw is skipped and logged (first 8). That log line never appeared in these runs. Deleting a bound buffer now also unbinds it in the shim, as GL does.

**Input delivery.** glhost reads its input socket when the guest asks (before: only every 8 ms), the guest asks every 4 ms (before: 15), and `run/frame` naps at most 2 ms (before: 12) for 0.6 s after an input.
Time from the server sending a touch to the guest receiving it, relative to the fastest sample, 121 touches per run:

| run | before, median / p90 | after, median / p90 |
|---|---|---|
| 1 | 11.7 / 18.7 ms | 3.5 / 10.1 ms |
| 2 | 10.1 / 17.2 ms | 3.5 / 5.8 ms |

The table covers the glhost and guest changes only; the `run/frame` nap was not measured on its own. The rest of a touch (30 to 130 ms) is the HMI's own work between the event and its first draw call. End-to-end times could not be compared fairly: the host load average was 10 to 120 from other work and the
same build gave rotor medians from 26 to 424 ms.

**After merging:** `bin/glhost` is not in git. Rebuild it with `bash src/glhost/build.sh` (with no emulator running from that `bin/`), or the leak fix and the read-on-request input do nothing.
That build was broken before this change (`TEXT` undefined in `gen_host.inc`).
