# Static Analysis & C167 Boot Mode Protocol Specification (`ME7EEPROM` v1.40)

Static inspection performed in an isolated sandbox (binary was **never executed**).

---

## 1. Binary Verification & Safety Verdict (`ME7EEPROM_1.4.exe`)

- **Archive SHA-256 (`ME7EEPROM_1.4.zip`):** `2e38bba1dc44ed0f4875ad6e7fb7583665602d5d471949782eb251897953384d`
- **Binary SHA-256 (`ME7EEPROM_1.4.exe`):** `ca9284610729a01f9dda585d7345c188d70a8e8d096568041b620d897a530445`
- **Format:** PE32 console executable (`i386`), `43,520` bytes, MinGW GCC 2.21 build, PE timestamp `Sun Jul 22 16:40:25 2012`.
- **Verdict: Clean (genuine 2012 ArgDub `ME7_EEPROM v1.40` utility).**
  - Unpacked, 8 standard MinGW sections (`.text`, `.data`, `.rdata`, `.eh_fram`, `.bss`, `.idata`, `.CRT`, `.tls`), no overlay or packer.
  - Imports **only** `KERNEL32.dll` (Win32 serial COM port APIs: `CreateFileA`, `BuildCommDCBA`, `SetCommState`, `SetCommTimeouts`, `SetCommBreak`, `ClearCommBreak`, `PurgeComm`, `ReadFile`, `WriteFile`, `Sleep`, `CloseHandle`, plus standard CRT/TLS) and `msvcrt.dll` (file/stdio/heap).
  - **Zero** networking (`ws2_32`/`wininet`/`winhttp`), **zero** registry (`advapi32`), **zero** process/shell execution (`CreateProcess`/`ShellExecute`/`WinExec`).

---

## 2. Why `--OBD` Does Not Apply to Alfa ME7.3.1

Static disassembly (`0x40318C`–`0x404900`) confirms that `--OBD` uses **VAG KWP1281** (5-baud slow init, byte-complement acks, `SoftCod` / `WSC` identification, and VAG RAM-mirror reading). It is VAG-specific and does not support Alfa Romeo KWP2000Fast (`0x10` physical addressing). For Alfa Romeo ME7.3.1, **Boot Mode (`--bootmode 95080 --CSpin P4.7`)** is required.

---

## 3. Root Cause of the Infamous Write-Verify Error (`0x70101`)

The community guide (`Alfa_Romeo_ME7.3.1_virgin2.pdf`) notes:
> *"You will get an error message since the tool tries to verify the written file, but it seems you need to reboot the ECU before making another read."*

Disassembly of the write/verify routine (`0x4015DC`–`0x401632`) reveals the actual cause is a **use-after-free bug inside `ME7EEPROM_1.4.exe`**, NOT an ECU reboot requirement:

```text
0x4015E4: verify_buf = malloc(size)           ; allocate 1024 bytes
0x401606: err = eeprom_read(mem_type, verify_buf)
0x401610: if (err != 0) goto cleanup
0x401614: free(verify_buf)                    ; <-- BUG: frees buffer BEFORE comparing!
0x401625: if (memcmp(write_buf, verify_buf, size) != 0)
0x40162D:     return 0x70101                  ; <-- msvcrt free() overwrote heap header!
```

Because `msvcrt.dll!free()` immediately overwrites the first bytes of the freed block with free-list metadata, `memcmp()` sees a mismatch and returns error `0x70101` even when the EEPROM write and readback succeeded 100%. Rebooting and doing a separate `-r` read + `openme731 eeprom-diff` confirms the actual written content.

---

## 4. Documented C167 Boot Mode & Infineon MiniMon Wire Protocol

The boot-mode path (`0x402750`–`0x403188` and `0x40138C`–`0x401DB0`) uses the standard Infineon **C167 Hardware Bootstrap Loader (BSL)** + **Infineon MiniMon** RAM monitor protocol over a dumb FTDI K-Line UART (`8N1`, default `10400` baud; supported: `9600`, `10400`, `19200`, `57600`). Every transmitted byte echoes back on half-duplex K-Line and must be stripped/verified.

### Step-by-Step Sequence

1. **C167 Hardware BSL Handshake (`0x4027FC`):**
   - Transmit `0x00` (auto-baud), verify echo `0x00`, receive 1-byte silicon ID:
     - `0xD5` → C167CR / C167CS / C167SR (accepted; `0x55`/`0xA5`/`0xC5` rejected as older C166/C167/C165).
2. **Primary 32-Byte BSL Loader (`0x40275C`):**
   - Transmit 32-byte primary loader into C167 internal RAM (`0xFA40`), wait for `0x01` ACK.
   - The primary loader then receives the secondary **MiniMon** monitor (`394` bytes into `0xFA60`–`0xFBE9`) and jumps (`JMPS 0, 0xFA60`).
3. **MiniMon Ping (`0x402E18`):**
   - Send `0x93` → receive `0xAA 0xEA` (MonitorCore alive).
4. **Read `IDCHIP` (`0x40758B`):**
   - MiniMon `ReadWord` (`0xCD`) at address `0x00F07C` (`IDCHIP` SFR); verifies `(idchip & 0xFF00) == 0x0C00` (C167CS/CR family).
