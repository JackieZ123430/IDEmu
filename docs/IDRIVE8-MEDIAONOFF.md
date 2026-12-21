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

## Third round: runtime patching of `mediaonoff` (partial, not a fix)

An `LD_PRELOAD` constructor (same idea as `src/mgu22/hmihook.c`) can patch the stripped `mediaonoff` after it is mapped: it finds the load base from `AT_PHDR`, and
restricts itself to the executable via `AT_EXECFN`. The mechanism works. The patch set itself is **not committed**: it is a handful of instruction words at offsets of
a specific firmware build, i.e. firmware-derived data. What was learned, in words:

* The system state is a 5-bit mask kept by `COnOffSystemState`; `enableSystemCondition` is called from the event handlers of each subsystem (lifecycle-client map
  check, HDD/partition-manager client, NSM state change, ...), and the engine only leaves "waiting" when the mask is `0x1f`.
  The two missing bits ("HDD partitions are not ready", "Some lifecycle clients are not connected") are set **from event handlers**, not from a polled predicate.
  Forcing the two predicates (`isHddOk`, the lifecycle-map check) to "true" changed nothing: the handlers that call `enableSystemCondition` for those bits never run,
  because the events that trigger them (HDD client connected, every lifecycle client connected) never arrive.
* With `NodeStateManagerFRONT` and `partman` running, NSM goes `available` and the NSM bit is set; the other two stay unset.
* Forcing the three "mask == 0x1f" comparisons to always succeed plus "all external dependencies fulfilled" makes the engine log
  `Initiating system state change: FULLY_OPERABLE`, but then it spins (about 800 iterations/s): `enableComponentWithExternalDependency` reports
  `Unexpected instance` for the three instances that have external dependencies (they are coding-gated: `spotify_provisioning`, `sdars_coding`), and the
  lifecycle clients are still never created or initialised. The process then exits on its own. So bypassing the gate is too blunt: the engine needs the
  lifecycle clients to actually exist.
* Not viable: enabling the `hddMgrMock` service thread from the config (not compiled in; the process exits silently), `EnableNodeStateManager=false` (no change).

### Where this stands / next step

