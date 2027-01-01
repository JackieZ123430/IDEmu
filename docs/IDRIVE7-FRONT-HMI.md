# iDrive 7: the front (center-screen) HMI, coding and "Coding not valid"

Issue #31: a front `HmiMain3D` 030.016.002 asked for coding group `0x3000`, printed "Coding not valid", and drew a black screen; in a plain systemd test `codingshm.service` never started because `dev-keystore.device` timed out.

## Why that happens outside IDEmu

* `0x3000` is the first of the 16 coding areas (`HMI_SPEECH`; areas `0x3000..0x3010`). The HMI does not read the car's coding directly: `libcoding.so` reads the shared-memory block
  `/dev/shm/rawcodingdata` (4144 bytes) that `CodingShmApp` creates. Byte `0x28` is its state: bit 3 = block present, bit 0 = real data from `+0x2c`. With only the "default" bits
  (`0x0a`) or no block, the HMI reports the coding as not valid. (Details: `docs/OUTRAS_GERACOES.md`, "iDrive 7: editor de codificação".)
* In the car, `CodingShmApp` fills that block from the keystore-protected coding data, hence the systemd dependency on `dev-keystore.device`. A host that is not the car has no keystore
  device, so `codingshm.service` times out and the block stays empty. That is expected, not a bug in the HMI.

## What IDEmu does instead

IDEmu does not use systemd or the keystore. `tools/mgu/idemu-init.sh` starts `CodingShmApp` directly (it only needs to create the empty block), waits for `/dev/shm/rawcodingdata`,
and **before the HMI starts** writes the coding bytes (factory values + the user's changes from the coding editor, `idemu/coding7.py`) at offset `0x2c` and sets the state byte to `0x09`.
That is what makes the HMI see valid coding. The profile that this is built and verified for:

* role `hu` (center screen, 1920x720; `HmiMain3D` started without `-r=`) or `rse` (rear screen);
* HMI/application packages `swfl_0000566c ... 0000567a` and data packages at version **`030_016_002`** (`idemu/mgu7.py`: `APP_IDS`, `DATA_IDS`, `APP_VER`) and the RSU kernel `00005684` at `036_010_004`;
* the guest-side binary patches in `tools/mgu/patch_rse.py` are offsets for that exact `HmiMain3D`, and `gen_coding7.py` refuses a different structure.

Create it in the app with **New environment -> iDrive 7**, pointing at a PSdZData that has those SWFL packages.

An open contribution, [PR #29](https://github.com/herrbimmer/IDEmu/pull/29) (not merged), lets a new center-screen environment start from a `rawcodingdata` capture of a head unit running the same HMI version,
instead of the generic touch-enabled profile. It is the closest thing to using your car's own coding.

## About SWFK `00005CCA`

IDEmu builds from the SWFL packages listed above; it does not use a SWFK `00005CCA`. If your `HmiMain3D` 030.016.002 came from that package, its binary may differ from the SWFL one the patches
were written for (compare the SHA-256 of `usr/bin/HmiMain3D` with the one in `mgu7/root`). Whether the **Installed Apps** screen has been reached has **not been verified**: the documented
screens are the home menu, the car pages and the media/radio tiles (`docs/OUTRAS_GERACOES.md`); several services behind other apps are not faked yet (`FAKE_SERVICES`).

## If you test without IDEmu

Write a valid block yourself: create `/dev/shm/rawcodingdata` (4144 bytes), put the area bytes at `+0x2c` (offsets/layout in `mgu7/coding7.json` after a build) and set byte `0x28` to `0x09`
before starting the HMI; skip `codingshm.service`. That is the same procedure the init script follows.
