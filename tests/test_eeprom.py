"""Unit tests for Bosch ME7.3.1 ST95080 EEPROM inspection, diff, and Alfa Virginizer."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from openme731.cli import main
from openme731.eeprom import (
    ALFA_PAIRED_BYTE,
    ALFA_VIRGIN_BYTE,
    EEPROM_95080_SIZE,
    diff_eeprom,
    inspect_eeprom,
    virginize_me731_eeprom,
)


def _make_sample_95080(paired_byte: int = ALFA_PAIRED_BYTE, cs_page56: int = 0x0514) -> bytes:
    """Build a synthetic 1024-byte ST95080 dump matching the documented Alfa ME7.3.1 virgin vector."""
    buf = bytearray(b"\xFF" * EEPROM_95080_SIZE)
    for page in range(EEPROM_95080_SIZE // 16):
        off = page * 16
        # Fill pages 0..15 with plausible non-FF data
        if page < 16:
            for j in range(14):
                buf[off + j] = (page * 7 + j) & 0xFF
            if page in (5, 6):
                buf[off + 8] = paired_byte
                struct.pack_into("<H", buf, off + 14, cs_page56)
            else:
                cs = (0xFFFF - sum(buf[off : off + 14]) - page) & 0xFFFF
                struct.pack_into("<H", buf, off + 14, cs)
    return bytes(buf)


def test_virginize_matches_documented_alfa_me731_vector() -> None:
    # Documented Alfa ME7.3.1 vector: 0x0058/0x0068 = 0x25 -> 0xDA, CS 0x0514 (14 05) -> 0x045F (5F 04)
    ori = _make_sample_95080(paired_byte=0x25, cs_page56=0x0514)
    insp_before = inspect_eeprom(ori)
    assert "paired" in insp_before.virgin_status
    c5_before = insp_before.pages[5].inferred_constant
    c6_before = insp_before.pages[6].inferred_constant

    res = virginize_me731_eeprom(ori)
    assert res.old_bytes == (0x25, 0x25)
    assert res.new_bytes == (0xDA, 0xDA)
    assert res.old_checksums == (0x0514, 0x0514)
    assert res.new_checksums == (0x045F, 0x045F)
    assert res.data[0x005E:0x0060] == bytes([0x5F, 0x04])
    assert res.data[0x006E:0x0070] == bytes([0x5F, 0x04])

    # Inferred row constant C = (cs + sum14) & 0xFFFF must remain mathematically invariant!
    insp_after = inspect_eeprom(res.data)
    assert "virgin" in insp_after.virgin_status
    assert insp_after.pages[5].inferred_constant == c5_before
    assert insp_after.pages[6].inferred_constant == c6_before

    # Exactly 6 bytes changed: 0x0058, 0x005E, 0x005F, 0x0068, 0x006E, 0x006F
    diffs = diff_eeprom(ori, res.data)
    assert [d[0] for d in diffs] == [0x0058, 0x005E, 0x005F, 0x0068, 0x006E, 0x006F]


def test_virginize_rejects_already_virgin_or_mismatched_or_wrong_size() -> None:
    already = _make_sample_95080(paired_byte=ALFA_VIRGIN_BYTE, cs_page56=0x045F)
    with pytest.raises(ValueError, match="al virgin"):
        virginize_me731_eeprom(already)

    mismatched = bytearray(_make_sample_95080())
    mismatched[0x0068] = 0x99
    with pytest.raises(ValueError, match="komen niet overeen"):
        virginize_me731_eeprom(bytes(mismatched))

    with pytest.raises(ValueError, match="1024"):
        virginize_me731_eeprom(b"\x00" * 512)


def test_cli_eeprom_roundtrip_and_inplace_guard(tmp_path: Path) -> None:
    ori_path = tmp_path / "ori.bin"
    vir_path = tmp_path / "virgin.bin"
    ori_path.write_bytes(_make_sample_95080())

    assert main(["eeprom-inspect", str(ori_path), "--non-blank"]) == 0
    # Must refuse in-place overwrite
    assert main(["eeprom-virginize", str(ori_path), "--out", str(ori_path)]) == 2
    assert main(["eeprom-virginize", str(ori_path), "--out", str(vir_path)]) == 0
    assert main(["eeprom-diff", str(ori_path), str(vir_path)]) == 0
