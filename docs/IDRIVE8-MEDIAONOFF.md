# iDrive 8: investigation of the `mediaonoff` stall (USB media)

Status: **not fixed; documented dead end for now.** No emulation code was added, and `idemu/catalog.py` is unchanged. Verified in the
`idrive-8-g70` environment, booted with `IDEMU_MGU_USB=1 IDEMU_MGU_DLT=1` (DLT log in the guest at `/tmp/dlt.txt`).
Companion to `docs/PENDRIVE.md` (which describes the USB side that already works).

## What the HMI is waiting for

- `mediaapp` creates the `ExternalMassStorage_Front_A/B` (and other) sources in `DEVICE_MODE_DUMMY` and publishes a lifecycle (`MediaOperatingState`)
  service per component. They stay dummy until `mediaonoff` drives them.
- `mediaonoff` is not started by `tools/mgu/guest_boot.sh` at all. Started by hand (see below) it registers fine on vsomeip and stops at
  `COnOffSystemState`, which logs two unfulfilled system conditions and then goes quiet (event driven; waiting 100 s changes nothing):
  1. "HDD partitions are not ready" (conditions `HDD_PA`/`HDD_SMA`)
  2. "Some lifecycle clients are not connected" (its lifecycle clients are proxies to the per-component stubs of `mediaapp`/`mediaengine`/...)
  The "Initializing lifecycle clients" step is never reached, so more is gated than just those two lines.
- Other things it needs and does not get: the systemd D-Bus API (`org.freedesktop.systemd1.Manager`: `Subscribe`, `StartUnit`, signal
  `JobRemoved`; the log shows "QDBusInterface object could not be created" and "No such signal ...JobRemoved"), and the CommonAPI services
  Keystore, GrimDaemon and IOSecureKvs (reader/writer) (all `not_available`). The NSM consumer proxy does come up against the real
  NodeStateManager but logs "Not ready for NSM" first.

## What was verified to work

- `mediaengine` runs and stays alive in the guest when started with its **static** config (`-c <mediaengine config>`; the variant-select
  form fails with "no variant match" because the guest has no variant rule for this ECU/HWVAR). It loads its ALSA instance names and its
  per-component stubs. Output goes to DLT only (no sound path was tried).
- `mediaindexer` also stays alive with its static config.
- So the media processes themselves are not the wall; the gate is the on/off orchestrator.

## Reproduce

Guest helper used (not in the repo): run the daemon with the same environment as `daemon()` in `guest_boot.sh`
(`VSOMEIP_APPLICATION_NAME`, `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/dbus/session`, `LD_LIBRARY_PATH` with `wicome`, `cinemo`, `lib`,
`COMMONAPI_CONFIG`, `COMMONAPI_DBUS_CONFIG`), then `grep ' MONO ' /tmp/dlt.txt`. Note the ssh bridge is the serial console: a command that runs longer than 30 s times out,
and multi-line input is echoed back; background the daemon and read the log in a second call. Busybox has no `base64`, and `head -N` is not accepted (use `head -n N`).

## What would be needed (next steps, in order of uncertainty)

1. A fake `org.freedesktop.systemd1` on the guest system bus (the system bus, which `idemuusb.c` already uses as a template for a fake D-Bus service): answer
   `Introspect` with the real `JobRemoved(uoss)` signature, `Subscribe`, and `StartUnit` (treat already running units as done and spawn the
   others with the `daemon()` environment).
2. Find out how the two system conditions get satisfied: where the "HDD partitions" state comes from (it is not a CommonAPI proxy in the
   binary's library list, so probably the `Partitions` and `RequiredDirectories` sections of the static config plus the directory checks, or an NSM
   event) and why the lifecycle client setup never starts. This needs the state machine disassembled; it is the real unknown.
3. Fakes (or a patched config, e.g. `EnableNodeStateManager`, the decryption/KeyStorage section) for Keystore, Grim and IOSecureKvs.
4. Then the Mac-side file transfer already planned in `docs/PENDRIVE.md`.

Nothing here has been shown on screen: the Media menu still has no USB source.

## Second round of experiments (still no fix)

- `partman` (`/usr/bin/partman`, the PartitionManager CommonAPI service) starts and registers in the guest. With it, `mediaengine` and
  `mediaindexer` all running, `mediaonoff` still logs the same two unfulfilled conditions. `mediaonoff` has no proxy for partman in its
  registered-proxy list, so the "HDD partitions" condition does not come from it.
- `EnableNodeStateManager=false` in a patched copy of the static config (passed with `-c`): the NSM state changes (5 -> 1) but the conditions stay.
- Enabling the commented-out `hddMgrMock` service thread in a patched config: `mediaonoff` exits right after reading the config
  (the mock component is not compiled into this build).
- The lifecycle components it must connect to (`MediaEngine1..9`, `MediaManager`, the `ExternalMassStorage_*` and other sources) are the
  `MediaOperatingState` stubs published by `mediaapp`/`mediaengine`/`mediaindexer`; the "initialize lifecycle clients" step is never reached
  because the state machine does not leave the condition check.
- Conclusion: config edits and the already-available daemons are not enough. The way forward is disassembling `COnOffSystemState`
  (who sets `HDD_PA` and `CSNIP`) or a runtime patch/preload on that logic; plus the systemd/Keystore/Grim/IOSecureKvs stand-ins.

## Relation to issue #30 (iDrive 8 stuck at 95 %)

Unrelated. In the default boot (`IDEMU_MGU_USB` unset) `mediaonoff` is never started, and `mediaapp` waiting for it does not block the HMI
(on macOS/HVF the environment reaches "running" in about 50 s with `mediaapp` in exactly this state). The 95 % mark is only the cap of the
boot progress bar while `idemu/mgu.py` waits for the second frame from the renderer, so #30 means the HMI never drew a second frame
(on Windows the HMI memory stays flat after `IDEMU-HMI-START`); look at the renderer log and the Windows (WHPX/shared-memory) path instead.
