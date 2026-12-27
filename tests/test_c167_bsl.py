"""Unit tests for Infineon C167CR Hardware Bootstrap Loader read-only probe."""

from __future__ import annotations

from openme731.c167_bsl import probe_c167_bsl
from openme731.cli import main
from openme731.transport import MockC167BslTransport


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


def test_cli_bsl_probe_simulate() -> None:
    assert main(["bsl-probe", "--simulate"]) == 0
