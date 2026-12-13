# MGU21 (G20 LCI, iDrive 8.0) and Hmi8 input: guidance

Reply to issue #19. MGU21 is **not supported** and has not been investigated in this repository. IDEmu's iDrive 8 target is the **MGU22** (G70BEV, SA8155, aarch64 Linux 5.15, `Hmi8`, RAMSES);
the work in the issue (x86-64 Linux 4.14 MGU21, partially rendering) is a separate port. What can be said from what this repo learned about MGU22/Hmi8:

1. **Architecture.** MGU21 is x86-64, so the closest model is the one iDrive 7 uses (`idemu/mgu7.py`: QEMU x86-64, PCI shared-memory GL ring, `idemu-wl`), not the aarch64 route of `idemu/mgu.py`.
   Keep the MGU21 environment separate (as you did); it needs its own builder and runtime class.
2. **Input path in Hmi8 (MGU22).** Touch is a real `uinput` touchscreen named `cid-touchscreen` (`src/mgu22/idemuinput.c`); the HMI picks it up through `HMI_TOUCH_INPUT_DEVICE` (see `tools/mgu/guest_boot.sh`),
   i.e. **not** through `wl_pointer`. Delivering `wl_pointer` events to the client is therefore expected to change nothing. Controller buttons and the rotor are **not** keyboard events there:
   `libidemuhmi.so` (`src/mgu22/hmihook.c`) calls `CHmiCCSDevice` on the HMI's main thread, from `CHmiGraphicsMainloop::onFrameTimer`. The mapping of buttons is whatever that class
   exposes in your MGU21 `Hmi8`; locate the same symbols (the binary exports ~211k functions in `dynsym`) before assuming iDrive 7's key table (`KEYS` in `mgu7.py`, valid for `HmiMain3D` 030.016.002 only).
3. **`systemCompositorSetRectangle: system compositor is not available`.** On MGU22 the Wayland side is replaced by `idemuwl.c`, which implements only `wl_compositor`, `ivi_application`, `ivi_controller` and
   `wl_output`; the HMI renders through RAMSES onto that. The RAMSES message means the `ivi-controller`/system-compositor service the HMI expects is absent; I have not looked at
   that message on MGU22, so treat it as a lead, not as a proven cause of "no input".
4. **Coding.** MGU22 coding comes from `MGU22_Coding.txt` + `cafd_mgu_02_a.bin` through a replacement `libcod.so.0` and `coding.tab` (`src/mgu22/libcod.c`, `tools/mgu/gencoding.py`, `gen_coding8.py`;
   `idemu/coding8.py`). The equivalent for MGU21 means finding the library the HMI uses to read coding (CAFD `00003E52` is the data), writing a stub with the same exports, and generating the table from that CAFD.
5. **Debugging tip that paid off here:** start the HMI with `-Ld -Ldl=info -Lo console` (`idemu.debug`) and read what it logs when a touch arrives; compare with `idemu/web` touch paths in `docs/TOQUE.md`.

A contribution that adds an MGU21 generation would be welcome as a PR once it runs end to end for you; keep firmware-derived files out of the repository.
