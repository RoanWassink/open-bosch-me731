# Bosch Motronic ME7.3.1 — Architecture, Boot Mode, Immo & Safety Reference

Target vehicle: **Alfa Romeo 156 GTA (3.2 V6 24V Busso, 932A.000)** (also applicable across Alfa Romeo 147 / 156 / 166 / GT / GTV ME7.3.1 variants).

---

## 1. Hardware Architecture

| Component | Bosch ME7.3.1 Specification |
|---|---|
| **Packaging** | Sealed ceramic hybrid ECU — **NEVER open the metal housing** (wire bonds are potted in gel and will be destroyed). |
| **Microcontroller (MCU)** | Infineon / Siemens **C167CR** (16-bit little-endian, 20/24 MHz class) |
| **External Flash** | **AM29F400BB** — **512 KB** (`0x80000` bytes), mapped at C167 address `0x800000` (contains bootloader, C167 application code, and all calibration maps) |
| **External Serial EEPROM** | **ST95080** — **1 KB** (`1024` bytes, 64 × 16-byte pages), SPI connected with **Chip Select `P4.7`** (contains Alfa CODE 2 immobilizer pairing/virgin status, adaptations, DTC history, ECU identity) |
| **Diagnostic Bus** | **K-Line (OBD-II Pin 7)** — ISO 14230-4 / KWP2000 Fast Init (`10,400 baud` default), physical ECU address `0x10`, tester `0xF1` |
| **Boot Mode Pin** | Externally accessible on **Connector A, Pin 20** (pulled to **GND** before applying +12V ignition enters C167 hardware ROM Bootstrap Loader — **no opening required!**) |

---

## 2. Available Hardware & Cables (Project Reference)

| Adapter / Cable | Acquired | Role on ME7.3.1 |
|---|---|---|
| **OBDLink SX USB** (STN1110/STN1130 + FTDI) | €59.50 — July 2024 | Fast K-Line KWP2000 diagnostics, live logging, OBD recon (`1A`, `10`, `21`, `23`, `27`), and future KWP2000 OBD flashing once seed/key is reversed from firmware. **Cannot** speak raw C167 BSL. |
| **VAG KKL USB** (dumb FTDI K-Line UART) | €27.50 — July 2024 | **Primary flashing & recovery cable.** Raw UART K-Line without ELM/STN framing — required for **C167 Boot Mode (BSL)** to read/write **AM29F400BB (512 KB Flash)** and **ST95080 (1 KB EEPROM)**, as well as raw KWP2000. |
| **ELM327 USB** | May 2023 | Backup OBD-II / diagnostic adapter. |
| **MultiECUScan colored adapter set** | August 2023 | Pin-routing adapters for non-engine Alfa/Fiat modules (ABS, Airbag, EPS, B-CAN); not required for Engine ECU on Pin 7. |

---

## 3. Capabilities Matrix: Pure OBD vs. C167 Boot Mode (Pin 20)

