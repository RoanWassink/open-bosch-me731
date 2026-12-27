# Alfa Romeo 156 (K-Line / KWP2000Fast) — Car-Side Protocol Reference

Distilled from car-side communications extracted from Multiecuscan 5.5.0 (full cross-vehicle reference covering 156, Giulietta, and Giulia is stored in `alfa-156-gta-obd/docs/CAR_SIDE_COMMS.md`).

---

## 1. Physical Layer & Addressing

- **Bus:** K-Line on OBD-II Pin 7 (`10,400 baud`, 8N1, half-duplex — every transmitted byte echoes back on K-Line).
- **Physical addressing:**
  - Engine ECU (Bosch ME7.3.1): `0x10`
  - Tester: `0xF1`
  - Physical KWP2000 header: `80 <target=10> <source=F1> <len>` (or `80|len <target> <source>` when `len <= 63`).
- **Wake-up:**
  - **KWP2000 Fast Init:** 25 ms low break (`TiniL`), 25 ms high (`TiniH` -> total 50 ms `Twup`; MES notes break ~10 ms / start-comm at ~24.5 ms in its driver), then `81 10 F1 81 <cs>`. Positive reply has `SID == 0xC1` (`StartCommunication` positive response).
  - **ISO9141 / KWP2000 Slow Init fallback:** 5-baud wake-up on target address, followed by `0x55` sync and key-bytes (`KB1`, `KB2`).
- **Frame checksum:** Additive sum of all frame bytes (excluding checksum) modulo 256 (`sum(frame) & 0xFF`).

## 2. Keep-Alive (`TesterPresent`)

- Logical frame: `01 3E` (length 1, service `0x3E`).
- Positive response: `[01][7E]`.
- Sent periodically while idle (default interval: `1000 ms`).

## 3. Standard KWP2000 Diagnostic Services (Verified on Alfa 156)

| Service | Logical Request | Positive Response | Notes |
|---|---|---|---|
| **ReadEcuIdentification** | `02 1A <id>` (e.g. `1A 97` ISO code, `1A 80/91/92/94/99`) | `[fmt][5A][id][data...]` | Data starts at `response[StartByte + 2]` |
| **ReadDataByLocalIdentifier** | `02 21 <lid>` | `[fmt][61][lid][data...]` | Live telemetry blocks |
| **ReadDTCsByStatus** | `04 18 00 FF 00` | `[fmt][58][count][DTC0 DTC1 status] × count` | 3 bytes per DTC |
| **ClearDiagnosticInformation** | `03 14 FF 00` | `[fmt][54]...` | Clears DTCs (and adaptations on ME7.3.1 via Mode 04) |
| **ReadFreezeFrame / DTC Detail** | `03 17 <DTC0> <DTC1>` | `[fmt][57]...` | Per-DTC detail fields |
| **StopCommunication** | `01 82` | `[fmt][C2]` | Cleanly releases physical/functional session |

### DTC Record Decoding (3-byte records)
- Top 2 bits of `DTC0`: `00` → `P`, `01` → `C`, `10` → `B`, `11` → `U`; remaining 6 bits + `DTC1` form 4 hex digits.
- `status` byte:
  - `0x80`: MIL / warning lamp ON
  - bits `0x60`: `00` no longer detected, `20` stored, `40` intermittent, `60` present/fatal
  - bits `0x08/0x04/0x02/0x01`: invalid signal / no signal / signal low / signal high

## 4. Negative Response Codes (`7F <SID> <NRC>`)

| NRC | Meaning |
|---:|---|
| `0x10` | General reject |
| `0x11` | Service not supported |
| `0x12` | Sub-function not supported / invalid format |
| `0x21` | Busy — repeat request |
| `0x22` | Conditions not correct / request sequence error |
| `0x24` | Request sequence error |
| `0x31` | Request out of range |
| `0x33` | Security access denied |
| `0x35` | Invalid key |
| `0x36` | Exceeded number of attempts |
| `0x37` | Required time delay not expired |
| `0x78` | Request correctly received — Response Pending (keep waiting!) |
| `0x7F` | Service not supported in active diagnostic session |
| `0x81`–`0x93` | Vehicle condition blocks (RPM, engine running, temp, speed, pedal, voltage) |

## 5. Programming / Flash Layer (To Be Discovered in Phase 1–2)

Multiecuscan is a diagnostic tool and does **not** perform ECU flashing. To unlock pure-OBD flashing on Bosch ME7.3.1, `open-bosch-me731` investigates:
1. `0x10` Diagnostic sessions (`81` default, `85` programming, `86` extended/development, `89` diagnostic)
2. `0x27` SecurityAccess seed formats (RequestSeed-only during recon!) and seed/key algorithm from firmware disassembly
3. `0x23` ReadMemoryByAddress availability
4. `0x34` / `0x36` / `0x37` / `0x31` Programming routines (from firmware disassembly once dumped via C167 Boot Mode)
