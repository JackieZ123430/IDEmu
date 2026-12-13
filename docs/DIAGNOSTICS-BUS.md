# What a head unit says on the bus, and "ISTA says the CIC is missing"

Issue #24 asked for a list of the payloads the CIC sends and expects, and for a tool to analyse captures. Honest scope: IDEmu emulates the **head unit's software** (HMI plus its MOST/SOME-IP
peers), not the car's buses, so it has no recording of what a real CIC transmits and does not contain a table of K-CAN/D-CAN payloads. What exists, and what is new:

## What the repo already documents

| Topic | Where |
|---|---|
| MOST functions the HMI uses/serves per FBlock (device, FktID, name) | `idemu/data/hmi_most_map.json`, `idemu/data/hmi_most_subscriptions.json`, `tools/hmi_most_map.py`, `tools/cic/mostscan.py` |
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
python3 tools/busprofile.py capture.log --diag    # only 0x600-0x6FF: tester -> ECU and the ECU answers
python3 tools/busprofile.py with.log --diff without.log   # IDs the removed module used to send
```

The practical recipe for the question in #24: record the bus **with** the module and **without** it, then `--diff` shows exactly which IDs the module was sending, and `--diag` shows which
diagnostic addresses are polled and who answers. The tool reports bytes and timing only; it does not guess signal meanings.

Not covered: MOST optical ring capture (needs a MOST analyser), ENET/DoIP/HSFZ captures (pcap; `tools/pcap_streams.py` is a different, video-oriented tool), and other modules' (CAS, IHKA) payload catalogues.
