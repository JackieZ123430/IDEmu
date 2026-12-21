# Plan: iDrive 5/6 controller touchpad (issue #11) and CarPlay (issues #9 / PR #8)

Neither is implemented in this branch: both need the iDrive 5/6 VM with the real HMI to verify, and PR #8's code does not apply to current `main`.

## PR #8 (CarPlay) assessment

* 43 files, +2093/-63; it was written against `main` before 20 later commits. A trial merge (not committed) conflicts in 8 files: `idemu/builder.py`, `idemu/ifs.py`, `idemu/server.py`,
  `idemu/web/i18n.js`, `idemu/web/index.html`, `idemu/web/run.js` (2), `src/glhost/map.c`, `src/shim/hook.c` (**11 hunks**).
* The hook.c hunks are the risky part: the PR changes how hook addresses are found (`idemu/hmiscan.py` + `idemu/data/hmi_hooks.json`, 936 lines, a pattern table per HMI build) at the same time as main changed the shim for other work.
  A textual resolve would compile but cannot be checked without booting the HMI with the shim.
* The PR also commits prebuilt shim binaries (`idemu/shim/lib/*.so`); rebuild them from source after resolving instead of carrying them in the merge.

Suggested order (each step separately testable):
1. Rebase onto `main` with the author, taking `main`'s side in `hook.c` first, then re-adding only the CarPlay hooks (`CPEnabled` after `CHMISWTService` init) through the address-finder.
2. Land the pure-Python parts first (`carplay.py`, `hmiscan.py`, the three tests) behind a feature flag; they run without a VM (`tests/test_carplay_*`, `tests/test_hmi_hooks.py`).
3. Then the MOST fake-iPhone messages and the video placeholder; verify on a fresh iDrive 6 environment as the PR describes.
Out of scope as the issue says: a real iPhone (MFi chip).

## Controller touchpad (issue #11)

What exists: `touch_send` in `src/shim/hook.c` already builds a `CTouchData` and hands it to `CTouchDataClient::forwardTouchData` for the screen (command `40 state x|y<<16 time`, `docs/TOQUE.md`).
The coding already sets `ZBE_TOUCH` and `ZBE_TOUCH_SPELLER` (`idemu/codegen.py`), and the virtual V850 already registers FBlock `0xE5` instance 1.

What is missing, in order:
1. **One finger on the touchpad.** In `touch_send` the origin is fixed at 1 in two places: the last constructor argument, and the key that `touch_enable` switches on in the service's origin map. The touchpad is origin 3
   (from the issue), so both become a parameter. The coordinate range the HMI expects from the touchpad is unknown and must be read from the HMI or measured.
2. **Two fingers.** The finger vector takes 10-byte entries, so a second entry with its own id is enough on the shim side; the command format needs a second pair of coordinates.
3. **API and UI.** `POST /api/input/touchpad` (`finger`, `x`, `y`, `down`) and a touchpad card in the controller section, shown only when the coding has `ZBE_TOUCH`.
4. **Handwriting.** `MostBridge.on_most` (`idemu/most.py`) answers Notification and, for the map, Get; a Get of the FktIDs (`0x000`) on `E5.1` is only logged, so the HMI never subscribes to
   `CccsCharacterRecognition2` (`0xC45`). It needs the FktIDs reply, whose list encoding must be checked against the HMI's decoder, and the payload layout of `0xC45`, which is not documented here. Recognition on the host is optional.

Every step changes what the HMI receives, so each needs a boot of an iDrive 6 environment to verify; steps 1 and 2 also need the shim rebuilt.
