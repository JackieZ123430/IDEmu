# What a head unit says on the bus, and "ISTA says the CIC is missing"

Issue #24 asked for a list of the payloads the CIC sends and expects, and for a tool to analyse captures. IDEmu runs the **head unit's software**, so it can show what the CIC's
HMI says and expects over **MOST**. It has no recording of a real car's CAN, so there is no table of CAN payloads here.

## What the CIC's HMI sends and expects over MOST (measured)

Measured on CIC firmware `008_090_002`; details in `docs/CIC.md`.

* **Telegram, as the HMI's software sees it:** `[0..1]` size, `[2]` = 2, `[4..5]` source address, `[6]` FBlock, `[7]` instance, `[8..9]` FktID, `[10]` OpType (`0x00` Set, `0x0C` Status), `[11]` = 1, then data.
* **iDrive controller (FBlock `E5.1`), full payloads:**

  | FktID | Direction | Data |
  |---|---|---|
  | `C10` rotary encoder | to the HMI | `01 1D cnt pos_hi pos_lo 1E 00` (absolute position; the HMI moves by the difference) |
  | `C20` push button | to the HMI | `01 1D cnt state dir field bits` (field `1E` = push, `1D` = tilt, `00` = keys: 1 MENU, 2 BACK, 4 OPTION, 8 RADIO, 16 CD, 32 NAV, 64 TEL) |
  | `C30` encoder config | from the HMI, `Set` | `1D 01 nn 00 00 00 7F FF 1E`; answer `01 1D nn 00`, and only then does the rotary encoder work |

* **What else it subscribes to:** 27 FBlocks were announced and the FktIDs it asked for recorded: the table under "Dados do veículo" in `docs/CIC.md` (for example `40.1` is the radio, `32.1` the CD).
  The payload format of most of those is still unknown.
* **Repeat it on your firmware:** `tools/cic/mostscan.py` with a running CIC; `GET /api/most/seen` lists every telegram the HMI sent, and `POST /api/most/send` injects one.

## Other tables in the repo

| Topic | Where |
|---|---|
| MOST functions of the **NBT Evo** HMI (not the CIC) per FBlock (device, FktID, name) | `idemu/data/hmi_most_map.json`, `idemu/data/hmi_most_subscriptions.json`, `tools/hmi_most_map.py` |
| What the HMI sends to the cluster/HUD (FBlock `0xE0`/`0xE1`) and the `0xE5` central-control FBlock | `docs/CLUSTER_HUD.md`, `docs/CIC.md` |
| The V850 gateway/IPC channels and the message format | `docs/V850.md`, `docs/V850_FIRMWARE.md` (gateway firmware: SGW/DGW signal and diagnostic gateway, `DiagRouter`) |
| The virtual CAN signals IDEmu feeds to its own cluster panel (own database, not the car's) | `idemu/data/can_signals.json` |

## Why ISTA reports the module missing (general knowledge, not IDEmu-specific)

ISTA does not look at the head unit's application traffic. It talks UDS over the vehicle's diagnostic path (D-CAN or ENET/HSFZ through the central gateway) to each ECU address and lists those
that do not answer. BMW's diagnostic addressing is public: the tester uses CAN ID `0x6F1` and each ECU answers on `0x600 + its address` with the tester address `0xF1` in byte 0
(the head unit is commonly address `0x63`). On cars whose head unit is on the MOST ring, removing it also opens the ring, so other MOST members and the gateway's node list complain too. A
"dumb radio" that does not answer UDS at the head unit's address will always show as missing; making ISTA happy means answering the diagnostic requests for that address (identification
`0x22 F190`/`F18C`/`F101` reads and the session/TesterPresent services), which requires knowing the exact answers of your car's variant. Capture them from your own car before removing the unit.

## New: `tools/busprofile.py`

Summarises a `candump` log (`(ts) can0 1A0#...`, the same format the IDEmu CAN tab records and replays):

```bash
python3 tools/busprofile.py capture.log           # per ID: count, median period, DLC, which bytes vary
python3 tools/busprofile.py capture.log --diag    # only 0x600-0x6FF: ECUs the tester asked, who answered, who stayed silent
python3 tools/busprofile.py with.log --diff without.log   # IDs the removed module used to send
```

The practical recipe for the question in #24: record the bus **with** the module and **without** it, then `--diff` shows exactly which IDs the module was sending, and `--diag` shows which
diagnostic addresses are polled and who answers. The tool reports bytes and timing only; it does not guess signal meanings.

Not covered: MOST optical ring capture (needs a MOST analyser), ENET/DoIP/HSFZ captures (pcap; `tools/pcap_streams.py` is a different, video-oriented tool), and other modules' (CAS, IHKA) payload catalogues.
