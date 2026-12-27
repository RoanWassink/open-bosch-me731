"""Clean-room, strictly READ-ONLY Infineon C167CR Boot Mode agent & mini-assembler.

MIT-licensed, written from scratch from the public Infineon C166 Family
Instruction Set Manual and C167CR User's Manual for Bosch Motronic ME7.3.1
(Infineon C167CR + AM29F400BB 512 KB external flash + ST95080 1 KB SPI EEPROM
on CS = P4.7).

Safety guarantee by construction:
  - This agent contains ZERO flash erase/program instructions and ZERO SPI
    EEPROM write/WREN/WRSR opcodes. It can physically only READ memory and
    SPI EEPROM status/data, ping, or issue a clean software reset (SRST).

Wire protocol (runs at the auto-bauded C167 BSL rate, half-duplex K-Line):
  1. Host sends 0x00 -> strips echo -> receives 0xD5 (C167CR/CS/SR).
  2. Host sends STAGE1_LOADER (exact 32 bytes -> 0xFA40..0xFA5F).
  3. Host sends STAGE2_RO_AGENT (STAGE2_LEN bytes -> 0xFA60..).
  4. Stage 2 disables WDT, initializes ME7.3.1 EBC registers (SYSCON=0xE204,
     BUSCON0=0x04AD, ADDRSEL1..4) BEFORE EINIT, executes EINIT (releasing
     #RSTOUT so external Flash & EEPROM leave reset), initializes C167 SSC
     SPI master + P4.7 CS HIGH, and replies with a 4-byte Ready Banner:
       'O' (0x4F), '7' (0x37), IDCHIP_LO, IDCHIP_HI
  5. Commands:
     - 0x50 ('P') Ping:
         Reply: 0x4F, 0x37
     - 0x52 ('R') Read 24-bit Memory Block (e.g. AM29F400BB at 0x800000..0x87FFFF):
         Args : addr_lo, addr_mid, addr_seg, len_lo, len_hi (len >= 1)
         Reply: <len bytes>, <xor_checksum>, 0x55
     - 0x45 ('E') Read ST95080 SPI EEPROM Block (CS = P4.7, 16-bit address):
         Args : ee_addr_lo, ee_addr_hi, len_lo, len_hi (len >= 1)
         Reply: <len bytes>, <xor_checksum>, 0x55
     - 0x53 ('S') Read ST95080 SPI Status Register (RDSR 0x05):
         Reply: <status_byte>, 0x55
     - 0x58 ('X') Clean Software Reset:
         Reply: 0x55, then executes SRST
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Protocol & Memory Map Constants
# ---------------------------------------------------------------------------

AGENT_MAGIC = b"O7"
AGENT_TRAILER = 0x55
AGENT_NACK = 0xEE

CMD_PING = 0x50          # 'P'
CMD_READ_MEM = 0x52      # 'R'
CMD_READ_EEPROM = 0x45   # 'E'
CMD_READ_EE_SR = 0x53    # 'S'
CMD_RESET = 0x58         # 'X'

ME731_FLASH_BASE = 0x800000
ME731_FLASH_SIZE = 0x080000  # 512 KB (AM29F400BB)
ME731_EEPROM_SIZE = 0x000400  # 1 KB (ST95080)

STAGE1_ORG = 0xFA40
STAGE2_ORG = 0xFA60

# ---------------------------------------------------------------------------
# Infineon C167CR Hardware Register Constants (User's Manual)
# ---------------------------------------------------------------------------

# Full 16-bit memory addresses (accessible in DPP3=3: 0x00C000..0x00FFFF)
MEM_IDCHIP = 0xF07C
MEM_SSCTB = 0xF0B0
MEM_SSCRB = 0xF0B2
MEM_S0TBUF = 0xFEB0
MEM_S0RBUF = 0xFEB2

# Short 8-bit SFR addresses: (addr - 0xFE00) // 2
SFR_SP = 0x09        # 0xFE12
SFR_ADDRSEL1 = 0x0C  # 0xFE18
SFR_ADDRSEL2 = 0x0D  # 0xFE1A
SFR_ADDRSEL3 = 0x0E  # 0xFE1C
SFR_ADDRSEL4 = 0x0F  # 0xFE1E
SFR_BUSCON0 = 0x86   # 0xFF0C
SFR_SYSCON = 0x89    # 0xFF12
SFR_BUSCON1 = 0x8A   # 0xFF14
SFR_BUSCON2 = 0x8B   # 0xFF16
SFR_SSCCON = 0xD9    # 0xFFB2

# Short 8-bit ESFR addresses (used under EXTR #1): (addr - 0xF000) // 2
ESFR_SSCBR = 0x5A    # 0xF0B4

# Bit-addressable SFR offsets: 0x80 + (addr - 0xFF00) // 2
BIT_S0TIC = 0xB6     # 0xFF6C (bit 7 = S0TIR)
BIT_S0RIC = 0xB7     # 0xFF6E (bit 7 = S0RIR)
BIT_SSCRIC = 0xBA    # 0xFF74 (bit 7 = SSCRIR)
BIT_P3 = 0xE2        # 0xFFC4 (P3.8=MRST, P3.9=MTSR, P3.13=SCLK)
BIT_DP3 = 0xE3       # 0xFFC6
BIT_P4 = 0xE4        # 0xFFC8 (P4.7 = ST95080 CS#)
BIT_DP4 = 0xE5       # 0xFFCA

# Word GPR short reg encodings (0xF0 + n)
R0, R1, R2, R3, R4, R5 = 0, 1, 2, 3, 4, 5

# Byte GPR indices (4-bit Rb index and 8-bit short reg = 0xF0 + rb)
RL0, RH0 = 0, 1
RL1, RH1 = 2, 3
RL2, RH2 = 4, 5
RL3, RH3 = 6, 7
RL4, RH4 = 8, 9
RL5, RH5 = 10, 11

# Condition codes for JMPR (high nibble of opcode byte)
CC_UC = 0x0
CC_Z = 0x2
CC_NZ = 0x3

# ME7.3.1 External Bus & SSC configuration values
ME731_SYSCON = 0xE204   # ROMEN=0, XPEN=1, BYTDIS=1, segmented
ME731_BUSCON0 = 0x04AD  # 16-bit demux, 2 wait states, BUSACT0=1 (CS0# -> AM29F400BB)
ME731_ADDRSEL1 = 0x3803
ME731_BUSCON1 = 0x040D
ME731_ADDRSEL2 = 0x2008
ME731_BUSCON2 = 0x04AD
ME731_SSCBR = 0x000B    # ~800 kHz SPI clock at 20 MHz CPU
ME731_SSCCON = 0xC037   # SSCEN=1, SSCMS=1 (Master), SSCPH=1, SSCHB=1 (MSB), 8-bit


@dataclass(frozen=True, slots=True)
class AsmLine:
    addr: int
    raw: bytes
    mnemonic: str


class C167MiniAsm:
    """Two-pass mini-assembler for the verified Infineon C167CR instruction subset."""

    def __init__(self, origin: int) -> None:
        if origin % 2 != 0:
            raise ValueError(f"C167 origin must be even, got 0x{origin:X}")
        self.origin = origin
        self._ops: list[tuple[str, tuple, str]] = []
        self._labels: dict[str, int] = {}

    def label(self, name: str) -> None:
        if name in self._labels:
            raise ValueError(f"Duplicate label: {name}")
        self._ops.append(("LABEL", (name,), f"{name}:"))

    def emit(self, kind: str, *args: object, text: str = "") -> None:
        self._ops.append((kind, args, text))

    # --- Verified C166/C167 instruction emitters ---

    def nop(self) -> None:
        self.emit("RAW", b"\xCC\x00", text="NOP")

    def ret(self) -> None:
        self.emit("RAW", b"\xCB\x00", text="RET")

    def diswdt(self) -> None:
        self.emit("RAW", b"\xA5\x5A\xA5\xA5", text="DISWDT")

    def einit(self) -> None:
        self.emit("RAW", b"\xB5\x4A\xB5\xB5", text="EINIT")

    def srvwdt(self) -> None:
        self.emit("RAW", b"\xA7\x58\xA7\xA7", text="SRVWDT")

    def srst(self) -> None:
        self.emit("RAW", b"\xB7\x48\xB7\xB7", text="SRST")

    def extr(self, count: int) -> None:
        if not 1 <= count <= 4:
            raise ValueError("EXTR count must be 1..4")
        # D1 :10##-0 where ## = count - 1
        b1 = 0x80 | ((count - 1) << 4)
        self.emit("RAW", bytes([0xD1, b1]), text=f"EXTR #{count}")

    def exts_rw(self, rw: int, count: int = 1) -> None:
        if not (0 <= rw <= 15 and 1 <= count <= 4):
            raise ValueError("Invalid EXTS Rw operands")
        # DC :00##-m where ## = count - 1
        b1 = ((count - 1) << 4) | rw
        self.emit("RAW", bytes([0xDC, b1]), text=f"EXTS R{rw}, #{count}")

    def bclr(self, bitoff: int, bitpos: int, name: str = "") -> None:
        if not (0 <= bitoff <= 0xFF and 0 <= bitpos <= 15):
            raise ValueError("Invalid BCLR operands")
        self.emit("RAW", bytes([(bitpos << 4) | 0x0E, bitoff]), text=f"BCLR {name or f'0x{bitoff:02X}.{bitpos}'}")

    def bset(self, bitoff: int, bitpos: int, name: str = "") -> None:
        if not (0 <= bitoff <= 0xFF and 0 <= bitpos <= 15):
            raise ValueError("Invalid BSET operands")
        self.emit("RAW", bytes([(bitpos << 4) | 0x0F, bitoff]), text=f"BSET {name or f'0x{bitoff:02X}.{bitpos}'}")

    def mov_reg_imm16(self, reg8: int, imm16: int, name: str = "") -> None:
        # E6 RR lo hi
        self.emit(
            "RAW",
            bytes([0xE6, reg8 & 0xFF, imm16 & 0xFF, (imm16 >> 8) & 0xFF]),
            text=f"MOV {name or f'reg(0x{reg8:02X})'}, #0x{imm16:04X}",
        )

    def mov_rw_imm16(self, rw: int, imm16: int) -> None:
        self.mov_reg_imm16(0xF0 + rw, imm16, name=f"R{rw}")

    def mov_rw_mem(self, rw: int, mem16: int, name: str = "") -> None:
        # F2 RR lo hi
        self.emit(
            "RAW",
            bytes([0xF2, 0xF0 + rw, mem16 & 0xFF, (mem16 >> 8) & 0xFF]),
            text=f"MOV R{rw}, {name or f'0x{mem16:04X}'}",
        )

    def movb_rb_imm8(self, rb: int, imm8: int) -> None:
        # E7 RR ## 00
        self.emit(
            "RAW",
            bytes([0xE7, 0xF0 + rb, imm8 & 0xFF, 0x00]),
            text=f"MOVB rb({rb}), #0x{imm8:02X}",
        )

    def movb_rb_rb(self, dst_rb: int, src_rb: int) -> None:
        # F1 nm
        self.emit("RAW", bytes([0xF1, (dst_rb << 4) | src_rb]), text=f"MOVB rb({dst_rb}), rb({src_rb})")

    def movb_rb_mem(self, rb: int, mem16: int, name: str = "") -> None:
        # F3 RR lo hi
        self.emit(
            "RAW",
            bytes([0xF3, 0xF0 + rb, mem16 & 0xFF, (mem16 >> 8) & 0xFF]),
            text=f"MOVB rb({rb}), {name or f'0x{mem16:04X}'}",
        )

    def movb_ind_rw_mem(self, rw: int, mem16: int, name: str = "") -> None:
        # A4 0n lo hi  ([Rw_n] <- mem)
        self.emit(
            "RAW",
            bytes([0xA4, rw & 0x0F, mem16 & 0xFF, (mem16 >> 8) & 0xFF]),
            text=f"MOVB [R{rw}], {name or f'0x{mem16:04X}'}",
        )

    def movb_rb_ind_rw(self, rb: int, rw: int) -> None:
        # A9 nm  (Rb_n <- [Rw_m])
        self.emit("RAW", bytes([0xA9, (rb << 4) | rw]), text=f"MOVB rb({rb}), [R{rw}]")

    def movbz_mem_rb(self, mem16: int, rb: int, name: str = "") -> None:
        # C5 RR lo hi  (word mem <- 0x00 || Rb)
        self.emit(
            "RAW",
            bytes([0xC5, 0xF0 + rb, mem16 & 0xFF, (mem16 >> 8) & 0xFF]),
            text=f"MOVBZ {name or f'0x{mem16:04X}'}, rb({rb})",
        )

    def add_rw_imm3(self, rw: int, imm3: int) -> None:
        if not (0 <= rw <= 15 and 0 <= imm3 <= 7):
            raise ValueError("Invalid ADD Rw, #data3")
        # 08 n:0###
        self.emit("RAW", bytes([0x08, (rw << 4) | imm3]), text=f"ADD R{rw}, #{imm3}")

    def addc_rw_imm3(self, rw: int, imm3: int) -> None:
        if not (0 <= rw <= 15 and 0 <= imm3 <= 7):
            raise ValueError("Invalid ADDC Rw, #data3")
        # 18 n:0###
        self.emit("RAW", bytes([0x18, (rw << 4) | imm3]), text=f"ADDC R{rw}, #{imm3}")

    def xorb_rb_rb(self, dst_rb: int, src_rb: int) -> None:
        # 51 nm
        self.emit("RAW", bytes([0x51, (dst_rb << 4) | src_rb]), text=f"XORB rb({dst_rb}), rb({src_rb})")

    def cmpb_rb_imm8(self, rb: int, imm8: int) -> None:
        # 47 RR ## 00
        self.emit(
            "RAW",
            bytes([0x47, 0xF0 + rb, imm8 & 0xFF, 0x00]),
            text=f"CMPB rb({rb}), #0x{imm8:02X}",
        )

    def cmpd1_rw_imm4(self, rw: int, imm4: int) -> None:
        if not (0 <= rw <= 15 and 0 <= imm4 <= 15):
            raise ValueError("Invalid CMPD1 Rw, #data4")
        # A0 #n
        self.emit("RAW", bytes([0xA0, (imm4 << 4) | rw]), text=f"CMPD1 R{rw}, #{imm4}")

    def jnb(self, bitoff: int, bitpos: int, target: str, name: str = "") -> None:
        # 9A QQ rr q0 (4 bytes)
        self.emit("JNB", bitoff, bitpos, target, text=f"JNB {name or f'0x{bitoff:02X}.{bitpos}'}, {target}")

    def jmpr(self, cc: int, target: str) -> None:
        # cD rr (2 bytes)
        self.emit("JMPR", cc, target, text=f"JMPR cc=0x{cc:X}, {target}")

    def callr(self, target: str) -> None:
        # BB rr (2 bytes)
        self.emit("CALLR", target, text=f"CALLR {target}")

    def assemble(self) -> tuple[bytes, list[AsmLine]]:
        # Pass 1: resolve label addresses
        pc = self.origin
        labels: dict[str, int] = {}
        for kind, args, _ in self._ops:
            if kind == "LABEL":
                labels[args[0]] = pc
            elif kind == "RAW":
                raw = args[0]
                assert len(raw) in (2, 4), f"Invalid C167 instruction size: {len(raw)}"
                pc += len(raw)
            elif kind == "JNB":
                pc += 4
            elif kind in ("JMPR", "CALLR"):
                pc += 2
            else:
                raise ValueError(f"Unknown op kind: {kind}")

        # Pass 2: emit bytes with strict relative offset checks
        pc = self.origin
        out = bytearray()
        listing: list[AsmLine] = []
        for kind, args, text in self._ops:
            if kind == "LABEL":
                continue
            if kind == "RAW":
                raw = args[0]
            elif kind == "JNB":
                bitoff, bitpos, target = args
                next_pc = pc + 4
                rel_bytes = labels[target] - next_pc
                if rel_bytes % 2 != 0:
                    raise ValueError(f"Unaligned JNB target {target}")
                rel_words = rel_bytes // 2
                if not -128 <= rel_words <= 127:
                    raise ValueError(f"JNB {target} out of range: {rel_words} words")
                raw = bytes([0x9A, bitoff & 0xFF, rel_words & 0xFF, (bitpos << 4) & 0xF0])
            elif kind == "JMPR":
                cc, target = args
                next_pc = pc + 2
                rel_bytes = labels[target] - next_pc
                if rel_bytes % 2 != 0:
                    raise ValueError(f"Unaligned JMPR target {target}")
                rel_words = rel_bytes // 2
                if not -128 <= rel_words <= 127:
                    raise ValueError(f"JMPR {target} out of range: {rel_words} words")
                raw = bytes([((cc & 0x0F) << 4) | 0x0D, rel_words & 0xFF])
            elif kind == "CALLR":
                (target,) = args
                next_pc = pc + 2
                rel_bytes = labels[target] - next_pc
                if rel_bytes % 2 != 0:
                    raise ValueError(f"Unaligned CALLR target {target}")
                rel_words = rel_bytes // 2
                if not -128 <= rel_words <= 127:
                    raise ValueError(f"CALLR {target} out of range: {rel_words} words")
                raw = bytes([0xBB, rel_words & 0xFF])
            else:
                raise ValueError(f"Unknown op kind: {kind}")

            listing.append(AsmLine(addr=pc, raw=raw, mnemonic=text))
            out.extend(raw)
            pc += len(raw)

        return bytes(out), listing


def build_stage2_ro_agent() -> tuple[bytes, list[AsmLine]]:
    """Build the clean-room, strictly READ-ONLY Stage 2 C167CR agent (loaded at 0xFA60)."""
    a = C167MiniAsm(origin=STAGE2_ORG)

    # 1. Disable WDT, set known stack pointer, and configure ME7.3.1 EBC BEFORE EINIT
    a.diswdt()
    a.mov_reg_imm16(SFR_SP, 0xFC00, "SP")
    a.mov_reg_imm16(SFR_SYSCON, ME731_SYSCON, "SYSCON")
    a.mov_reg_imm16(SFR_BUSCON0, ME731_BUSCON0, "BUSCON0")
    a.mov_reg_imm16(SFR_ADDRSEL1, ME731_ADDRSEL1, "ADDRSEL1")
    a.mov_reg_imm16(SFR_BUSCON1, ME731_BUSCON1, "BUSCON1")
    a.mov_reg_imm16(SFR_ADDRSEL2, ME731_ADDRSEL2, "ADDRSEL2")
    a.mov_reg_imm16(SFR_BUSCON2, ME731_BUSCON2, "BUSCON2")
    a.mov_reg_imm16(SFR_ADDRSEL3, 0x0000, "ADDRSEL3")
    a.mov_reg_imm16(SFR_ADDRSEL4, 0x0000, "ADDRSEL4")
    a.einit()  # Releases #RSTOUT so AM29F400BB & ST95080 exit reset

    # 2. Configure ST95080 CS# (P4.7 = HIGH output) and C167 SSC SPI Master
    a.bset(BIT_P4, 7, "P4.7")
    a.bset(BIT_DP4, 7, "DP4.7")
    a.extr(1)
    a.mov_reg_imm16(ESFR_SSCBR, ME731_SSCBR, "SSCBR")
    a.mov_reg_imm16(SFR_SSCCON, ME731_SSCCON, "SSCCON")
    a.bset(BIT_P3, 8, "P3.8")
    a.bset(BIT_P3, 9, "P3.9")
    a.bset(BIT_P3, 13, "P3.13")
    a.bclr(BIT_DP3, 8, "DP3.8")   # MRST = input
    a.bset(BIT_DP3, 9, "DP3.9")   # MTSR = output
    a.bset(BIT_DP3, 13, "DP3.13") # SCLK = output

    # 3. Clear UART flags and send Ready Banner: 'O' '7' IDCHIP_LO IDCHIP_HI
    a.bclr(BIT_S0RIC, 7, "S0RIC.7")
    a.bclr(BIT_S0TIC, 7, "S0TIC.7")
    a.movb_rb_imm8(RL0, AGENT_MAGIC[0])
    a.callr("putc")
    a.movb_rb_imm8(RL0, AGENT_MAGIC[1])
    a.callr("putc")
    a.mov_rw_mem(R4, MEM_IDCHIP, "IDCHIP")
    a.movb_rb_rb(RL0, RL4)
    a.callr("putc")
    a.movb_rb_rb(RL0, RH4)
    a.callr("putc")

    # 4. Main Command Loop
    a.label("cmd_loop")
    a.callr("getc")
    a.movb_rb_rb(RL4, RL0)

    # 'P' (0x50): Ping -> 'O' '7'
    a.cmpb_rb_imm8(RL4, CMD_PING)
    a.jmpr(CC_NZ, "chk_read_mem")
    a.movb_rb_imm8(RL0, AGENT_MAGIC[0])
    a.callr("putc")
    a.movb_rb_imm8(RL0, AGENT_MAGIC[1])
    a.callr("putc")
    a.jmpr(CC_UC, "cmd_loop")

    # 'R' (0x52): Read 24-bit memory block (AM29F400BB Flash @ 0x800000..0x87FFFF)
    a.label("chk_read_mem")
    a.cmpb_rb_imm8(RL4, CMD_READ_MEM)
    a.jmpr(CC_NZ, "chk_read_ee")
    a.callr("getc")
    a.movb_rb_rb(RL1, RL0)
    a.callr("getc")
    a.movb_rb_rb(RH1, RL0)
    a.callr("getc")
    a.movb_rb_rb(RL2, RL0)
    a.movb_rb_imm8(RH2, 0x00)
    a.callr("getc")
    a.movb_rb_rb(RL3, RL0)
    a.callr("getc")
    a.movb_rb_rb(RH3, RL0)
    a.movb_rb_imm8(RL5, 0x00)
    a.label("mem_loop")
    a.exts_rw(R2, 1)
    a.movb_rb_ind_rw(RL0, R1)
    a.xorb_rb_rb(RL5, RL0)
    a.callr("putc")
    a.add_rw_imm3(R1, 1)
    a.addc_rw_imm3(R2, 0)
    a.cmpd1_rw_imm4(R3, 1)
    a.jmpr(CC_NZ, "mem_loop")
    a.jmpr(CC_UC, "send_cs_end")

    # 'E' (0x45): Read ST95080 SPI EEPROM block (CS = P4.7, 16-bit address)
    a.label("chk_read_ee")
    a.cmpb_rb_imm8(RL4, CMD_READ_EEPROM)
    a.jmpr(CC_NZ, "chk_ee_sr")
    a.callr("getc")
    a.movb_rb_rb(RL1, RL0)
    a.callr("getc")
    a.movb_rb_rb(RH1, RL0)
    a.callr("getc")
    a.movb_rb_rb(RL3, RL0)
    a.callr("getc")
    a.movb_rb_rb(RH3, RL0)
    a.movb_rb_imm8(RL5, 0x00)
    a.bclr(BIT_P4, 7, "P4.7")       # CS# LOW
    a.movb_rb_imm8(RL0, 0x03)       # ST95080 READ opcode (read-only)
    a.callr("spi_xfer")
    a.movb_rb_rb(RL0, RH1)          # 16-bit EEPROM addr MSB
    a.callr("spi_xfer")
    a.movb_rb_rb(RL0, RL1)          # 16-bit EEPROM addr LSB
    a.callr("spi_xfer")
    a.label("ee_loop")
    a.movb_rb_imm8(RL0, 0x00)
    a.callr("spi_xfer")
    a.xorb_rb_rb(RL5, RL0)
    a.callr("putc")
    a.cmpd1_rw_imm4(R3, 1)
    a.jmpr(CC_NZ, "ee_loop")
    a.bset(BIT_P4, 7, "P4.7")       # CS# HIGH
    a.label("send_cs_end")
    a.movb_rb_rb(RL0, RL5)
    a.callr("putc")
    a.movb_rb_imm8(RL0, AGENT_TRAILER)
    a.callr("putc")
    a.jmpr(CC_UC, "cmd_loop")

    # 'S' (0x53): Read ST95080 SPI Status Register (RDSR = 0x05)
    a.label("chk_ee_sr")
    a.cmpb_rb_imm8(RL4, CMD_READ_EE_SR)
    a.jmpr(CC_NZ, "chk_reset")
    a.bclr(BIT_P4, 7, "P4.7")
    a.movb_rb_imm8(RL0, 0x05)       # ST95080 RDSR opcode
    a.callr("spi_xfer")
    a.movb_rb_imm8(RL0, 0x00)
    a.callr("spi_xfer")
    a.bset(BIT_P4, 7, "P4.7")
    a.callr("putc")
    a.movb_rb_imm8(RL0, AGENT_TRAILER)
    a.callr("putc")
    a.jmpr(CC_UC, "cmd_loop")

    # 'X' (0x58): Clean software reset
    a.label("chk_reset")
    a.cmpb_rb_imm8(RL4, CMD_RESET)
    a.jmpr(CC_NZ, "cmd_unknown")
    a.movb_rb_imm8(RL0, AGENT_TRAILER)
    a.callr("putc")
    a.srst()

    a.label("cmd_unknown")
    a.movb_rb_imm8(RL0, AGENT_NACK)
    a.callr("putc")
    a.jmpr(CC_UC, "cmd_loop")

    # --- Subroutines (placed at end; all CALLR displacements checked in pass 2) ---
    a.label("putc")
    a.bclr(BIT_S0RIC, 7, "S0RIC.7")
    a.bclr(BIT_S0TIC, 7, "S0TIC.7")
    a.movbz_mem_rb(MEM_S0TBUF, RL0, "S0TBUF")
    a.label("putc_wait")
    a.jnb(BIT_S0RIC, 7, "putc_wait", "S0RIC.7")  # wait for K-Line echo
    a.bclr(BIT_S0RIC, 7, "S0RIC.7")
    a.bclr(BIT_S0TIC, 7, "S0TIC.7")
    a.ret()

    a.label("getc")
    a.srvwdt()
    a.jnb(BIT_S0RIC, 7, "getc", "S0RIC.7")
    a.bclr(BIT_S0RIC, 7, "S0RIC.7")
    a.movb_rb_mem(RL0, MEM_S0RBUF, "S0RBUF")
    a.ret()

    a.label("spi_xfer")
    a.bclr(BIT_SSCRIC, 7, "SSCRIC.7")
    a.movbz_mem_rb(MEM_SSCTB, RL0, "SSCTB")
    a.label("spi_wait")
    a.jnb(BIT_SSCRIC, 7, "spi_wait", "SSCRIC.7")
    a.bclr(BIT_SSCRIC, 7, "SSCRIC.7")
    a.movb_rb_mem(RL0, MEM_SSCRB, "SSCRB")
    a.ret()

    return a.assemble()


def build_stage1_loader(stage2_len: int) -> tuple[bytes, list[AsmLine]]:
    """Build the exact 32-byte primary C167 BSL loader (0xFA40..0xFA5F -> falls into 0xFA60)."""
    if not 2 <= stage2_len <= 0x0180:
        raise ValueError(f"Stage 2 length {stage2_len} out of safe internal-RAM range (0xFA60..0xFBE0)")
    a = C167MiniAsm(origin=STAGE1_ORG)
    a.mov_rw_imm16(R0, STAGE2_ORG)
    a.mov_rw_imm16(R1, stage2_len)
    a.bclr(BIT_S0RIC, 7, "S0RIC.7")
    a.label("wait_rx")
    a.jnb(BIT_S0RIC, 7, "wait_rx", "S0RIC.7")
    a.bclr(BIT_S0RIC, 7, "S0RIC.7")
    a.movb_ind_rw_mem(R0, MEM_S0RBUF, "S0RBUF")
    a.add_rw_imm3(R0, 1)
    a.cmpd1_rw_imm4(R1, 1)
    a.jmpr(CC_NZ, "wait_rx")
    # Pad with NOPs to exact 32 bytes so execution falls straight into 0xFA60
    a.nop()
    a.nop()
    a.nop()
    code, listing = a.assemble()
    if len(code) != 32:
        raise AssertionError(f"Stage 1 BSL loader must be exactly 32 bytes, got {len(code)}")
    return code, listing


STAGE2_RO_AGENT, STAGE2_LISTING = build_stage2_ro_agent()
STAGE1_LOADER, STAGE1_LISTING = build_stage1_loader(len(STAGE2_RO_AGENT))