| Operation | Pure OBD (KWP2000, no boot pin) | C167 Boot Mode (`A20 → GND` + VAG KKL USB) |
|---|---|---|
| **ECU ID & KWP2000 Recon** (`1A`, `10`, `27` seeds, `23` read probe) | Yes (OBDLink SX or VAG KKL) | Yes |
| **Full 512 KB Flash Read (`AM29F400BB`)** | Usually blocked on stock Alfa ME7.3.1 unless `0x23` is open | **Always 100% full read** (no seed/key required!) |
| **Full 512 KB Flash Write / Recovery** | Requires reversed `10 85` + `27` Seed/Key + valid immo unlock | **Always 100% full write & unbrickable**, regardless of immo or failed OBD write |
| **1 KB EEPROM Read / Write (`ST95080`, `CS=P4.7`)** | Not supported over KWP2000 | **Yes** (C167 RAM agent via SSC SPI `P4.7`) |
| **Virginize** (auto-learn car's CODE 2 on next MAR) | No | **Yes** (`ST95080` bytes `0x0058` & `0x0068` + row checksums `0x005E` & `0x006E`) |
| **1:1 Full Clone** (Flash + EEPROM) | No | **Yes** (copy verified 512 KB Flash + 1 KB EEPROM to compatible HW ECU) |
| **Immo-OFF** (disable immobilizer check permanently) | Only after full flash dump + reversed OBD flash | **Yes** (verified C167 flash patch + ME7 flash checksums) |

---

## 4. Virginize vs. 1:1 Clone vs. Immo-OFF

1. **Virginize (`ST95080` EEPROM):**
   - Clears the donor vehicle pairing from a used ME7.3.1.
   - When installed in your 156 GTA and ignition is turned to **MAR**, the ECU automatically learns your car's **Alfa CODE 2** transponder code. Anti-theft stays 100% functional.
   - Documented Alfa ME7.3.1 EEPROM layout:
     - 1 KB (`1024` bytes) organized as 64 × 16-byte pages (`0x0000`–`0x03F0`).
     - Each 16-byte page consists of 14 data bytes (`page[0:14]`) followed by a 2-byte little-endian `uint16` checksum (`page[14:16]`).
     - Pages `0x0050` (page 5) and `0x0060` (page 6) carry mirrored virgin/immo status bytes at offsets **`0x0058`** and **`0x0068`** (paired: `0x25` → virgin: bitwise complement `0xDA`).
     - Row checksums at **`0x005E`** and **`0x006E`** satisfy `new_cs = (old_cs - (new_val - old_val)) & 0xFFFF` (e.g. `0x25 → 0xDA` adds `+0xB5` to byte sum, so checksum decreases by `0xB5`).
2. **1:1 Clone (Flash + EEPROM):**
   - Copies both the 512 KB Flash and 1 KB EEPROM from your original ECU to a matching Bosch hardware ECU. Plug-and-play interchangeable without relearning.
3. **Immo-OFF (`AM29F400BB` Flash):**
   - Patches the C167 immobilizer authorization branch in the 512 KB flash (and recalculates all ME7 flash checksums — Main, Multipoint, CRC).
   - Must be verified instruction-by-instruction on the actual 156 GTA firmware disassembly before ever flashing.

---

## 5. Connector A Boot Mode Pinout & Mandatory Pre-Power Checks

The ME7.3.1 has two 64-pin connectors (**A** and **B**). **Connector A** is on the identification-label side (vehicle harness side; Connector B is engine harness side).

| Connector A Pin | Function | Verification Status |
|---|---|---|
| **A20** | **C167 Boot Mode (`P0L.4`)** — connect to **GND** *before* powering on to enter C167 BSL | Confirmed (Alfa eLearn & Bosch ME7.3.1 docs) |
| **A53** | **Diagnostic K-Line** → OBD-II Pin 7 / VAG KKL K-Line | Confirmed (Alfa eLearn) |
| **ECU Metal Housing** | **Power Ground (GND)** (plus harness signal grounds) | Confirmed |
| **+12V Permanent (Kl. 30) & +12V Ignition (Kl. 15)** | **CAUTION — DO NOT ASSUME FROM FIAT ME7.3H4!** Alfa ME7.3.1 has a different supply pinout from Fiat ME7.3H4 (commonly reported Alfa pins include A15/A16/A32/A47/A48/A38 depending on variant). | **MUST BE VERIFIED** against the Alfa 156 GTA eLearn wiring diagram and with a multimeter on your car's Connector A harness before powering any ECU on a bench! |

### C167 Hardware Bootstrap Loader (BSL) Protocol
1. Power OFF the ECU.
2. Tie **Connector A Pin 20** to **GND** (via a switch or jumper).
3. Power ON (+12V Kl. 30 + Kl. 15). Wait ~100 ms. *(The C167 latches `P0L.4 = 0` at reset and enters its mask-ROM Bootstrap Loader; you can release Pin 20 after reset if desired, or keep it tied during the session.)*
4. Send a single `0x00` byte over K-Line at `9600 baud` (8N1) using the **VAG KKL USB** cable.
5. Strip the K-Line half-duplex echo (`0x00`). The C167 responds with its **1-byte silicon ID**:
   - **`0xD5`** — Infineon C167CR / C167CS / C167SR (expected on Bosch ME7.3.1)
   - **`0xC5`** — C167 / C166 derivative
   - **`0x55`** — legacy C166
6. Once the ID byte is received, the C167 waits for a **32-byte primary loader** into internal RAM (`0xFA40`), which then receives the secondary RAM driver for `29F400BB` Flash R/W and `ST95080` (`CS=P4.7`) EEPROM R/W.

---

## 6. Critical Safety Strategy (156 GTA ECU Is Practically Irreplaceable)

Because a genuine **Alfa Romeo 156 GTA 3.2 V6 ME7.3.1** ECU is extremely rare and difficult to replace:

1. **Read-Only First:** Run `openme731 recon` (100% read-only over OBDLink SX) to record exact Bosch HW/SW IDs and check what KWP2000 services are open over OBD.
2. **Double-Read Verified Full Backups:** Before ever writing a single byte to the GTA ECU, dump **both** the 512 KB `AM29F400BB` Flash and the 1 KB `ST95080` EEPROM **twice** and confirm identical SHA-256 hashes. Keep immutable copies off-car.
3. **Cheap Test-Bench Mule Strongly Recommended:** A scrapyard **Alfa 147 / 156 1.6 or 2.0 Twin Spark ME7.3.1** costs roughly €25–€50 and uses the **exact same C167CR + AM29F400BB + ST95080 (`CS=P4.7`) + Connector A Pin 20 boot hardware** (only fewer ignition/injector power stages). Validate every write/erase/virginize tool on a cheap TS ME7.3.1 bench ECU first before touching the GTA ECU!
4. **Never Write Without Verified Checksums:** ME7.3.1 verifies Flash Main + Multipoint (+ optional CRC) checksums and EEPROM per-page checksums on boot. Every write tool must refuse invalid checksums.
