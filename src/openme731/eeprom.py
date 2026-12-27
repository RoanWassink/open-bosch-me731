"""Bosch ME7.3.1 ST95080 (1 KB) / ST95040 (512 B) EEPROM inspector, diff tool, and Alfa Virginizer.

Alfa Romeo ME7.3.1 ST95080 layout (1024 bytes = 64 x 16-byte pages):
  - Each 16-byte page consists of 14 data bytes (`page[0:14]`) and a 2-byte little-endian
    checksum (`page[14:16]`), where `stored_cs == (C_page - sum(page[0:14])) & 0xFFFF`.
  - Pages 5 (`0x0050`) and 6 (`0x0060`) mirror the Alfa CODE 2 immobilizer pairing state:
      * Offset `0x0058` (page 5, byte 8) and `0x0068` (page 6, byte 8): virgin/immo state byte
        (paired: `0x25` -> virgin: bitwise complement `0xDA`).
      * Offset `0x005E` and `0x006E`: 16-bit little-endian row checksums.
  - Because `stored_cs = (C - sum14) & 0xFFFF`, modifying a single byte by `delta = new - old`
    updates the row checksum via `new_cs = (old_cs - delta) & 0xFFFF` independently of `C`!
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

EEPROM_95080_SIZE = 1024
EEPROM_95040_SIZE = 512
PAGE_SIZE = 16

ALFA_VIRGIN_OFFSETS: tuple[int, int] = (0x0058, 0x0068)
ALFA_VIRGIN_CS_OFFSETS: tuple[int, int] = (0x005E, 0x006E)
ALFA_PAIRED_BYTE = 0x25
ALFA_VIRGIN_BYTE = 0xDA


@dataclass(frozen=True, slots=True)
class EepromPageInfo:
    page_index: int
    offset: int
    data: bytes
    sum14: int
    stored_cs: int
    inferred_constant: int
    std_me7_expected_cs: int
    std_me7_cs_match: bool
    is_blank: bool


@dataclass(frozen=True, slots=True)
class EepromInspection:
    size: int
    chip_guess: str
    sha256: str
    pages: list[EepromPageInfo]
    virgin_bytes: tuple[int, int] | None
    virgin_status: str
    std_me7_valid_pages: int


@dataclass(frozen=True, slots=True)
class VirginizeResult:
    data: bytes
    old_bytes: tuple[int, int]
    new_bytes: tuple[int, int]
    old_checksums: tuple[int, int]
    new_checksums: tuple[int, int]
    sha256_in: str
    sha256_out: str


def _validate_size(data: bytes) -> str:
    if len(data) == EEPROM_95080_SIZE:
        return "ST95080 (1024 B, Alfa ME7.3.1)"
    if len(data) == EEPROM_95040_SIZE:
        return "ST95040 (512 B, VAG ME7.x)"
    raise ValueError(
        f"Ongeldige EEPROM-grootte: {len(data)} bytes "
        f"(verwacht {EEPROM_95080_SIZE} voor ME7.3.1 ST95080 of {EEPROM_95040_SIZE} voor ST95040)."
    )


def inspect_eeprom(data: bytes) -> EepromInspection:
    """Parse all 16-byte pages, checksum constants, and Alfa ME7.3.1 virgin status."""
    chip = _validate_size(data)
    sha = hashlib.sha256(data).hexdigest()
    pages: list[EepromPageInfo] = []
    std_valid = 0

    for idx in range(len(data) // PAGE_SIZE):
        off = idx * PAGE_SIZE
        page = data[off : off + PAGE_SIZE]
        sum14 = sum(page[:14])
        stored_cs = struct.unpack_from("<H", page, 14)[0]
        inferred_c = (stored_cs + sum14) & 0xFFFF
        # Standard Bosch ME7 95040/95080 convention (for reference alongside inferred_c)
        std_expected = (0xFFFF - sum14 - idx) & 0xFFFF
        std_match = stored_cs == std_expected
        if std_match:
            std_valid += 1
        pages.append(
            EepromPageInfo(
                page_index=idx,
                offset=off,
                data=page,
                sum14=sum14,
                stored_cs=stored_cs,
                inferred_constant=inferred_c,
                std_me7_expected_cs=std_expected,
                std_me7_cs_match=std_match,
                is_blank=(page == b"\xFF" * PAGE_SIZE or page == b"\x00" * PAGE_SIZE),
            )
        )

    virgin_bytes: tuple[int, int] | None = None
    virgin_status = "unknown"
    if len(data) == EEPROM_95080_SIZE:
        b5 = data[ALFA_VIRGIN_OFFSETS[0]]
        b6 = data[ALFA_VIRGIN_OFFSETS[1]]
        virgin_bytes = (b5, b6)
        if b5 == ALFA_VIRGIN_BYTE and b6 == ALFA_VIRGIN_BYTE:
            virgin_status = "virgin (0xDA / 0xDA — klaar om automatisch Alfa CODE 2 in te leren)"
        elif b5 == ALFA_PAIRED_BYTE and b6 == ALFA_PAIRED_BYTE:
            virgin_status = "paired (0x25 / 0x25 — gekoppeld aan een auto)"
        elif b5 == b6:
            virgin_status = f"paired_or_custom (0x{b5:02X} / 0x{b6:02X}, complement=0x{(~b5) & 0xFF:02X})"
        else:
            virgin_status = f"mismatch (0x0058=0x{b5:02X}, 0x0068=0x{b6:02X} — controleer dump!)"

    return EepromInspection(
        size=len(data),
        chip_guess=chip,
        sha256=sha,
        pages=pages,
        virgin_bytes=virgin_bytes,
        virgin_status=virgin_status,
        std_me7_valid_pages=std_valid,
    )


def virginize_me731_eeprom(data: bytes, *, force: bool = False) -> VirginizeResult:
    """Create a virginized copy of an Alfa Romeo ME7.3.1 ST95080 (1024-byte) EEPROM dump.

    Flips the mirrored virgin bytes at `0x0058` and `0x0068` to their bitwise complement
    (`0x25 -> 0xDA`) and updates the 16-bit little-endian row checksums at `0x005E` and `0x006E`
    by subtracting the exact byte delta `(new_val - old_val)`.
    """
    if len(data) != EEPROM_95080_SIZE:
        raise ValueError(
            f"Virginize vereist een volledige ST95080 dump van exact {EEPROM_95080_SIZE} bytes (gekregen: {len(data)})."
        )

    b5 = data[ALFA_VIRGIN_OFFSETS[0]]
    b6 = data[ALFA_VIRGIN_OFFSETS[1]]
    if b5 != b6 and not force:
        raise ValueError(
            f"Spiegelbytes op 0x0058 (0x{b5:02X}) en 0x0068 (0x{b6:02X}) komen niet overeen. "
            "Gebruik alleen een schone boot-mode 95080 dump (of geef --force na handmatige inspectie)."
        )
    if b5 == ALFA_VIRGIN_BYTE and b6 == ALFA_VIRGIN_BYTE and not force:
        raise ValueError("Deze EEPROM is al virgin (0x0058=0xDA en 0x0068=0xDA).")
    if (b5 != ALFA_PAIRED_BYTE or b6 != ALFA_PAIRED_BYTE) and not force:
        raise ValueError(
            f"Onverwachte uitgangswaarde op 0x0058/0x0068: 0x{b5:02X}/0x{b6:02X} (standaard gekoppeld is 0x25). "
            "Controleer eerst met `openme731 eeprom-inspect`, of gebruik --force om het bit-complement toe te passen."
        )

    out = bytearray(data)
    new_b5 = (~b5) & 0xFF
    new_b6 = (~b6) & 0xFF

    old_cs5 = struct.unpack_from("<H", out, ALFA_VIRGIN_CS_OFFSETS[0])[0]
    old_cs6 = struct.unpack_from("<H", out, ALFA_VIRGIN_CS_OFFSETS[1])[0]

    new_cs5 = (old_cs5 - (new_b5 - b5)) & 0xFFFF
    new_cs6 = (old_cs6 - (new_b6 - b6)) & 0xFFFF

    out[ALFA_VIRGIN_OFFSETS[0]] = new_b5
    out[ALFA_VIRGIN_OFFSETS[1]] = new_b6
    struct.pack_into("<H", out, ALFA_VIRGIN_CS_OFFSETS[0], new_cs5)
    struct.pack_into("<H", out, ALFA_VIRGIN_CS_OFFSETS[1], new_cs6)

    result_bytes = bytes(out)
    return VirginizeResult(
        data=result_bytes,
        old_bytes=(b5, b6),
        new_bytes=(new_b5, new_b6),
        old_checksums=(old_cs5, old_cs6),
        new_checksums=(new_cs5, new_cs6),
        sha256_in=hashlib.sha256(data).hexdigest(),
        sha256_out=hashlib.sha256(result_bytes).hexdigest(),
    )


def diff_eeprom(a: bytes, b: bytes) -> list[tuple[int, int, int]]:
    """Return list of `(offset, byte_a, byte_b)` for all differing bytes between two EEPROM dumps."""
    if len(a) != len(b):
        raise ValueError(f"Bestanden hebben verschillende grootte: {len(a)} vs {len(b)} bytes.")
    return [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if x != y]
