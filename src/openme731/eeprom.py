"""Bosch ME7.3.1 ST95080 (1 KB) / ST95040 (512 B) EEPROM inspector, diff tool, and Alfa Virginizer.

Hardware-verified Alfa Romeo ME7.3.1 ST95080 layout (confirmed against real dump 0261207811-1037367622):
  - 1024 bytes = 64 x 16-byte pages (`0x0000`..`0x03F0`), each 14 data bytes + 2-byte LE checksum.
  - Standard pages (`0x00`, `0x03`, `0x04`, `0x07`..`0x0D`):
      `checksum = (0x10000 - sum(page[0:14]) - primary_page_index) & 0xFFFF`
      (mirrored backup pages like `0x0A` use their primary page index `9`).
  - Alfa CODE 2 Immo / Virgin pages 5 (`0x0050`) and 6 (`0x0060`):
      * Offset `0x0058` and `0x0068`: virgin/immo state byte (`0x25` paired -> `0xDA` virgin).
      * Offset `0x005E` and `0x006E`: row checksum = `(0x0DF1 - sum(page[0:14])) & 0xFFFF`.
  - Embedded ECU identity strings (in ST95080):
      * `0x0092..0x009B` (mirrored `0x00A2..0x00AB`): Bosch HW number (10 ASCII chars)
      * `0x00B2..0x00BB`: Bosch SW number (10 ASCII chars)
      * `0x00C0..0x00C7`: Alfa/Fiat drawing number (8 ASCII chars)
      * `0x00D6..0x00DA`: Alfa ISO code (5 bytes, matches KWP2000 `1A 97`)
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

from openme731.kwp2000 import bytes_to_clean_ascii

EEPROM_95080_SIZE = 1024
EEPROM_95040_SIZE = 512
PAGE_SIZE = 16

ALFA_VIRGIN_OFFSETS: tuple[int, int] = (0x0058, 0x0068)
ALFA_VIRGIN_CS_OFFSETS: tuple[int, int] = (0x005E, 0x006E)
ALFA_IMMO_ROW_CONSTANT = 0x0DF1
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
    expected_cs: int
    cs_valid: bool
    cs_rule: str
    is_blank: bool


@dataclass(frozen=True, slots=True)
class EepromIdentity:
    bosch_hw: str | None
    bosch_sw: str | None
    alfa_drawing: str | None
    iso_code_hex: str | None


@dataclass(frozen=True, slots=True)
class EepromInspection:
    size: int
    chip_guess: str
    sha256: str
    pages: list[EepromPageInfo]
    identity: EepromIdentity
    virgin_bytes: tuple[int, int] | None
    virgin_status: str
    valid_cs_pages: int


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


def compute_me731_page_checksum(page14: bytes, page_index: int) -> int:
    """Compute hardware-verified Alfa ME7.3.1 row checksum for a 14-byte page payload."""
    if len(page14) != 14:
        raise ValueError(f"Expected 14 data bytes, got {len(page14)}")
    s14 = sum(page14)
    if page_index in (5, 6):
        return (ALFA_IMMO_ROW_CONSTANT - s14) & 0xFFFF
    return (0x10000 - s14 - page_index) & 0xFFFF


def extract_eeprom_identity(data: bytes) -> EepromIdentity:
    """Extract Bosch HW/SW, Alfa drawing number, and ISO code from an Alfa ME7.3.1 ST95080 dump."""
    if len(data) < 0xE0:
        return EepromIdentity(None, None, None, None)
    hw = bytes_to_clean_ascii(data[0x92:0x9C])
    sw = bytes_to_clean_ascii(data[0xB2:0xBC])
    drawing = bytes_to_clean_ascii(data[0xC0:0xCB])
    iso_raw = data[0xD6:0xDB]
    iso_hex = iso_raw.hex().upper() if any(b not in (0x00, 0xFF) for b in iso_raw) else None
    return EepromIdentity(
        bosch_hw=hw.strip() if hw else None,
        bosch_sw=sw.strip() if sw else None,
        alfa_drawing=drawing.strip() if drawing else None,
        iso_code_hex=iso_hex,
    )


def inspect_eeprom(data: bytes) -> EepromInspection:
    """Parse all 16-byte pages, verify ME7.3.1 checksums, decode identity, and report virgin status."""
    chip = _validate_size(data)
    sha = hashlib.sha256(data).hexdigest()
    pages: list[EepromPageInfo] = []
    valid_count = 0

    for idx in range(len(data) // PAGE_SIZE):
        off = idx * PAGE_SIZE
        page = data[off : off + PAGE_SIZE]
        sum14 = sum(page[:14])
        stored_cs = struct.unpack_from("<H", page, 14)[0]
        inferred_c = (stored_cs + sum14) & 0xFFFF
        is_blank = page == b"\xFF" * PAGE_SIZE or page == b"\x00" * PAGE_SIZE

        if idx in (5, 6):
            expected = (ALFA_IMMO_ROW_CONSTANT - sum14) & 0xFFFF
            cs_valid = stored_cs == expected
            rule = "immo_0DF1"
        else:
            expected = (0x10000 - sum14 - idx) & 0xFFFF
            if stored_cs == expected:
                cs_valid = True
                rule = "me731_idx"
            elif idx > 0 and page[:14] == data[(idx - 1) * PAGE_SIZE : (idx - 1) * PAGE_SIZE + 14]:
                # Mirrored backup page uses its primary page's index (e.g., page 10 mirrors page 9)
                mirror_expected = (0x10000 - sum14 - (idx - 1)) & 0xFFFF
                expected = mirror_expected
                cs_valid = stored_cs == mirror_expected
                rule = f"mirror_p{idx - 1}"
            else:
                cs_valid = False
                rule = "me731_idx"

        if cs_valid and not is_blank:
            valid_count += 1

        pages.append(
            EepromPageInfo(
                page_index=idx,
                offset=off,
                data=page,
                sum14=sum14,
                stored_cs=stored_cs,
                inferred_constant=inferred_c,
                expected_cs=expected,
                cs_valid=cs_valid,
                cs_rule=rule,
                is_blank=is_blank,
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
        identity=extract_eeprom_identity(data),
        virgin_bytes=virgin_bytes,
        virgin_status=virgin_status,
        valid_cs_pages=valid_count,
    )


def virginize_me731_eeprom(data: bytes, *, force: bool = False) -> VirginizeResult:
    """Create a virginized copy of an Alfa Romeo ME7.3.1 ST95080 (1024-byte) EEPROM dump.

    Flips the mirrored virgin bytes at `0x0058` and `0x0068` to their bitwise complement
    (`0x25 -> 0xDA`) and updates the 16-bit little-endian row checksums at `0x005E` and `0x006E`
    by subtracting the exact byte delta `(new_val - old_val)` (preserving `0x0DF1 - sum14`).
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
