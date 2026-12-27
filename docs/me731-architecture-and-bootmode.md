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
   - Hardware-verified Alfa ME7.3.1 EEPROM layout (confirmed against real dump `0261207811-1037367622`):
     - 1 KB (`1024` bytes) organized as 64 × 16-byte pages (`0x0000`–`0x03F0`).
     - Each 16-byte page consists of 14 data bytes (`page[0:14]`) followed by a 2-byte little-endian `uint16` checksum (`page[14:16]`).
     - Normal pages (`0x00`, `0x03`, `0x04`, `0x07`–`0x0D`): `checksum = (0x10000 - sum(page[0:14]) - primary_page_index) & 0xFFFF` (mirrored pages like `0x0A` use their primary page index `9`).
     - Pages `0x0050` (page 5) and `0x0060` (page 6) carry mirrored Alfa CODE 2 virgin/immo status bytes at offsets **`0x0058`** and **`0x0068`** (paired: `0x25` → virgin: bitwise complement `0xDA`), with row checksum formula **`(0x0DF1 - sum(page[0:14])) & 0xFFFF`** at **`0x005E`** and **`0x006E`** (so changing `0x25 → 0xDA` subtracts `0xB5` from the checksum).
     - Embedded ECU identity strings inside ST95080: Bosch HW at `0x0092` (mirrored `0x00A2`), Bosch SW at `0x00B2`, Alfa drawing number at `0x00C0`, ISO code at `0x00D6`.
2. **1:1 Clone (Flash + EEPROM):**
   - Copies both the 512 KB Flash and 1 KB EEPROM from your original ECU to a matching Bosch hardware ECU. Plug-and-play interchangeable without relearning.
3. **Immo-OFF (`AM29F400BB` Flash):**
   - Patches the C167 immobilizer authorization branch in the 512 KB flash (and recalculates all ME7 flash checksums — Main, Multipoint, CRC).
   - Must be verified instruction-by-instruction on the actual 156 GTA firmware disassembly before ever flashing.

---

## 5. Connector A Boot Mode Pinout (Alfa Romeo ME3.1 / ME7.3.1)

The ME7.3.1 has two 64-pin connectors (**A** and **B**). **Connector A** is on the identification-label side (vehicle harness side; Connector B is engine harness side). Connector A has 4 rows of 16 pins (`1–16`, `17–32`, `33–48`, `49–64`).

| Connector A Pin(s) | Function | Source / Status |
|---|---|---|
| **A24, A25, A49** *(+ ECU housing)* | **0V (GND)** | Confirmed (ByteShooter Alfa ME3.1/ME7.3.1 bench diagram) |
| **A15** | **+12V direct (Kl. 30)** | Confirmed (ByteShooter Alfa ME3.1/ME7.3.1 bench diagram) |
| **A16, A32, A47, A48** | **+12V ignition (Kl. 15)** | Confirmed (ByteShooter Alfa ME3.1/ME7.3.1 bench diagram) |
| **A53** | **Diagnostic K-Line** → OBD-II Pin 7 / VAG KKL K-Line | Confirmed (Alfa eLearn & ByteShooter) |
| **A20** | **C167 Boot Mode (`P0L.4`)** → **0V (GND)** *before* applying +12V | Confirmed (Alfa eLearn & ByteShooter) |

> **Warning:** Alfa Romeo ME7.3.1 has a **different** pinout from Fiat ME7.3H4 (Punto/Stilo). Always double-check pin orientation on Connector A (label side, pin 1 bottom-right / pin 64 top-left) and use a current-limited 12V bench supply (~1–2 A limit) on first power-up!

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

---

## 7. Known Alfa Romeo 156 GTA (3.2 V6) ME7.3.1 Part Numbers

Always confirm your exact HW/SW via `openme731 recon` (`1A 92` / `1A 94` / `1A 91`) before searching for or comparing a stock `.bin`:

| Bosch HW | Bosch SW | Alfa / Fiat OE | Notes |
|---|---|---|---|
| `0 261 207 609` | `1 037 363 702` | `55180795` / `73500524` | Alfa 156 3.2 V6 GTA (250 hp) |
| `0 261 207 811` | `1 037 367 622` | `55184707` | Alfa 156 3.2 V6 GTA (ISO `7C862F0107`) |

---

## 8. Busso V6 Donor ECU Compatibility & Self-Reliance Blueprint

Because genuine **Alfa Romeo 156 GTA (3.2 V6) ME7.3.1** ECUs are extremely scarce, long-term self-reliance depends on two things: **(a)** verified backups of your own working ECU, and **(b)** knowing which donor ECUs are safe to flash with your GTA firmware.

### Donor ECU Compatibility Matrix

