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

What exists: synthetic `CTouchData` delivery to `CTouchDataClient` from the shim for the screen touch (`docs/TOQUE.md`, `src/shim/hook.c`); the coding already has `ZBE_TOUCH`, `ZBE_TOUCH_SPELLER` (`idemu/codegen.py`).
What is missing, in order:
1. Touchpad events: a second entry in the shim that feeds `CTouchPadService` with `CTouchData` origin 3, with two finger slots (hook point and struct layout need to be found in the HMI, e.g. with `tools/dev/armrefs.py`).
2. API + UI: `POST /api/input/touchpad` (`finger`, `x`, `y`, `down`) and a touchpad card in the controller section, shown only if the environment coding has `ZBE_TOUCH`.
3. Handwriting: answer the FktIDs Get of `CccsCharacterRecognition2` (FBlock `0xE5`, instance 1; ID `0xC45` for candidates) in `idemu/most.py`, so the HMI subscribes; then send candidate lists from a recognizer.
   The host recognizer should be optional (macOS Vision / Windows ink / none) with a clean "no recognizer" state, as the issue asks.
Step 3's MOST part is testable on the existing MOST bridge (`POST /api/most/send` already injects messages) and is the safest first piece.
