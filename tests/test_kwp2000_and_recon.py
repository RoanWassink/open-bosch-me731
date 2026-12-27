"""Unit tests for KWP2000 framing, parsing, DTC decoding, and ME7.3.1 read-only recon."""

from __future__ import annotations

import json
from pathlib import Path

from openme731.cli import main
from openme731.kwp2000 import (
    build_kwp_frame,
    decode_kwp_dtcs,
    decode_supported_pids,
    kwp_checksum,
    parse_kwp_reply,
    parse_kwp_source_address,
)
from openme731.recon import ReconOptions, run_me731_recon
from openme731.transport import MockME731Transport


class RecordingME731Transport(MockME731Transport):
    def __init__(self, *, battery_str: str = "12.6V", **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.battery_str = battery_str
        self.commands: list[str] = []

    def exchange(self, cmd: str, timeout_s: float = 2.0) -> str:
        self.commands.append(cmd.strip().upper())
        if cmd.strip().upper() == "ATRV":
            return self.battery_str
        return super().exchange(cmd, timeout_s=timeout_s)


def test_kwp_frame_and_checksum() -> None:
    frame = build_kwp_frame(0x10, 0xF1, bytes([0x1A, 0x97]))
    assert frame[:-1] == bytes([0x82, 0x10, 0xF1, 0x1A, 0x97])
    assert frame[-1] == kwp_checksum(frame[:-1])


def test_parse_kwp_reply_handles_response_pending() -> None:
    raw = "7F 10 78\r50 85\r"
    rep = parse_kwp_reply(raw, 0x10)
    assert rep.ok is True
    assert rep.positive is True
    assert rep.payload == bytes([0x85])


def test_parse_kwp_reply_nrc() -> None:
    rep = parse_kwp_reply("7F 23 33", 0x23)
    assert rep.ok is True
    assert rep.positive is False
    assert rep.nrc == 0x33
    assert rep.nrc_name == "securityAccessDenied"


def test_parse_kwp_source_address_and_mode01_bitmask() -> None:
    assert parse_kwp_source_address("86 F1 10 41 00 BF 9F B9 91 5E") == "10"
    pids = decode_supported_pids(0x00, bytes.fromhex("BF9FB991"))
    assert 0x01 in pids
    assert 0x0C in pids  # RPM
    assert 0x20 in pids  # Next block bit


def test_decode_kwp_dtcs() -> None:
    # 2 DTCs: P0171 (MIL ON, present, signal_low) and U0001 (MIL OFF, intermittent, no_signal)
    payload = bytes([0x02, 0x01, 0x71, 0xE2, 0xC0, 0x01, 0x44])
    dtcs = decode_kwp_dtcs(payload)
    assert len(dtcs) == 2
    assert dtcs[0].code == "P0171"
    assert dtcs[0].mil_on is True
    assert dtcs[0].state == "present_or_fatal"
    assert dtcs[0].signal_flags == ["signal_low"]
    assert dtcs[1].code == "U0001"
    assert dtcs[1].mil_on is False
    assert dtcs[1].state == "intermittent"
    assert dtcs[1].signal_flags == ["no_signal"]


def test_recon_read_only_never_sends_keys_or_writes() -> None:
    tr = RecordingME731Transport()
    tr.open()
    try:
        report = run_me731_recon(
            tr,
            options=ReconOptions(probe_programming=True, scan_kwp21=True, seed_samples_per_level=2),
            log=lambda _msg: None,
            sleep_fn=lambda _s: None,
        )
    finally:
        tr.close()

    summary = report["summary"]
    assert summary["physical_kwp_ok"] is True
    assert summary["bosch_hw"] == "0261207609"
    assert summary["bosch_sw"] == "1037366559"
    assert summary["iso_code"] == "7C86190205"
    assert "1085" in summary["supported_sessions"]
    assert "1085:2705" in summary["supported_security_seed_levels"]
    assert len(report["kwp21_blocks"]) == 3

    # Strictly read-only invariant: no even SecurityAccess SendKey, no 0x31/0x34/0x36/0x3D/0x2E
    for cmd in tr.commands:
        if cmd.startswith("27") and len(cmd) >= 4:
            sub = int(cmd[2:4], 16)
            assert sub % 2 == 1, f"Sent even SecurityAccess key command: {cmd}"
        assert not cmd.startswith(("31", "34", "36", "37", "3D", "2E")), f"Forbidden write cmd: {cmd}"

    # Verify clean teardown
    assert "82" in tr.commands[-5:]
    assert tr.commands[-1] == "ATD"


def test_recon_skips_programming_session_when_battery_low() -> None:
    tr = RecordingME731Transport(battery_str="11.4V")
    tr.open()
    try:
        report = run_me731_recon(
            tr,
            options=ReconOptions(probe_programming=True),
            log=lambda _msg: None,
            sleep_fn=lambda _s: None,
        )
    finally:
        tr.close()

    assert "1085" not in tr.commands
    assert report["sessions"]["1085"]["positive"] is False
    assert "11.40V" in report["sessions"]["1085"]["error"]


def test_cli_recon_simulate(tmp_path: Path) -> None:
    out_file = tmp_path / "recon.json"
    rc = main(["recon", "--simulate", "--out", str(out_file)])
    assert rc == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["schema"] == "openme731.recon.v1"
    assert data["summary"]["bosch_hw"] == "0261207609"