| Donor Vehicle / Engine | Bosch ECU Family | Known Bosch HW Numbers | Verdict for 156 GTA (3.2 ME7.3.1) |
|---|---|---|---|
| **156 GTA 3.2 V6** | **ME7.3.1** | `0 261 207 609`, `0 261 207 811` | **Exact match.** 1:1 clone (Flash + EEPROM) or virginized EEPROM. |
| **147 GTA 3.2 V6** | **ME7.3.1** | `0 261 207 967` | **Best donor.** Same 6-cyl ME7.3.1 hardware (C167CR + `AM29F400BB` + `ST95080`). Flash full 156 GTA 512 KB Flash + 156 GTA EEPROM (clone or virgin) in Boot Mode to convert from 147 CAN body-computer firmware to 156 K-Line CODE 2 firmware. |
| **GT 3.2 V6** | **ME7.3.1** | `0 261 208 571`, `0 261 208 320` | **Best donor.** Same 6-cyl ME7.3.1 hardware; flash full 156 GTA 512 KB Flash + EEPROM in Boot Mode. |
| **166 3.2 V6 / GTV & Spider 3.2 V6 (CF3)** | **ME7.3.1** | *(3.2 CF3 ME7.3.1 variants)* | **Strong donor.** Same 6-cyl ME7.3.1 hardware; flash full 156 GTA 512 KB Flash + EEPROM in Boot Mode. |
| **156 2.5 V6 Euro 3 / CF3** (2001–2005, DBW) & **166/GTV 2.5/3.0 CF3** | **ME3.1** | `0 261 206 663`, `0 261 207 597`, `0 261 206 705` | **Experimental / verify before relying on it.** Shares the 2×64-pin hybrid housing, C167, `AM29F400BB` (512 KB), `ST95080` (1 KB), 6 ignition/injector drivers, DBW, and Connector A Boot Mode pinout — **but** `ME3.1` is not blindly guaranteed 100% hardware-identical to `ME7.3.1` (possible CAN/periphery revision differences). Validate on bench & car before treating as a proven spare. |
| **156 2.5 V6 Euro 2 / CF2** (1997–2000, cable throttle) | **ME2.1** | *(CF2 ME2.1)* | **Incompatible.** No electronic throttle (DBW) hardware. |
| **147 / 156 / GT 1.6 / 1.8 / 2.0 Twin Spark** | **ME7.3.1 (4-cyl)** | `0 261 206 707`–`716`, `0 261 208 725` | **Cannot run a V6 engine** (only 4 ignition/injector power stages), but ideal as a **€25–€50 bench test mule** for Boot Mode tooling. |

> **Long-term fallback:** Plug-and-play standalone ECU kits (e.g. EcuMaster Black/Pro 8 or SCS Delta 900 with direct ME7.3.1 2×64-pin harness adapters) exist as an ultimate fallback if hybrid Bosch units become completely unobtainable.
> **Preventive care:** The primary failure mode of ME7.3.1 on Busso V6 engines is radiant heat from the rear bank manifold/pre-cat directly beneath the ECU breaking internal hybrid wire bonds. Heat shielding or ECU relocation significantly extends lifespan.

### Two-Pillar Self-Reliance Workflow

1. **Vault Backup (Read-Only, Zero Risk):**
   - Double-read `AM29F400BB` (512 KB Flash) and `ST95080` (1 KB EEPROM) in Boot Mode via VAG KKL USB (PC or Android USB-C OTG) and verify identical SHA-256 hashes across both passes.
   - Store immutable copies off-car.
2. **Failure Mode 1 — ECU Hardware Failure:**
   - Source a compatible 6-cyl donor ECU (table above) and flash your backed-up 512 KB Flash + either your original 1 KB EEPROM (**1:1 clone**, plug-and-play with existing keys) or a virginized 1 KB EEPROM (`openme731 eeprom-virginize`, auto-learns your car's Alfa CODE 2 on first MAR).
3. **Failure Mode 2 — Key Transponder or Alfa CODE 2 Box Failure:**
   - **Preventive:** Have a spare physical transponder key cloned/programmed while a working key exists.
   - **Software Recovery (Immo-OFF):** Patch the immobilizer check in your backed-up 512 KB GTA Flash (verified on your exact C167 disassembly, with valid ME7 Main/Multipoint/CRC checksums) and flash in Boot Mode. *(Note: the dashboard CODE warning lamp may remain lit if the CODE 2 box itself sees no valid key.)*

---

## 9. Related Open-Source ME7 References

- [`nyetlabs/me7-logger`](https://github.com/nyetlabs/me7-logger) — Open-source Go replacement for ME7Info / ME7Logger (`me7info` scans ME7 C167 binaries with masked byte needles to generate TunerPro `.xdf`, WinOLS `.kp`, Ghidra label `.tsv`, and `.ecu` RAM logger definitions; `me7logger` logs RAM over K-Line via `0x23` or `Session 0x86`). Primarily VAG ME7.1/ME7.5-focused, so Alfa ME7.3.1 needles require verification against a real 512 KB GTA dump.


