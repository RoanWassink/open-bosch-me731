# Open Bosch ME7.3.1

**Open-source OBD-II KWP2000 reconnaissance, C167 Boot Mode tooling, ST95080 EEPROM/virginizer, flash checksums, and map definitions** for **Bosch Motronic ME7.3.1** hybrid ECUs (Infineon C167CR + AM29F400BB 512 KB Flash + ST95080 1 KB EEPROM), focused on the **Alfa Romeo 156 GTA (3.2 V6 Busso)** and compatible Alfa Romeo / Fiat ME7.3.1 units.

Sister repository to [`RoanWassink/open-marelli-8gmf`](https://github.com/RoanWassink/open-marelli-8gmf). App & logging cockpit live in `RoanWassink/alfa-156-gta-obd`.

---

## Roadmap

1. **Phase 1 — Read-Only OBD-II KWP2000 Recon & C167 BSL Handshake** *(current)*
   - Read exact Bosch HW/SW/Boot/ISO IDs (`0x1A`), timing limits (`0x83`), supported diagnostic sessions (`0x10`), SecurityAccess seed formats (`0x27` RequestSeed-only, zero lockout risk), and `0x23` ReadMemoryByAddress availability over K-Line using **OBDLink SX USB** or **ELM327 USB**.
   - Verify **C167 Hardware Bootstrap Loader (BSL)** entry (`Connector A, Pin 20 → GND`) using a raw FTDI **VAG KKL USB** cable (`openme731 bsl-probe`).
   - Offline **ST95080 1 KB EEPROM** inspector, checksum analyzer, diff tool, and **Virginizer** (`0x0058`/`0x0068` + row checksums `0x005E`/`0x006E`).
2. **Phase 2 — Verified Full Backup & Firmware Reverse Engineering**
   - Full double-read verified backups of **AM29F400BB (512 KB Flash)** and **ST95080 (1 KB EEPROM)** in C167 Boot Mode (validated on a cheap Alfa 147/156 TS ME7.3.1 test bench ECU before touching the irreplaceable 156 GTA ECU!).
   - Reverse-engineer the 156 GTA C167 firmware for:
     - KWP2000 `0x27` Programming Seed/Key & OBD flash sequence;
     - ME7.3.1 Flash checksum verification & correction (Main + Multipoint + CRC);
     - Instruction-verified **Immo-OFF** patch.
3. **Phase 3 — Open-Source Boot Mode & OBD-II Flasher**
   - Safe, checksum-gated, readback-verified flashing over C167 Boot Mode (unbrickable recovery) and pure OBD-II KWP2000.
4. **Phase 4 — Community Map Definitions (3.2 V6 Busso)**
   - Open TunerPro `.xdf` definitions (`KFPED`, `KFMIRL`, `KFMIOP`, `KFZW`, fueling, knock control, rev limiter, throttle/anti-jerk).

---

## Available Hardware / Cables

| Cable / Adapter | Role |
|---|---|
| **OBDLink SX USB** (STN1110/STN1130 + FTDI) | Fast K-Line KWP2000 recon (`openme731 recon`), diagnostics, and future OBD flashing |
| **VAG KKL USB** (FTDI raw K-Line) | Raw UART K-Line for **C167 Boot Mode** (`openme731 bsl-probe`, 29F400BB Flash + ST95080 EEPROM R/W) |
| **ELM327 USB** | Backup K-Line / OBD-II adapter |
| **MultiECUScan colored adapters** | Pin routing for non-engine modules (not needed for ME7.3.1 on Pin 7) |

---

## Quick Start (Windows — 1-Click Read-Only OBD Recon)

1. Clone or download this repository on your Windows laptop (**Python 3.10+** required).
2. Connect your **OBDLink SX USB** to the 156 GTA OBD-II port and laptop.
3. Turn ignition ON (**MAR**), **engine OFF**.
4. Double-click **`Run_ME731_Recon.bat`**:
   - Automatically creates `.venv` and installs `openme731` on first run.
   - Runs the 100% **read-only** KWP2000 recon and writes `recon_me731_<timestamp>.json`.

### CLI Commands

```powershell
# List COM ports (OBDLink SX / FTDI KKL scored first):
.\.venv\Scripts\openme731.exe ports

# Offline test with built-in ME7.3.1 simulator:
.\.venv\Scripts\openme731.exe recon --simulate

# Read-only OBD recon on the car (ignition MAR, engine OFF):
.\.venv\Scripts\openme731.exe recon

# Include 10 85 Programming Session probe (read-only, battery > 12.0V, engine OFF):
.\.venv\Scripts\openme731.exe recon --probe-programming

# Also scan KWP2000 0x21 local data blocks:
.\.venv\Scripts\openme731.exe recon --scan-21

# Verify C167 Boot Mode entry via VAG KKL USB (Connector A Pin 20 -> GND before power-on):
.\.venv\Scripts\openme731.exe bsl-probe --port COM3

# 100% read-only SHA-256 double-read Vault Backup (512 KB Flash + 1 KB EEPROM via VAG KKL USB):
.\.venv\Scripts\openme731.exe bsl-backup --target both --baud 57600
# Or double-click Run_ME731_BootBackup.bat for an interactive Dutch Windows wizard!
# Test without car using the built-in C167CR simulator:
.\.venv\Scripts\openme731.exe bsl-backup --target both --simulate

# Offline ST95080 EEPROM tools:
.\.venv\Scripts\openme731.exe eeprom-inspect eeprom_95080.bin
.\.venv\Scripts\openme731.exe eeprom-virginize eeprom_95080.bin --out eeprom_95080_virgin.bin
.\.venv\Scripts\openme731.exe eeprom-diff eeprom_a.bin eeprom_b.bin
```

---

## Safety Guarantees

- `openme731 recon` is **100% read-only**:
  - **Never** sends SecurityAccess keys (only `RequestSeed`, so zero ECU lockout risk).
  - **Never** sends erase (`0x31`) or download (`0x34`) services.
  - Restores clean KWP2000/OBD-II state (`82` StopCommunication + `ATD`) on exit.
- `openme731 bsl-probe` and `openme731 bsl-backup` are **100% read-only by construction**:
  - The clean-room MIT C167CR RAM agent (`c167_agent.py`) contains **zero** flash erase/program routines and **zero** SPI EEPROM write/WREN opcodes.
  - Every chunk is verified with an XOR checksum + `0x55` framing trailer and retried automatically; Vault Backups default to **double-read SHA-256 verification** across two full passes.
- `openme731 eeprom-virginize` **never** overwrites your original file in-place; it always writes to a separate output file and verifies mirrored bytes + row checksum deltas.
- Never share `.bin` flash/EEPROM dumps publicly (manufacturer software & immobilizer/VIN data). Share only recon JSONs, docs, and `.xdf` definitions.

---

## Documentation

- [docs/me731-architecture-and-bootmode.md](docs/me731-architecture-and-bootmode.md) — Hardware architecture, cable roles, verified Connector A boot pinout, Virginize vs. Clone vs. Immo-OFF, and safety rules for the rare 156 GTA ECU.
- [docs/kwp2000-car-side-reference.md](docs/kwp2000-car-side-reference.md) — Alfa 156 K-Line KWP2000 framing, keep-alive, DTCs, and NRC reference (from Multiecuscan 5.5.0).
- [docs/re-me7eeprom-c167-protocol.md](docs/re-me7eeprom-c167-protocol.md) — Static safety analysis of `ME7EEPROM` v1.40, root cause of its `0x70101` verify bug, and open C167 BSL / MiniMon wire protocol specification.
