# MOST function IDs answered by the virtual V850

Index of the MOST properties the IDEmu bridge (`idemu/most.py`, `MostCar.status_for`) answers to the HMI, with the state of
our knowledge. Details and the evidence trail are in [V850.md](V850.md) (section "Servidor MOST falso"). Status values:

* **verified** - the HMI log or the screen confirmed the layout *and* the meaning;
* **layout ok** - the HMI accepts the byte layout (no `invalid message` in `renderer.log`) but the meaning of the fields is a hypothesis;
* **partial** - drives something visible, but the feature is not complete;
* **no default** - the bridge has no value for it (the HMI keeps retrying the notification).

FBlock `0x05/0` = Vehicle, `0xD1/2` = SystemFunctionPowerMode, `0xDA/1` = map service (all answers come from `status_for`).

| FBlock/inst | Function | Name | Payload (as sent) | Source of the value | Status | Notes |
|---|---|---|---|---|---|---|
| 05/0 | `0x21f` | CTerminalStatus | 3 x u8, each <= 15: terminal state, then two flags | CAN signal `terminal_state` (default 69) | verified | 1st byte: 6,7 off; 8,9 KL R; 10,12 KL 15; 13 engine/KL 50. 12 enables the five "My Vehicle" items. Values above 15 raise `SVC_FatalError` and take the HMI down. |
| 05/0 | `0x224` | CIgnitionKey | u16, u8<=15, u8<=15, u8<=3, u8<=3 (6 bytes) | CAN signal `key_present` | layout ok | Meaning of the fields is a hypothesis (key present). The first u8 shows up in the log as `eActNoKeyPersonalisation`; loading the key profile takes 11-15 s (see heartbeat note in V850.md). |
| 05/0 | `0xc01` | CTyresStatus | u8, u8<=15, u8 state, u8 qualifier, u8 -> `00 00 a0 80 00` | constant | partial | The 3rd byte (`& 0xfc` in 20/60/80/a0/a8/b0/b8/e0/e8) selects the text of the pressure screen; the 4th must not be `0xff`. With RDC coding the tyre icon appears in Check Control. Meaning of `0xa0` (RDC active) is a hypothesis. Pressure numbers are still not shown. |
| 05/0 | `0xc02` | CTyrePressure | 4 x u16 (FL, FR, RL, RR) | CAN signals `tire_pressure_*` x 100 | layout ok | Unit (kPa) is a hypothesis; publishing 4 x 2400 turns the four wheels green. Values do not reach the on-screen numbers yet. |
| 05/0 | `0xc18` | CTyreState | 9 x u8, enum, u16 ... | - | no default | Layout extracted from `HmiMain3D`; 9 x `0xa0` tried with no visible effect. Not in `hmi_property_defaults.json`. |
| 05/0 | `0xc09`, `0xcfa`-`0xcfd` | tyre temperature, target pressure, axles | - | - | no default | Listed for completeness (same TPM work as `0xc18`). |
| D1/2 | `0xc10` | CSyncMarker | 4 bytes: `00 00 00 10` when the key is in the car | CAN signal `key_present` | verified | Bit 4 of the 4th byte is `bKeyInCar` (`CDevApplicationAvailability::onSyncMarkerStatus`); the log then shows `bKeyInCar=1`. |
| D1/2 | `0x430` | PowerState | u8 <= 16: 3 = `PM_fullon_useron`, 0 = all off | CAN signal `terminal_state` != 0 | verified | Without it the HMI believes `PM_alloff` and menus that need the terminal on stay grey. |
| D1/2 | `0x434` | CPowerStateDetailed | u8: `0x63` = `PMD_Fullon_useron`, 0 = sleep | same | verified | `0x64` would be `PMD_Entertainmentmode_useron`. |
| DA/1 | `0x21f` | CMC_AvailableScales (map) | u16 position, u8, then (u16 id, u8, u32 metres)..., ends with id `0xFFFF` | `mapsvc.SCALES_M` | layout ok | Same number as the Vehicle `0x21f`, different FBlock: always read the FBlock/instance first. |

Related answers (not in the request list): `0x621` CCarSpeed2, `0x228` CGearBox, `0x22c` CReverseGear, `0xcc2` CGearIndicator
(all FBlock 05/0, layout confirmed, meaning by hypothesis) and the 33 neutral zero defaults in `idemu/data/hmi_property_defaults.json`.

## Adding or changing an entry

1. Find the function with `tools/hmi_most_map.py` and read the HMI verdict for it in `environments/<id>/logs/renderer.log`.
2. Record the layout in `status_for` and a row here. Keep "verified" for confirmed meaning only.
3. Never copy firmware-derived dumps into this repository (see [../NOTICE](../NOTICE)).
