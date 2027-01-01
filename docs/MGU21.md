# MGU21 (G20 LCI, iDrive 8.0) and Hmi8 input: guidance

Reply to issue #19. MGU21 is **not supported** and has not been investigated in this repository. IDEmu's iDrive 8 target is the **MGU22** (G70BEV, SA8155, aarch64 Linux 5.15, `Hmi8`, RAMSES);
the work in the issue (x86-64 Linux 4.14 MGU21, partially rendering) is a separate port. What can be said from what this repo learned about MGU22/Hmi8:

1. **Architecture.** MGU21 is x86-64, so the closest model is the one iDrive 7 uses (`idemu/mgu7.py`: QEMU x86-64, PCI shared-memory GL ring, `idemu-wl`), not the aarch64 route of `idemu/mgu.py`.
   Keep the MGU21 environment separate (as you did); it needs its own builder and runtime class.
2. **Input path in Hmi8 (measured on MGU22).** Neither path uses Wayland input:
   * **Touch** is a real multitouch `uinput` device named `cid-touchscreen` (`src/mgu22/idemuinput.c`), passed to the HMI in `HMI_TOUCH_INPUT_DEVICE`. `wl_pointer` events reaching the client do nothing there.
   * **The controller** is not a keyboard. `src/mgu22/hmihook.c` (preloaded) calls the HMI's own `CHmiCCSDevice` from its main thread, inside `CHmiGraphicsMainloop::onFrameTimer`:
     `dispatchKeyEvent(code, pressed, ...)` for the buttons and `processRotaryAction(position, sequence, ...)` for the knob. The position is a 16-bit **absolute** value; the first one only sets the reference.
     Button codes, the same as in the web UI: 1 MENU, 2 BACK, 3 OPTION, 4 MEDIA, 5 MAP, 6 COM, 7 NAV, 8 push, 9 up, 10 down, 11 left, 12 right.
   * **The HMI drops input while it thinks the display is not in use.** This is a likely reason for "events arrive, nothing happens". The hook therefore makes `CHmiCCSDevice::isHMIInUse()` return 1 and sets
     the byte at `+0x1a` of `CHmiDisplayAndEarlyVideoInputHandler` before `onTouchEvent` and `onCCSKeyEvent`. Check these two first on MGU21; that offset is from the MGU22 binary and may differ.
   The iDrive 7 key table (`KEYS` in `idemu/mgu7.py`) is for `HmiMain3D`, not `Hmi8`. Look the symbols up in your binary: MGU22's `Hmi8` exports them in `dynsym`, with the mangled names listed in `hmihook.c`,
   whose trampolines are ARM64 and need an x86-64 version.
3. **`systemCompositorSetRectangle: system compositor is not available`.** On MGU22 the Wayland side is replaced by `idemuwl.c`, which implements only `wl_compositor`, `ivi_application`, `ivi_controller` and
   `wl_output`; the HMI renders through RAMSES onto that. The RAMSES message means the `ivi-controller`/system-compositor service the HMI expects is absent; I have not looked at
   that message on MGU22, so treat it as a lead, not as a proven cause of "no input".
4. **Coding.** MGU22 coding comes from `MGU22_Coding.txt` + `cafd_mgu_02_a.bin` through a replacement `libcod.so.0` and `coding.tab` (`src/mgu22/libcod.c`, `tools/mgu/gencoding.py`, `gen_coding8.py`;
   `idemu/coding8.py`). The equivalent for MGU21 means finding the library the HMI uses to read coding (CAFD `00003E52` is the data), writing a stub with the same exports, and generating the table from that CAFD.
5. **Debugging tip that paid off here:** start the HMI with `-Ld -Ldl=info -Lo console` (`idemu.debug`) and read what it logs when a touch arrives; compare with `idemu/web` touch paths in `docs/TOQUE.md`.

A contribution that adds an MGU21 generation would be welcome as a PR once it runs end to end for you; keep firmware-derived files out of the repository.
