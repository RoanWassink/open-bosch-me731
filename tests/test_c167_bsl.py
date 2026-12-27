"""Unit tests for clean-room Infineon C167CR Boot Mode agent, BSL probe, and Vault Backup."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from openme731.c167_agent import (
    ME731_EEPROM_SIZE,
    ME731_FLASH_BASE,
    ME731_FLASH_SIZE,
    STAGE1_LISTING,
    STAGE1_LOADER,
    STAGE2_LISTING,
    STAGE2_ORG,
    STAGE2_RO_AGENT,
)
from openme731.c167_bsl import C167BootSession, probe_c167_bsl, run_bootmode_backup
from openme731.cli import main
from openme731.transport import MockC167BslTransport


def test_cleanroom_c167_agent_sizes_and_key_opcodes() -> None:
    assert len(STAGE1_LOADER) == 32
    assert STAGE2_ORG + len(STAGE2_RO_AGENT) <= 0xFBE0  # well below SP=0xFC00

    # Stage 1 embeds exact Stage 2 length in MOV R1, #len at bytes 6..7
    embedded_len = STAGE1_LOADER[6] | (STAGE1_LOADER[7] << 8)
    assert embedded_len == len(STAGE2_RO_AGENT)

    # Verify critical hardware init instructions are present in Stage 2
    hex_chunks = [ln.raw.hex().upper() for ln in STAGE2_LISTING]
    assert "A55AA5A5" in hex_chunks  # DISWDT
    assert "E60900FC" in hex_chunks  # MOV SP, #0xFC00
    assert "E68904E2" in hex_chunks  # MOV SYSCON, #0xE204
    assert "E686AD04" in hex_chunks  # MOV BUSCON0, #0x04AD
    assert "B54AB5B5" in hex_chunks  # EINIT
    assert "D180" in hex_chunks      # EXTR #1
    assert "E65A0B00" in hex_chunks  # MOV SSCBR, #0x000B
    assert "E6D937C0" in hex_chunks  # MOV SSCCON, #0xC037
    assert "7FE4" in hex_chunks      # BSET P4.7
    assert "7EE4" in hex_chunks      # BCLR P4.7
    assert "DC02" in hex_chunks      # EXTS R2, #1

    # Strict read-only invariant: NEVER load SPI WRITE(0x02), WREN(0x06), WRSR(0x01) into RL0
    for forbidden in ("E7F00200", "E7F00600", "E7F00100"):
        assert forbidden not in hex_chunks
    assert len(STAGE1_LISTING) >= 10


def test_bsl_probe_detects_c167cr_with_kline_echo() -> None:
    link = MockC167BslTransport(chip_id=0xD5, echo=True)
    res = probe_c167_bsl(link)
    assert res.ok is True
    assert res.echo_received is True
    assert res.chip_id == 0xD5
    assert "C167CR" in (res.chip_name or "")
    assert res.raw_rx_hex == "00D5"


def test_bsl_probe_detects_not_in_boot_mode_echo_only() -> None:
    link = MockC167BslTransport(chip_id=None, echo=True)
    res = probe_c167_bsl(link)
    assert res.ok is False
    assert res.echo_received is True
    assert res.chip_id is None
    assert "Pin 20" in res.message


def test_bsl_probe_detects_no_echo_cable_or_power_issue() -> None:
    link = MockC167BslTransport(chip_id=None, echo=False)
    res = probe_c167_bsl(link)
    assert res.ok is False
    assert res.echo_received is False
    assert res.raw_rx_hex == ""


def test_bsl_probe_full_duplex_without_echo() -> None:
    link = MockC167BslTransport(chip_id=0xD5, echo=False)
    res = probe_c167_bsl(link)
    assert res.ok is True
    assert res.echo_received is False
    assert res.chip_id == 0xD5


def test_boot_session_reads_eeprom_and_flash_with_retry_on_xor_error() -> None:
    link = MockC167BslTransport(chip_id=0xD5, echo=True, corrupt_first_read_chunk=True)
    with C167BootSession(link, baudrate=57600) as sess:
        assert sess.info is not None
        assert sess.info.idchip == 0x0C82
        assert sess.ping() is True
        assert sess.read_eeprom_status() == 0x00

        ee = sess.read_eeprom(ME731_EEPROM_SIZE)
        assert len(ee) == ME731_EEPROM_SIZE
        assert b"0261207811" in ee

        fl = sess.read_memory(ME731_FLASH_BASE, 4096, chunk_size=1024)
        assert len(fl) == 4096
        assert b"BOSCH ME7.3.1 0261207811" in fl
        assert sess.software_reset() is True


def test_run_bootmode_backup_double_read_vault(tmp_path: Path) -> None:
    link = MockC167BslTransport(chip_id=0xD5, echo=True)
    out_dir = tmp_path / "vault"
    res = run_bootmode_backup(
        link,
        out_dir=out_dir,
        target="both",
        baudrate=57600,
        double_read=True,
        flash_size=ME731_FLASH_SIZE,
    )
    assert res.ok is True
    assert res.eeprom_double_verified is True
    assert res.flash_double_verified is True
    assert res.eeprom_summary is not None
    assert res.eeprom_summary["bosch_hw"] == "0261207811"
    assert res.eeprom_summary["bosch_sw"] == "1037367622"
    assert res.eeprom_summary["alfa_drawing"] == "55184707"
    assert res.eeprom_summary["iso_code"] == "7C862F0107"

    ee_file = out_dir / "me731_eeprom_1k.bin"
    fl_file = out_dir / "me731_flash_512k.bin"
    manifest_file = out_dir / "backup_manifest.json"
    assert ee_file.stat().st_size == ME731_EEPROM_SIZE
    assert fl_file.stat().st_size == ME731_FLASH_SIZE
    assert hashlib.sha256(ee_file.read_bytes()).hexdigest() == res.eeprom_sha256
    assert hashlib.sha256(fl_file.read_bytes()).hexdigest() == res.flash_sha256
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["read_only"] is True
    assert manifest["flash_double_verified"] is True


def test_run_bootmode_backup_rejects_blank_uniform_flash(tmp_path: Path) -> None:
    link = MockC167BslTransport(chip_id=0xD5, echo=True, flash_data=b"\xFF" * 4096)
    with pytest.raises(RuntimeError, match="uniforme bytes"):
        run_bootmode_backup(link, out_dir=tmp_path / "bad", target="flash", flash_size=4096, double_read=False)


def test_cli_bsl_probe_and_backup_simulate(tmp_path: Path) -> None:
    assert main(["bsl-probe", "--simulate"]) == 0
    out_dir = tmp_path / "cli_vault"
    assert main(["bsl-backup", "--simulate", "--target", "both", "--out-dir", str(out_dir)]) == 0
    assert (out_dir / "me731_eeprom_1k.bin").exists()
    assert (out_dir / "me731_flash_512k.bin").exists()
    assert (out_dir / "backup_manifest.json").exists()
