"""Strictly read-only OBD-II / KWP2000 reconnaissance for Bosch Motronic ME7.3.1 ECUs.

Designed for OBDLink SX USB (STN1110/STN1130) & ELM327 USB over K-Line (ISO 14230-4 / KWP2000).
Safety guarantees:
  - NEVER sends SecurityAccess keys (only odd RequestSeed subfunctions -> zero lockout risk).
  - NEVER sends erase (0x31), download (0x34), transfer (0x36), or write services.
  - Restores clean KWP2000 / adapter state (`82` StopCommunication + `ATD`) on exit.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from openme731.kwp2000 import (
    KwpReply,
    bytes_to_clean_ascii,
    decode_kwp_dtcs,
    decode_supported_pids,
    extract_hex_bytes_from_elm,
    parse_kwp_reply,
    parse_kwp_source_address,
)
from openme731.transport import Transport

# Standard Bosch / Fiat / Alfa KWP2000 0x1A ReadEcuIdentification options
ECU_ID_OPTIONS: list[tuple[int, str]] = [
    (0x80, "ECU_ID_BLOCK_80"),
    (0x81, "ECU_ID_81"),
    (0x86, "ECU_ID_86"),
    (0x87, "SPARE_PART_OR_BOOT_87"),
    (0x88, "ECU_ID_88"),
    (0x89, "ECU_ID_89"),
    (0x8A, "ECU_ID_8A"),
    (0x90, "VIN_OR_CHASSIS_90"),
    (0x91, "FIAT_ALFA_DRAWING_NUMBER_91"),
    (0x92, "BOSCH_HW_NUMBER_92"),
    (0x93, "BOSCH_HW_VERSION_93"),
    (0x94, "BOSCH_SW_NUMBER_94"),
    (0x95, "BOSCH_SW_VERSION_95"),
    (0x96, "HOMOLOGATION_CODE_96"),
    (0x97, "ISO_CODE_97"),
    (0x98, "TESTER_CODE_98"),
    (0x99, "PROGRAMMING_DATE_99"),
    (0x9A, "CALIB_ID_9A"),
    (0x9B, "ECU_ID_9B"),
    (0x9C, "ECU_ID_9C"),
]

# KWP2000 ReadMemoryByAddress (0x23) read-only probe targets (3-byte address, 1-byte len=4)
MEM_READ_PROBES: list[tuple[int, int, str]] = [
    (0x000000, 4, "C167_IROM_000000"),
    (0x00F600, 4, "C167_IRAM_00F600"),
    (0x380000, 4, "ME7_EXT_RAM_380000"),
    (0x800000, 4, "AM29F400BB_FLASH_800000"),
]

# Non-programming KWP2000 diagnostic sessions to probe safely
DEFAULT_SESSIONS: list[tuple[int, str]] = [
    (0x81, "standardDiagnosticSession"),
    (0x86, "developmentOrExtendedSession"),
    (0x89, "extendedDiagnosticSession_89"),
]

# Odd RequestSeed subfunctions ONLY — never send even SendKey!
SECURITY_SEED_LEVELS: tuple[int, ...] = (0x01, 0x03, 0x05, 0x11)

_VOLTAGE_RE = re.compile(r"(\d{1,2}\.\d+)")


@dataclass
class ReconOptions:
    probe_programming: bool = False
    scan_kwp21: bool = False
    seed_samples_per_level: int = 3
    min_battery_v_for_prog: float = 12.0


def _parse_voltage(raw: str) -> float | None:
    m = _VOLTAGE_RE.search(raw)
    return float(m.group(1)) if m else None


def _is_init_ok(resp: str) -> bool:
    u = resp.upper()
    return "OK" in u and not any(bad in u for bad in ("ERROR", "UNABLE", "STOPPED"))


def _reply_to_dict(reply: KwpReply) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": reply.ok,
        "positive": reply.positive,
        "raw": reply.raw,
    }
    if reply.positive:
        out["payload_hex"] = reply.payload_hex
        ascii_val = bytes_to_clean_ascii(reply.payload)
        if ascii_val is not None:
            out["ascii"] = ascii_val
    elif reply.nrc is not None:
        out["nrc"] = f"0x{reply.nrc:02X}"
        out["nrc_name"] = reply.nrc_name
    if reply.error:
        out["error"] = reply.error
    return out


def run_me731_recon(
    transport: Transport,
    options: ReconOptions | None = None,
    log: Callable[[str], None] = print,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Execute a complete, strictly read-only Bosch ME7.3.1 OBD-II KWP2000 recon."""
    opts = options or ReconOptions()
    report: dict[str, Any] = {
        "schema": "openme731.recon.v1",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "transport": transport.name,
        "read_only": True,
        "options": {
            "probe_programming": opts.probe_programming,
            "scan_kwp21": opts.scan_kwp21,
            "seed_samples_per_level": opts.seed_samples_per_level,
        },
        "adapter": {},
        "obd_functional": {},
        "physical_init": {},
        "ecu_identification": {},
        "kwp_timing_8300": {},
        "dtcs_1800FF00": {},
        "sessions": {},
        "security_seeds": {},
        "memory_read_23": {},
        "kwp21_blocks": [],
        "summary": {},
    }

    def send_kwp(cmd_hex: str, sid: int, timeout_s: float = 2.0) -> KwpReply:
        raw = transport.exchange(cmd_hex, timeout_s=timeout_s)
        return parse_kwp_reply(raw, sid)

    def apply_base_at() -> None:
        for at in ("ATE0", "ATL0", "ATS1", "ATH0", "ATAT1", "ATST64"):
            transport.exchange(at, timeout_s=1.0)

    physical_active = False
    try:
        log("[1/7] Adapter initialiseren en accuspanning meten...")
        atz = transport.exchange("ATZ", timeout_s=3.0)
        apply_base_at()
        ati = transport.exchange("ATI", timeout_s=1.5)
        sti = transport.exchange("STI", timeout_s=1.5)
        atrv = transport.exchange("ATRV", timeout_s=1.5)
        battery_v = _parse_voltage(atrv)
        report["adapter"] = {
            "atz": atz,
            "ati": ati,
            "sti": sti,
            "atrv": atrv,
            "battery_v": battery_v,
        }
        log(f"      Adapter: {ati} | {sti} | Accu: {atrv}")

        # Step 2: Functional OBD-II (ISO 14230-4 Fast Init) + auto-detect ECU source address
        log("[2/7] Functionele OBD-II K-Line verbinding (ATSP5) & ECU-adres detecteren...")
        transport.exchange("ATSP5", timeout_s=1.5)
        transport.exchange("ATH1", timeout_s=1.0)
        raw_0100_hdr = transport.exchange("0100", timeout_s=4.5)
        transport.exchange("ATH0", timeout_s=1.0)
        detected_addr = parse_kwp_source_address(raw_0100_hdr)
        ecu_addr = detected_addr or "10"

        dp = transport.exchange("ATDP", timeout_s=1.0)
        mode01_pids: list[int] = []
        for base in (0x00, 0x20, 0x40):
            resp = transport.exchange(f"01{base:02X}", timeout_s=2.0)
            frames = extract_hex_bytes_from_elm(resp)
            matched = [f for f in frames if len(f) >= 6 and f[0] == 0x41 and f[1] == base]
            if not matched:
                break
            found = decode_supported_pids(base, matched[0][2:6])
            mode01_pids.extend(found)
            if (base + 0x20) not in found:
                break

        mode09_raw = transport.exchange("0900", timeout_s=2.0)
        report["obd_functional"] = {
            "protocol": dp,
            "raw_0100_with_headers": raw_0100_hdr,
            "ecu_address": ecu_addr,
            "ecu_address_detected": detected_addr is not None,
            "supported_mode01_pids": [f"0x{p:02X}" for p in mode01_pids],
            "mode09_00_raw": mode09_raw,
        }
        log(f"      Protocol: {dp} | ECU-adres: 0x{ecu_addr} | Mode 01 PIDs: {len(mode01_pids)}")

        # Step 3: Release functional 0x33 OBD session and open physical KWP2000 session to ECU address
        log(f"[3/7] Fysieke KWP2000-sessie openen naar ECU 0x{ecu_addr}...")
        init_trace: list[str] = []
        init_trace.append("82 -> " + transport.exchange("82", timeout_s=1.0))
        init_trace.append("ATPC -> " + transport.exchange("ATPC", timeout_s=1.0))
        sleep_fn(0.6)
        transport.exchange("ATD", timeout_s=1.0)
        apply_base_at()

        connected_method = ""

        def try_phys_init(label: str, proto: str, init_cmd: str, timeout_s: float) -> bool:
            nonlocal connected_method
            transport.exchange(f"ATSP{proto}", timeout_s=1.0)
            if proto == "4":
                transport.exchange(f"ATIIA {ecu_addr}", timeout_s=1.0)
            transport.exchange(f"ATSH 81{ecu_addr}F1", timeout_s=1.0)
            transport.exchange(f"ATWM 81{ecu_addr}F13E", timeout_s=1.0)
            r = transport.exchange(init_cmd, timeout_s=timeout_s)
            init_trace.append(f"{label} -> {r}")
            if _is_init_ok(r):
                connected_method = label
                return True
            return False

        if not try_phys_init("ATSP5_ATFI", "5", "ATFI", 4.5):
            log("      Eerste ATFI gemist; wachten op ECU timeout (5.5s) en opnieuw proberen...")
            transport.exchange("ATPC", timeout_s=1.0)
            sleep_fn(5.5)
            if not try_phys_init("ATSP5_ATFI_RETRY", "5", "ATFI", 4.5):
                log("      Fast Init mislukt; proberen 5-baud Slow Init (ATSP4 + ATSI)...")
                transport.exchange("ATPC", timeout_s=1.0)
                sleep_fn(1.0)
                try_phys_init("ATSP4_ATSI", "4", "ATSI", 6.0)

        physical_active = bool(connected_method)
        report["physical_init"] = {
            "ok": physical_active,
            "method": connected_method or None,
            "ecu_address": ecu_addr,
            "trace": init_trace,
        }

        if not physical_active:
            log("      [FOUT] Fysieke KWP2000-sessie kon niet geopend worden.")
            return report

        log(f"      Fysieke sessie actief via {connected_method}!")
        transport.exchange("ATST64", timeout_s=1.0)

        # Step 4: ECU Identification (0x1A), timing (0x83 00), and KWP DTCs (18 00 FF 00)
        log("[4/7] Bosch ME7.3.1 ECU-identificatie (0x1A), timing (0x83) en DTCs (0x18) lezen...")
        for opt_id, label in ECU_ID_OPTIONS:
            rep = send_kwp(f"1A{opt_id:02X}", 0x1A, timeout_s=1.5)
            if rep.positive:
                # Strip echoed option byte if present
                data = rep.payload[1:] if rep.payload and rep.payload[0] == opt_id else rep.payload
                entry: dict[str, Any] = {
                    "label": label,
                    "hex": data.hex().upper(),
                    "byte_count": len(data),
                    "raw": rep.raw,
                }
                ascii_val = bytes_to_clean_ascii(data)
                if ascii_val:
                    entry["ascii"] = ascii_val
                report["ecu_identification"][f"1A{opt_id:02X}"] = entry
                log(f"      1A {opt_id:02X} ({label}): {ascii_val or data.hex().upper()}")

        timing_rep = send_kwp("8300", 0x83, timeout_s=1.5)
        report["kwp_timing_8300"] = _reply_to_dict(timing_rep)

        dtc_rep = send_kwp("1800FF00", 0x18, timeout_s=2.0)
        dtc_dict = _reply_to_dict(dtc_rep)
        if dtc_rep.positive:
            decoded_dtcs = decode_kwp_dtcs(dtc_rep.payload)
            dtc_dict["dtcs"] = [
                {
                    "code": d.code,
                    "raw_hex": d.raw_hex,
                    "mil_on": d.mil_on,
                    "state": d.state,
                    "signal_flags": d.signal_flags,
                }
                for d in decoded_dtcs
            ]
        report["dtcs_1800FF00"] = dtc_dict

        # Step 5: Probe non-programming sessions + RequestSeed (0x27) + ReadMemoryByAddress (0x23)
        log("[5/7] KWP2000 sessies (0x10), SecurityAccess seeds (0x27, read-only) en 0x23 geheugenlezen testen...")

        def probe_seeds(session_tag: str) -> dict[str, Any]:
            found_levels: dict[str, Any] = {}
            for lvl in SECURITY_SEED_LEVELS:
                samples: list[str] = []
                last_rep: KwpReply | None = None
                for _ in range(opts.seed_samples_per_level):
                    r = send_kwp(f"27{lvl:02X}", 0x27, timeout_s=1.5)
                    last_rep = r
                    if not r.positive:
                        break
                    seed_bytes = r.payload[1:] if r.payload and r.payload[0] == lvl else r.payload
                    samples.append(seed_bytes.hex().upper())
                if samples:
                    unique = len(set(samples))
                    found_levels[f"27{lvl:02X}"] = {
                        "supported": True,
                        "seed_length_bytes": len(samples[0]) // 2,
                        "samples": samples,
                        "rolling": unique > 1,
                    }
                    log(
                        f"      [{session_tag}] 27 {lvl:02X}: {len(samples[0]) // 2}B seed "
                        f"({'rolling' if unique > 1 else 'static'}) -> {', '.join(samples)}"
                    )
                elif last_rep is not None:
                    found_levels[f"27{lvl:02X}"] = {
                        "supported": False,
                        "nrc": f"0x{last_rep.nrc:02X}" if last_rep.nrc is not None else None,
                        "nrc_name": last_rep.nrc_name,
                        "raw": last_rep.raw,
                    }
            return found_levels

        def probe_mem_read(session_tag: str) -> dict[str, Any]:
            results: dict[str, Any] = {}
            for addr, size, label in MEM_READ_PROBES:
                cmd = f"23{addr:06X}{size:02X}"
                r = send_kwp(cmd, 0x23, timeout_s=1.5)
                results[label] = {"cmd": cmd, **_reply_to_dict(r)}
                if r.positive:
                    log(f"      [{session_tag}] 23 {addr:06X} ({label}): OPEN -> {r.payload_hex}")
            return results

        for sess_id, sess_name in DEFAULT_SESSIONS:
            rep = send_kwp(f"10{sess_id:02X}", 0x10, timeout_s=2.0)
            tag = f"10{sess_id:02X}"
            report["sessions"][tag] = {"name": sess_name, **_reply_to_dict(rep)}
            if rep.positive:
                log(f"      Sessie 10 {sess_id:02X} ({sess_name}): OK")
                report["security_seeds"][tag] = probe_seeds(tag)
                report["memory_read_23"][tag] = probe_mem_read(tag)

        # Optional: probe Programming Session 10 85 (strictly read-only: only RequestSeed + exit)
        if opts.probe_programming:
            if battery_v is not None and battery_v < opts.min_battery_v_for_prog:
                msg = f"Overgeslagen: accuspanning {battery_v:.2f}V < {opts.min_battery_v_for_prog:.1f}V"
                report["sessions"]["1085"] = {"name": "programmingSession", "ok": False, "positive": False, "error": msg}
                log(f"      [WAARSCHUWING] 10 85 {msg}")
            else:
                log("      Proberen Programming Session (10 85 — read-only, geen erase/write)...")
                rep85 = send_kwp("1085", 0x10, timeout_s=2.5)
                report["sessions"]["1085"] = {"name": "programmingSession", **_reply_to_dict(rep85)}
                if rep85.positive:
                    log("      Sessie 10 85 (programmingSession): OK!")
                    report["security_seeds"]["1085"] = probe_seeds("1085")
                    report["memory_read_23"]["1085"] = probe_mem_read("1085")
                    # Exit programming session cleanly back to default / ECU reset
                    send_kwp("1081", 0x10, timeout_s=1.5)
                    send_kwp("1101", 0x11, timeout_s=1.5)

        # Step 6: Optional KWP2000 0x21 local data block scan
        if opts.scan_kwp21:
            log("[6/7] KWP2000 0x21 lokale datablokken scannen (0x01..0xFE)...")
            send_kwp("1081", 0x10, timeout_s=1.5)
            silent_streak = 0
            for lid in range(0x01, 0xFF):
                r = send_kwp(f"21{lid:02X}", 0x21, timeout_s=1.0)
                if r.positive:
                    silent_streak = 0
                    data = r.payload[1:] if r.payload and r.payload[0] == lid else r.payload
                    report["kwp21_blocks"].append(
                        {
                            "id_hex": f"{lid:02X}",
                            "data_hex": data.hex().upper(),
                            "byte_count": len(data),
                        }
                    )
                elif r.nrc is not None:
                    silent_streak = 0
                else:
                    silent_streak += 1
                    if silent_streak >= 10:
                        break
            log(f"      {len(report['kwp21_blocks'])} ondersteunde 0x21 blokken gevonden.")
        else:
            log("[6/7] 0x21 blokscan overgeslagen (gebruik --scan-21 om mee te nemen).")

    finally:
        log("[7/7] Sessie netjes afsluiten (82 StopCommunication + ATD)...")
        try:
            if physical_active:
                transport.exchange("1081", timeout_s=1.0)
                transport.exchange("82", timeout_s=1.0)
            transport.exchange("ATPC", timeout_s=1.0)
            transport.exchange("ATD", timeout_s=1.0)
        except Exception:
            pass

    # Build concise summary
    ecu_ids = report["ecu_identification"]
    open_seeds = [
        f"{sess}:{lvl}"
        for sess, lvls in report["security_seeds"].items()
        for lvl, info in lvls.items()
        if info.get("supported")
    ]
    open_mem = [
        f"{sess}:{target}"
        for sess, targets in report["memory_read_23"].items()
        for target, info in targets.items()
        if info.get("positive")
    ]
    report["summary"] = {
        "physical_kwp_ok": report["physical_init"].get("ok", False),
        "bosch_hw": ecu_ids.get("1A92", {}).get("ascii") or ecu_ids.get("1A92", {}).get("hex"),
        "bosch_sw": ecu_ids.get("1A94", {}).get("ascii") or ecu_ids.get("1A94", {}).get("hex"),
        "alfa_drawing": ecu_ids.get("1A91", {}).get("ascii") or ecu_ids.get("1A91", {}).get("hex"),
        "iso_code": ecu_ids.get("1A97", {}).get("hex"),
        "supported_sessions": [s for s, d in report["sessions"].items() if d.get("positive")],
        "supported_security_seed_levels": open_seeds,
        "open_memory_read_23_targets": open_mem,
    }
    return report