Open: what makes the engine *create* its lifecycle clients (the "Creating lifecycle clients" / "Initializing lifecycle clients" paths are reached from the start-up
state machine after the gate). Two options: (a) hook the three event handlers to call `enableSystemCondition` for the two missing bits at the right moment
(needs a trampoline on that function, so that the engine's own object is the `this`); (b) provide the real peers: `ExternalMassStorage` / `MediaEngine*` /
`MediaManager` lifecycle stubs (published by `mediaapp`/`mediaengine`/`mediaindexer`) so that the engine's own client map fills up. (b) is cleaner but needs the
systemd D-Bus fake (`Subscribe`/`StartUnit`/`JobRemoved`, `QDBusInterface could not be created` in the log is exactly that), and Keystore / Grim / IOSecureKvs.
Not proven infeasible; just not finished.

## Issue #30 on Windows: reading the code (no Windows machine here)

Nothing found proves the cause; this is a ranked list of what the code allows. The HMI never draws a second frame, so `_boot_thread` stays at its 95 % cap.

1. **TCG pace, not a hang.** On x86 Windows the guest is TCG (`accel_args` picks WHPX only on an ARM64 host). Hmi8 on TCG is tens of times slower than HVF;
   the VmRSS being flat at about 600 MB for an hour is not consistent with "just slow", but the boot deadline in `idemu/mgu.py` is scaled only for the progress
   bar (`slow = accel == 'tcg'`). If the reporter's log shows the HMI blocked (all threads sleeping), this is not it.
2. **Channel discovery by `QueryWorkingSetEx` (`src/mgu22/mguhost.c`, `scan()`).** `mguhost` only inspects guest pages whose *Valid* bit is set in the QEMU
   process working set. A guest channel header is written once; Windows may trim that page from the QEMU working set before the next 250 ms scan (memory
   pressure on a 16 GB host with a 12 GB guest is likely), or the page is simply never mapped into the QEMU process page tables on that path. The channel is then never
   seen, the HMI's EGL commands are never executed, and no frame is produced. This would look exactly like "HMI started, never draws": the guest-side log would
   show `IDEMU-HMI-START` and `mguhost` would never print `canal novo`. `MGUHOST_FULLSCAN` exists as the escape hatch but is enabled **only for WHPX**;
   it should be enabled for TCG too, or on a `scan()` that finds no channel after N seconds. (Cheap change, but unverified without a Windows run: not made here.)
3. `win_scan_mode()` returns 0 (and `scan()` does nothing) for as long as the `<name>_info` section from `hostmem-winshm.c` is missing, with no log line at all.
   A one-time "still waiting for _info" warning would make 2 and 3 distinguishable in the reporter's `renderer.log`.
4. ANGLE/D3D11 context creation or ES 3.x feature gaps on the reporter's GPU would print an `ANGLE:`/`eglInitialize` error in `renderer.log` and `mguhost` would exit.

What to ask the reporter for: `renderer.log` (look for `canal novo`, `QEMU pid`, `varredura completa`, `QueryWorkingSetEx falhou`) and the guest console log.
`mediaonoff` is unrelated: it is not started at boot at all.

## Fourth round: resolution (backend fixed, no patching)

The earlier rounds tried to patch `mediaonoff`. That was the wrong route. The two
unmet conditions were real dependencies on other firmware daemons, and starting
those daemons clears both of them with the unmodified binaries.

**"HDD partitions not ready".** The check ends in the encoded-data manager, which
reports ready only when four CommonAPI services are available: the secure KVS
writer, the secure KVS reader, Keystore and Grim. The firmware daemons
`keystored`, `skvsd` and `grim-daemon` provide them. `grim-daemon` exits unless
the directory `/run/qseecomd` exists, so the boot script creates it.

**"Lifecycle clients not connected".** 36 `MediaOperatingState` instances must
connect. `mediaengine`, `mediaindexer` and `hdcpmanager` (the last instance,
needs `-c /etc/mediaconfig/hdcpmanager_config_hu.xml -i HDCP`) provide them, next
to `mediaapp` which already ran. `NodeStateManagerFRONT` supplies the NSM bit
and must be up before `mediaonoff`.

**systemd.** `mediaonoff` talks to `org.freedesktop.systemd1` on the system bus.
`src/mgu22/idemusysd.c` is a small fake written from the public D-Bus API: it
answers Introspect, Subscribe, Start/Stop/Restart and emits `JobRemoved`.

**Measured (clean boot of `idrive-8-g70` with `IDEMU_MGU_USB=1 IDEMU_MGU_DLT=1`).**
The state mask reaches the full value, all 36 clients connect (36 of 36), the
engine logs the change to FULLY_OPERABLE for every instance and sets the NSM
state with reason STARTUP. The process stays alive and does not spin. The fake
USB stick is announced and mounted by `idemuusb`, and the HMI's USB client
reacts to it.

**Not verified.** Nothing media-related shows on screen. After a touch wake-up
the HMI stays on its main-menu / "starting navigation system" screen, selecting
the music tab only highlights it, and the baseline boot without the media stack
shows the same navigation message. So `idemu/catalog.py` is unchanged. The
remaining question is what the HMI waits for beyond media (navigation), not the
USB stall. The black display seen after a few minutes is not an idle screen saver, see the next section.

Note for anyone running two environments: the guest console log is shared, so
an orphaned QEMU from an earlier run corrupts it and the ssh bridge then
reports "o guest não respondeu". Stop old runs first.

## Fifth round: why the screen goes black, and the navigation stack

**The node shuts itself down about three minutes after boot.** This is independent
of media and of navigation: a baseline boot without the media stack does the same.
The NodeStateManager reads a power state (PWF) that is normally supplied by the
V850 side (IOLifecycle, VehicleCondition, power control services). Nothing supplies
it, so it reads INVALID, enters SHUTDOWN_MODE at start, and when its startup timer
expires it moves the node to ShuttingDown. Applications get suspend, the HMI goes
black and touch no longer wakes it, and after about 35 failed "prepareShutdown"
retries (it needs the IOLifecycle and power-control proxies) the NSM exits with
PrepareShutdownTimeout. So every earlier "black screen" and the failure to see
media on screen were this, not a media problem. Whatever is checked on screen has
to be checked inside the first ~170 s, or the IOLifecycle/PWF services need an
emulation (a CommonAPI provider for the power-state side). That is the real next
blocker for anything that needs the HMI to stay up.

**Navigation.** `NavController` stays in a "waiting for proxies" state because the
navigation core services are absent. The core is a separate set of daemons that
start in this order: a service broker (it needs the directory
`/var/run/servicebroker/srv` to exist), a coding step, the positioning service, the
on/off service, then the GeniviAdapter (the CommonAPI face) and AdasMgu. Started
by hand in that order with the firmware's own binaries and configs, all of them
come up and stay alive, the GeniviAdapter registers its CommonAPI services and
`NavController` logs a proxy becoming available. I could not finish the check on
screen, because the node had already entered the shutdown above. Not added to the
boot script yet for that reason.

**Test result.** `test_servicebroker_commands` passes in isolation on the base
commit and on this branch (3 of 3 runs each). It timed out once in the full suite,
so it is load-sensitive, not caused by these changes.

## Sixth round: where the power state really comes from (IOC link)

The PWF/IOLifecycle values that keep the NodeStateManager from shutting the node
down are published over SOME/IP by `ioc-abstraction`. That daemon is only a
translator: it talks to `inc-srv` through a local unix socket
(`/var/run/inc-server/inc-server.socket`), and `inc-srv` talks to the IOC (the
vehicle-side microcontroller) over a serial port, `/dev/uart-ioc`. In the
emulator there is no IOC, so `ioc-abstraction` loops on "socket error" and nothing
publishes a power state.

What is established (probe: `src/mgu22/ioc_hdlc_probe.c`, run in the guest with
`inc-srv --serial=<pty slave>`):

* The serial link is HDLC-style framing: flag 0x7e, byte stuffing with 0x7d,
  address 1, a 16-bit FCS (the X.25 CRC, low byte first), modulo-8 sequence numbers.
* `inc-srv` opens the link with SABM. Answering UA brings the link up, and it then
  starts sending I-frames; the probe acknowledges them with RR.

What is missing is the layer above: the IOC side of the INC messages (version
and service handshake, then the lifecycle service reporting a valid power state,
the vehicle-condition and network-management services the NSM also waits for).
That is a protocol to be worked out from `inc-srv` and `libinc_client`, then
served by an emulated IOC attached to a second QEMU serial port, in the same way
the iDrive 6 V850 is. It is a separate piece of work and was not started beyond
the link layer. Until it exists the HMI cannot be kept alive past about three
minutes, so media and the navigation splash cannot be checked on screen with
the node staying up.

## Seventh round: an emulated IOC on a second serial port

Implemented in `idemu/ioc.py` (engine), `idemu/mgu.py` (second serial, thread),
`tools/mgu/virt_mgu22.dtb` (a second PL011 so the guest sees `/dev/ttyAMA1`) and
`tools/mgu/guest_boot.sh` (starts `inc-srv` and `ioc-abstraction` on that port).
It only runs when a local profile `mgu22/ioc.json` exists. The profile carries the
protocol constants (identifiers, the value to report); it is read from your own
firmware, lives in the ignored `mgu22/` folder and is never committed.
`tools/mgu/ioc_profile.example.json` shows the shape with placeholder zeros.

What was learned, in words:

* **Link.** Same HDLC framing as before, with one difference found on the wire:
  when `inc-srv` escapes a byte it flips bit 4, not bit 5 (the classic HDLC rule).
  With the classic rule any frame whose FCS happened to contain a flag byte was
  lost and the link ended in an endless retransmit loop.
* **Startup.** After UA, `inc-srv` sends one "start the handshake" message; the IOC
  answers with its own version and mode. `inc-srv` logs the IOC version, says it is
  compatible and starts serving its unix socket. A second message then reports
  the supervisory/watchdog state and expects a short acknowledgement.
* **Services.** Each `ioc-abstraction` service (lifecycle, network management,
  environment, watchdog, illumination...) opens a channel and then reads its
  attributes one by one with a three-byte message: channel, function id, attribute
  index. The reply is the same three bytes followed by the value, big-endian, whose
  size depends on the attribute (1, 4 or 8 bytes). Replying with eight value bytes
  satisfies every reader, because each one takes only what it needs.
* **Lifecycle.** The IOLifecycle service reads fourteen attributes. One is the
  power state (PWF), validated against a short list of legal values; one is the
  wake-up reason. After they are answered, `ioc-abstraction` registers IOLifecycle
  and the NSM logs "IOLifecycleProxy is AVAILABLE", reads the wake-up reason and
  receives the PWF (it prints the state name for the reported value). Services
  whose attributes are all answered with zero still register after five tries.

Result so far (verified from the DLT logs, not yet on screen):

* the link stays up indefinitely (no retransmits, thousands of frames);
* IOLifecycle, IONetwork, NetworkManagementService, DisplayControl, BacklightControl
  and the other IOC services are registered; the NSM sees IOLifecycle and
  NetworkManagementCanFull;
* **the NSM still enters SHUTDOWN_MODE at startup**, whatever IOLifecycle reports.
  Two experiments, both with the node running and the NSM restarted after
  IOLifecycle was already registered: reporting power state "WOHNEN" and then
  "FAHREN" (ignition on) changes the state name the NSM prints from its IOLifecycle
  callback, but the lifecycle state machine still logs its own PWF state as invalid,
  enters SHUTDOWN_MODE immediately, and a 3 s timer later reports a new PwfState of
  invalid. So the PWF that the state machine acts on does not come from IOLifecycle.
  Corrected in the eighth round: the source is the VehicleCondition service, which
  belongs to the `infrastructure` interface library (not `vehicle`, as this section
  first said).

So the emulated IOC is necessary (IOLifecycle, wake-up reason and the IOC services
come from it) and works at link and service level, but it does not by itself keep the
node alive; that took the VehicleCondition provider of the eighth round. Nothing was verified on screen, so `catalog.py` and the
navigation daemons in `guest_boot.sh` are unchanged.

Notes on the side effects: the guest device tree now always declares the second
PL011, and both the POSIX and Windows QEMU command lines pass the second `-serial`, so
the device exists on every host (only Homebrew QEMU 11 was tried; the Windows build
was not run). The IOC block in `guest_boot.sh` sits inside the USB branch only because
the NSM is started there; it also requires the `idemu.ioc` kernel argument, which
`mgu.py` adds only when a profile exists.

## Eighth round: VehicleCondition provider, the node stays on

The power state the NSM acts on is VehicleCondition, offered in the car by another
ECU over SOME/IP. `idemuveh` now offers it inside the guest. It is the table-driven
provider the iDrive 7 already uses (`src/mgu/fakesvc.c`) built with `-DVSOMEIP35`.
The local socket protocol of vsomeip 3.5 differs from the older one in the socket
directory, a version field in the command header, a host name sent when a connection
opens, and the event registration record.

The table is `mgu22/vehicle.tab`: local, ignored by git, same format as
`tools/mgu/gen_fakesvc.py` writes; `tools/mgu/vehicle.example.tab` shows the shape
with zeros. Bit fields are packed from the low bits up here. Without the table, or
without `IDEMU_MGU_USB=1`, nothing changes in the boot.

Measured on a clean boot (`IDEMU_MGU_USB=1`, IOC profile and vehicle table present):

* the NSM reads FAHREN, goes straight to FULL_ON and never enters SHUTDOWN_MODE;
  the HMI is still drawn and answers touch past the three-minute mark where it used
  to go black;
* `mediaonoff` reaches FULLY_OPERABLE with all of its 36 clients;
* **USB on screen:** the stick appears by its label in the Media source menu and its
  source page opens. `mediaindexer` indexes the files and `mediaapp` finds them.

Still missing:

* **Track list and playback.** The source page says "No entries". The HMI asks for the
  audio connection and logs that the source is not registered yet, so it waits: no
  audio manager service runs in the guest. Solved in the ninth round.
* **Navigation.** The screen still shows "Starting navigation system". With the
  navigation daemons started by hand, NavController waits for the secure feature
  activation (SFA) state. With the region coded and the firmware's own `sfs` running,
  the answer is that navigation is not enabled: there is no activation token. That is
  the manufacturer's licence check and it is deliberately not faked. No map
  database was found in the image either. The navigation daemons are therefore not in `guest_boot.sh`.
* **Coding of the daemons.** Only the HMI uses IDEmu's `libcod`; the other daemons get
  the firmware's, which has no data (NavController reads "no navigation"). Giving
  IDEmu's to all of them makes `mediaonoff` expect 38 clients, two of which never
  come, and the USB source disappears, so it was not kept.

Not tested: the Windows build, and running with the vehicle table but no IOC profile.

## Ninth round: audio manager, the USB stick lists and plays (without sound)

The image only has clients of the GENIVI AudioManager; no binary in it offers the
service. `idemuam` (`src/mgu22/idemuam.c`) now does, over the same local vsomeip 3.5
protocol. It sits between two sides:

* **the HMI** (CommandControl): reads the source and sink lists, asks for connections;
* **the audio domains** (RoutingControlObserver / RoutingControl): `mediaapp` registers
  its domain and reports availability; `idemuam` asks it to connect and start a source.

What had to be right for the list to appear:

* `mediaapp` never registers its sources. It expects the manager to know them, so they
  come from a local table, `mgu22/audio.tab`, that `tools/mgu/gen_audio.py` builds from
  the routing section of the user's own image. It is firmware-derived and stays out of git.
* The HMI asks for the USB source under a different number from the one `mediaapp`
  announces. `gen_audio.py --fonte ASKED=REAL` adds the alias; its help says which logs
  show the two numbers.
* Starting the source is not enough: the domain's own sink has to be switched on first,
  through a sound property. Without that the tracks are listed but the time stands still.

The guest has no sound card and no PulseAudio, and `mediaengine` cannot open a video
window there. When the table is present, `guest_boot.sh` points its audio and video
outputs at the null devices the engine already ships with (only in the guest's RAM).
Playback runs in real time with **no sound and no video**.

Seen on screen (`IDEMU_MGU_USB=1`, IOC profile, vehicle and audio tables): the track
list, the progress bar moving in real time, the next track starting by itself, the home
screen card, and "No media connection" after the stick is removed. The NSM reached
FULL_ON and `mediaonoff` had 36 of 36 clients. After putting the stick back in, it has to
be selected again in the Media menu; then it lists and plays. In one of the two boots checked,
the NSM passed through SHUTDOWN_MODE for 0.4 s at start, before the first VehicleCondition
value arrived; the other had none.

Still missing: audible sound (the PCM would have to be carried to the host), and any
source other than USB (radio, Bluetooth and the rest are listed but have no provider).
Only the front USB port was tried. Not tested: the Windows build.