5. **Initialize Bus & System Registers (`0x401CB8`):**
   - MiniMon `WriteWord` (`0x82`) + readback verify:
     - `SYSCON` (`0x00FF12`) = `0xE604`
     - `BUSCON0` (`0x00FF0C`) = `0x04AE`
   - *(Note: once `SYSCON`/`BUSCON0` are initialized, MiniMon's `0x85` `ReadBlock` can read arbitrary 24-bit C167 memory ranges — including external AM29F400BB Flash — completely read-only!)*
6. **Upload SPI EEPROM Driver to `0x00F600` (`0x4016B8`):**
   - Driver size: `0x35C` (`860`) bytes uploaded via MiniMon `WriteBlock` (`0x84`) to `0x00F600` (entry point `0x00F610`).
   - The first 12 bytes at `0x00F600` are three 4-byte C167 helper stubs (`BCLR CS; RET`, `BSET CS; RET`, `BSET DP_CS; RET`) dynamically patched from `--CSpin Px.n`:
     - Port SFR byte encodings (C167 short bit-addressable SFR addresses):
       - `P2`: port `0xE0` (`0xFFC0`), dir `0xE1` (`0xFFC2`)
       - `P3`: port `0xE2` (`0xFFC4`), dir `0xE3` (`0xFFC6`)
       - **`P4` (Alfa ME7.3.1 `P4.7`):** port `0xE4` (`0xFFC8`), dir `0xE5` (`0xFFCA`) → bytes `7E E4 CB 00` (`BCLR P4.7; RET`), `7F E4 CB 00` (`BSET P4.7; RET`), `7F E5 CB 00` (`BSET DP4.7; RET`)
       - `P6`: port `0xE6` (`0xFFCC`), dir `0xE7` (`0xFFCE`)
       - `P7`: port `0xE8` (`0xFFD0`), dir `0xE9` (`0xFFD2`)
       - `P8`: port `0xEA` (`0xFFD4`), dir `0xEB` (`0xFFD6`)
7. **SPI EEPROM Driver Calls (`call_driver_cmd` `0x9F` at `0x00F610`):**
   - Parameters are 8 × 16-bit little-endian words (`param[0..7]`):
     - `param[0] = 0x93`: Ping driver → expects `out[7] == 0x55`
     - `param[0] = 0x01`: Configure C167 SSC SPI interface
     - `param[0] = 0x02`: Issue SPI `WREN` (Write Enable)
     - `param[0] = 0x04`: Read SPI Status Register (`RDSR`) → returned in `out[5]`
     - `param[0] = 0x06`: Read EEPROM chunk (`0x200` = 512 bytes) into C167 RAM buffer `0xFC00` (`param[3] = eeprom_offset`, `param[4] = 0x200`, `param[5] = 0xFC00`, `param[6] = 3`, `param[7] = mem_type`), then host fetches 512 bytes via MiniMon `0x85` `ReadBlock(0xFC00, 0x200)`
     - `param[0] = 0x07`: Write 16-byte EEPROM page from C167 RAM (`0xFC00..0xFDFF` uploaded via `0x84` `WriteBlock`, then per 16-byte page: call `param[0]=2` WREN, then `param[0]=7` with `eeprom_addr`, `len=0x10`, `ram_addr`, `3`, `mem_type`).

### MiniMon Wire Framing Reference

| Command | Opcode | Request Payload | Reply |
|---|---|---|---|
| **Ping** | `0x93` | *(none)* | `0xAA 0xEA` |
| **ReadWord** | `0xCD` | `addr[0..2]` (24-bit LE) | `0xAA` (after cmd), then `val_lo val_hi 0xEA` |
| **WriteWord** | `0x82` | `addr[0..2]`, `val_lo val_hi` | `0xAA` (after cmd), then `0xEA` |
| **WriteBlock** | `0x84` | `addr[0..2]`, `len_lo len_hi`, `data[0..len-1]` | `0xAA` (after cmd), then `0xEA` (followed by `0x33` XOR checksum verify) |
| **ReadBlock** | `0x85` | `addr[0..2]`, `len_lo len_hi` | `0xAA` (after cmd), then `data[0..len-1]`, `0xEA` (followed by `0x33` XOR checksum verify) |
| **GetXorChecksum** | `0x33` | *(none)* | `0xAA`, then `xor_byte 0xEA` (XOR of all transferred block bytes) |
| **CallDriver** | `0x9F` | `addr[0..2]`, `8 × uint16_le` (19 bytes total) | `0xAA` (after cmd), then `8 × uint16_le` + `0xEA` (17 bytes total) |

---

## 5. Clean-Room Implementation Policy

`open-bosch-me731` does **not** redistribute any compiled binary code extracted from `ME7EEPROM_1.4.exe`. This document serves solely as an open protocol specification so future Phase 2 tools in `open-bosch-me731` can implement a 100% clean-room, open-source C167 RAM loader for both **AM29F400BB (512 KB Flash)** and **ST95080 (1 KB EEPROM)** — without the use-after-free verify bug!
