"""Unit tests for Bosch ME7.3.1 ST95080 EEPROM inspection, diff, and Alfa Virginizer."""

from __future__ import annotations

from pathlib import Path

import pytest

from openme731.cli import main
from openme731.eeprom import (
    ALFA_VIRGIN_BYTE,
    EEPROM_95080_SIZE,
    compute_me731_page_checksum,
    diff_eeprom,
    inspect_eeprom,
    virginize_me731_eeprom,
)

# Real Alfa Romeo ME7.3.1 ST95080 pages 0x00..0x0D (0261207811-1037367622) from Alfa_Romeo_ME7.3.1_virgin2.pdf
REAL_ALFA_PAGES_00_0D = bytes.fromhex(
    "01 01 63 D9 0B 00 B8 00 62 02 60 00 00 00 3B FD"  # Page 00
    "FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF"  # Page 01 (blank)
    "FF FF A5 FF FF FF FF FF FF FF FF FF FF FF 7B EA"  # Page 02
    "03 02 5C 02 BC 01 07 00 20 04 83 0D 07 00 1B FE"  # Page 03
    "00 00 AC 0D 4B 0E 00 00 00 00 00 00 00 00 EA FE"  # Page 04
    "FF FF 78 66 7D 64 00 00 25 FF FF FF FF FF 14 05"  # Page 05 (Immo / Virgin)
    "FF FF 78 66 7D 64 00 00 25 FF FF FF FF FF 14 05"  # Page 06 (Immo / Virgin mirror)
    "01 01 20 20 20 20 20 20 20 20 20 20 00 00 B7 FE"  # Page 07
    "00 00 20 03 11 03 00 00 00 00 00 00 00 00 C1 FF"  # Page 08
    "00 00 30 32 36 31 32 30 37 38 31 31 20 00 DB FD"  # Page 09 (Bosch HW 0261207811)
    "00 00 30 32 36 31 32 30 37 38 31 31 20 00 DB FD"  # Page 10 (Bosch HW mirror)
    "00 00 31 30 33 37 33 36 37 36 32 32 20 00 D0 FD"  # Page 11 (Bosch SW 1037367622)
    "35 35 31 38 34 37 30 37 20 20 20 00 00 00 EF FD"  # Page 12 (Alfa drawing 55184707)
    "20 20 20 20 20 20 7C 86 2F 01 07 00 01 02 F7 FD"  # Page 13 (ISO code 7C862F0107)
)


def _make_real_alfa_95080() -> bytes:
    buf = bytearray(b"\xFF" * EEPROM_95080_SIZE)
    buf[: len(REAL_ALFA_PAGES_00_0D)] = REAL_ALFA_PAGES_00_0D
    return bytes(buf)


def test_real_alfa_me731_checksums_and_identity() -> None:
    ori = _make_real_alfa_95080()
    insp = inspect_eeprom(ori)

    # Identity extracted cleanly from EEPROM
    assert insp.identity.bosch_hw == "0261207811"
    assert insp.identity.bosch_sw == "1037367622"
    assert insp.identity.alfa_drawing == "55184707"
    assert insp.identity.iso_code_hex == "7C862F0107"
    assert "paired" in insp.virgin_status

    # Every checksum-protected page in 0x00..0x0D (except special page 2) validates 100%
    for pg_idx in (0, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13):
        assert insp.pages[pg_idx].cs_valid is True, f"Page {pg_idx} checksum should be valid"
    assert insp.pages[5].cs_rule == "immo_0DF1"
    assert insp.pages[10].cs_rule == "mirror_p9"


def test_virginize_matches_real_alfa_me731_vector() -> None:
    ori = _make_real_alfa_95080()
    res = virginize_me731_eeprom(ori)

    assert res.old_bytes == (0x25, 0x25)
    assert res.new_bytes == (0xDA, 0xDA)
    assert res.old_checksums == (0x0514, 0x0514)
    assert res.new_checksums == (0x045F, 0x045F)
    assert res.data[0x005E:0x0060] == bytes([0x5F, 0x04])
    assert res.data[0x006E:0x0070] == bytes([0x5F, 0x04])

    insp_after = inspect_eeprom(res.data)
    assert "virgin" in insp_after.virgin_status
    assert insp_after.pages[5].cs_valid is True
    assert insp_after.pages[6].cs_valid is True
    assert compute_me731_page_checksum(res.data[0x50:0x5E], 5) == 0x045F

    diffs = diff_eeprom(ori, res.data)
    assert [d[0] for d in diffs] == [0x0058, 0x005E, 0x005F, 0x0068, 0x006E, 0x006F]


def test_virginize_rejects_already_virgin_or_mismatched_or_wrong_size() -> None:
    already = virginize_me731_eeprom(_make_real_alfa_95080()).data
    assert already[0x0058] == ALFA_VIRGIN_BYTE
    with pytest.raises(ValueError, match="al virgin"):
        virginize_me731_eeprom(already)

    mismatched = bytearray(_make_real_alfa_95080())
    mismatched[0x0068] = 0x99
    with pytest.raises(ValueError, match="komen niet overeen"):
        virginize_me731_eeprom(bytes(mismatched))

    with pytest.raises(ValueError, match="1024"):
        virginize_me731_eeprom(b"\x00" * 512)


def test_cli_eeprom_roundtrip_and_inplace_guard(tmp_path: Path) -> None:
    ori_path = tmp_path / "ori.bin"
    vir_path = tmp_path / "virgin.bin"
    ori_path.write_bytes(_make_real_alfa_95080())

    assert main(["eeprom-inspect", str(ori_path), "--non-blank"]) == 0
    assert main(["eeprom-virginize", str(ori_path), "--out", str(ori_path)]) == 2
    assert main(["eeprom-virginize", str(ori_path), "--out", str(vir_path)]) == 0
    assert main(["eeprom-diff", str(ori_path), str(vir_path)]) == 0
