"""Command-line interface for Open Bosch ME7.3.1."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from openme731.c167_bsl import probe_c167_bsl, run_bootmode_backup
from openme731.eeprom import diff_eeprom, inspect_eeprom, virginize_me731_eeprom
from openme731.recon import ReconOptions, run_me731_recon
from openme731.transport import (
    MockC167BslTransport,
    MockME731Transport,
    RawKlineTransport,
    SerialTransport,
    list_serial_ports,
)


def _cmd_ports(_args: argparse.Namespace) -> int:
    ports = list_serial_ports()
    if not ports:
        print("Geen seriële COM-poorten gevonden.")
        return 0
    print(f"{'Poort':<12} {'Score':<6} {'Waarschijnlijke rol':<40} Omschrijving")
    print("-" * 92)
    for p in ports:
        print(f"{p.device:<12} {p.score:<6} {p.likely_role:<40} {p.description}")
    return 0


def _cmd_recon(args: argparse.Namespace) -> int:
    transport = MockME731Transport() if args.simulate else SerialTransport(port=args.port)
    opts = ReconOptions(
        probe_programming=args.probe_programming,
        scan_kwp21=args.scan_21,
        seed_samples_per_level=args.seed_samples,
    )
    transport.open()
    try:
        report = run_me731_recon(transport, options=opts)
    finally:
        transport.close()

    out_path = Path(args.out) if args.out else Path(f"recon_me731_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    summary = report.get("summary", {})
    print("\n=== ME7.3.1 Recon Samenvatting ===")
    print(f"Fysieke KWP2000 ok : {summary.get('physical_kwp_ok')}")
    print(f"Bosch HW (1A 92)   : {summary.get('bosch_hw')}")
    print(f"Bosch SW (1A 94)   : {summary.get('bosch_sw')}")
    print(f"Alfa nr. (1A 91)   : {summary.get('alfa_drawing')}")
    print(f"ISO code (1A 97)   : {summary.get('iso_code')}")
    print(f"Sessies            : {summary.get('supported_sessions')}")
    print(f"Security seeds     : {summary.get('supported_security_seed_levels')}")
    print(f"Open 0x23 targets  : {summary.get('open_memory_read_23_targets')}")
    print(f"Opgeslagen in      : {out_path}")
    return 0 if summary.get("physical_kwp_ok") else 1


def _select_kkl_link(port_arg: str | None, simulate: bool) -> RawKlineTransport | MockC167BslTransport | None:
    if simulate:
        return MockC167BslTransport()
    if port_arg:
        return RawKlineTransport(port=port_arg)
    ports = list_serial_ports()
    if not ports:
        print("[FOUT] Geen COM-poort gevonden. Sluit de VAG KKL USB-kabel aan en geef --port op.", file=sys.stderr)
        return None
    # Prefer FT232R (0403:6001) or CH340 over OBDLink SX (0403:6015 / STN) for Boot Mode
    kkl_candidates = [p for p in ports if "0403:6001" in p.hwid.upper() or "CH340" in p.likely_role.upper()]
    chosen = kkl_candidates[0] if kkl_candidates else ports[0]
    return RawKlineTransport(port=chosen.device)


def _cmd_bsl_probe(args: argparse.Namespace) -> int:
    link = _select_kkl_link(args.port, args.simulate)
    if link is None:
        return 1

    res = probe_c167_bsl(link, baudrate=args.baud, timeout_s=args.timeout)
    print(f"Transport : {link.name}")
    print(f"Raw RX    : {res.raw_rx_hex or '(leeg)'}")
    print(f"Echo 0x00 : {res.echo_received}")
    print(f"Chip ID   : {f'0x{res.chip_id:02X}' if res.chip_id is not None else 'geen'}")
    print(f"Status    : {res.message}")
    return 0 if res.ok else 1


def _cmd_bsl_backup(args: argparse.Namespace) -> int:
    link = _select_kkl_link(args.port, args.simulate)
    if link is None:
        return 1

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else Path(f"me731_vault_backup_{stamp}")
    double_read = not args.single_read
    last_phase = ""

    def on_status(msg: str) -> None:
        nonlocal last_phase
        if last_phase:
            print()
            last_phase = ""
        print(f"[*] {msg}")

    def on_progress(phase: str, done: int, total: int) -> None:
        nonlocal last_phase
        last_phase = phase
        pct = (done * 100.0) / max(1, total)
        bar_len = 24
        filled = int((done * bar_len) // max(1, total))
        bar = "#" * filled + "-" * (bar_len - filled)
        unit = f"{done // 1024}/{total // 1024} KB" if total >= 4096 else f"{done}/{total} B"
        print(f"\r    {phase:<10} [{bar}] {pct:5.1f}% ({unit})", end="", flush=True)
        if done >= total:
            print()
            last_phase = ""

    print("=== Open Bosch ME7.3.1 — C167 Boot Mode Kluis-Backup (100% Read-Only) ===")
    print(f"Transport   : {link.name}")
    print(f"Doel        : {args.target} | Baud: {args.baud} | Dubbele verificatie: {'JA' if double_read else 'NEE'}")
    print(f"Uitvoermap  : {out_dir}\n")

    try:
        res = run_bootmode_backup(
            link,
            out_dir=out_dir,
            target=args.target,
            baudrate=args.baud,
            double_read=double_read,
            status_cb=on_status,
            progress_cb=on_progress,
        )
    except Exception as exc:
        if last_phase:
            print()
        print(f"\n[FOUT] Backup mislukt: {exc}", file=sys.stderr)
        return 1

    print("\n=== Backup Samenvatting ===")
    print(f"Status          : {res.message}")
    print(f"C167 Silicon    : ChipID=0x{res.chip_id:02X} | IDCHIP={res.idchip_hex} | Duur: {res.duration_s}s")
    if res.eeprom_sha256:
        ee_v = "2x SHA-256 IDENTIEK" if res.eeprom_double_verified else "1x gelezen"
        print(f"EEPROM (1 KB)   : {res.eeprom_path} ({ee_v})")
        print(f"  SHA-256       : {res.eeprom_sha256}")
        if res.eeprom_summary:
            s = res.eeprom_summary
            print(
                f"  ECU ID        : HW={s.get('bosch_hw') or '?'} | SW={s.get('bosch_sw') or '?'} | "
                f"Alfa={s.get('alfa_drawing') or '?'} | ISO={s.get('iso_code') or '?'}"
            )
            print(f"  Virgin/CS     : {s.get('virgin_status')} ({s.get('valid_cs_pages')} pagina's CS geldig)")
    if res.flash_sha256:
        fl_v = "2x SHA-256 IDENTIEK" if res.flash_double_verified else "1x gelezen"
        print(f"Flash (512 KB)  : {res.flash_path} ({fl_v})")
        print(f"  SHA-256       : {res.flash_sha256}")
    print(f"Manifest        : {res.manifest_path}")
    return 0


def _cmd_eeprom_inspect(args: argparse.Namespace) -> int:
    data = Path(args.file).read_bytes()
    info = inspect_eeprom(data)
    print(f"Bestand      : {args.file}")
    print(f"Chip / maat  : {info.chip_guess}")
    print(f"SHA-256      : {info.sha256}")
    if any((info.identity.bosch_hw, info.identity.bosch_sw, info.identity.alfa_drawing, info.identity.iso_code_hex)):
        print(
            f"ECU ID       : HW={info.identity.bosch_hw or '?'} | SW={info.identity.bosch_sw or '?'} | "
            f"Alfa={info.identity.alfa_drawing or '?'} | ISO={info.identity.iso_code_hex or '?'}"
        )
    print(f"Virgin status: {info.virgin_status}")
    print(f"ME7.3.1 CS ok: {info.valid_cs_pages} niet-lege pagina's geldig\n")
    print(f"{'Pg':>2} {'Offset':>6}  {'Data (14 bytes)':<41}  {'CS(LE)':>6}  {'C=(CS+Sum)':>10}  {'Notes'}")
    print("-" * 92)
    for pg in info.pages:
        if args.non_blank and pg.is_blank:
            continue
        hex14 = " ".join(f"{b:02X}" for b in pg.data[:14])
        notes: list[str] = []
        if pg.offset in (0x0050, 0x0060):
            notes.append(f"VIRGIN_BYTE=0x{pg.data[8]:02X}")
        if pg.is_blank:
            notes.append("blank")
        elif pg.cs_valid:
            notes.append(f"OK({pg.cs_rule})")
        else:
            notes.append(f"exp=0x{pg.expected_cs:04X}")
        print(
            f"{pg.page_index:2d} 0x{pg.offset:04X}  {hex14}  0x{pg.stored_cs:04X}  "
            f"    0x{pg.inferred_constant:04X}  {', '.join(notes)}"
        )
    return 0


def _cmd_eeprom_virginize(args: argparse.Namespace) -> int:
    in_path = Path(args.file)
    out_path = Path(args.out)
    if in_path.resolve() == out_path.resolve():
        print("[FOUT] Output-bestand mag nooit gelijk zijn aan het originele input-bestand!", file=sys.stderr)
        return 2
    if out_path.exists() and not args.overwrite:
        print(f"[FOUT] Output-bestand bestaat al: {out_path} (gebruik --overwrite om te overschrijven).", file=sys.stderr)
        return 2

    res = virginize_me731_eeprom(in_path.read_bytes(), force=args.force)
    out_path.write_bytes(res.data)
    print(f"Origineel  : {in_path} (SHA-256: {res.sha256_in[:16]}...)")
    print(f"Virginized : {out_path} (SHA-256: {res.sha256_out[:16]}...)")
    print(f"0x0058/68  : 0x{res.old_bytes[0]:02X}/0x{res.old_bytes[1]:02X} -> 0x{res.new_bytes[0]:02X}/0x{res.new_bytes[1]:02X}")
    print(
        f"0x005E/6E  : 0x{res.old_checksums[0]:04X}/0x{res.old_checksums[1]:04X} -> "
        f"0x{res.new_checksums[0]:04X}/0x{res.new_checksums[1]:04X}"
    )
    return 0


def _cmd_eeprom_diff(args: argparse.Namespace) -> int:
    a = Path(args.file_a).read_bytes()
    b = Path(args.file_b).read_bytes()
    diffs = diff_eeprom(a, b)
    if not diffs:
        print("Identiek: 0 bytes verschil.")
        return 0
    print(f"{len(diffs)} byte(s) verschil:")
    for off, xa, xb in diffs:
        print(f"  0x{off:04X} (page {off // 16:2d}, +{off % 16:02d}): 0x{xa:02X} -> 0x{xb:02X}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openme731",
        description="Open-source Bosch Motronic ME7.3.1 (Alfa Romeo 156 GTA) recon, C167 BSL & ST95080 EEPROM tools",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ports = sub.add_parser("ports", help="Toon beschikbare seriële COM-poorten (OBDLink SX / VAG KKL)")
    p_ports.set_defaults(func=_cmd_ports)

    p_recon = sub.add_parser("recon", help="100% read-only OBD-II / KWP2000 verkenning van ME7.3.1")
    p_recon.add_argument("--port", help="COM-poort (bijv. COM3); standaard automatisch")
    p_recon.add_argument("--simulate", action="store_true", help="Gebruik ingebouwde ME7.3.1 simulator")
    p_recon.add_argument(
        "--probe-programming",
        action="store_true",
        help="Test ook 10 85 Programming Session (read-only, motor UIT, accu > 12.0V)",
    )
    p_recon.add_argument("--scan-21", action="store_true", help="Scan ook KWP2000 0x21 lokale datablokken")
    p_recon.add_argument("--seed-samples", type=int, default=3, help="Aantal RequestSeed samples per level (standaard 3)")
    p_recon.add_argument("--out", help="Uitvoerpad voor JSON-rapport")
    p_recon.set_defaults(func=_cmd_recon)

    p_bsl = sub.add_parser("bsl-probe", help="Read-only C167 Boot Mode handshake test via VAG KKL USB (Pin 20 -> GND)")
    p_bsl.add_argument("--port", help="COM-poort van de VAG KKL USB-kabel")
    p_bsl.add_argument("--baud", type=int, default=9600, help="Baudrate (standaard 9600)")
    p_bsl.add_argument("--timeout", type=float, default=1.0, help="Timeout in seconden")
    p_bsl.add_argument("--simulate", action="store_true", help="Gebruik ingebouwde C167CR BSL simulator")
    p_bsl.set_defaults(func=_cmd_bsl_probe)

    p_bak = sub.add_parser(
        "bsl-backup",
        help="100% read-only C167 Boot Mode Kluis-Backup van 512 KB Flash (AM29F400BB) & 1 KB EEPROM (ST95080)",
    )
    p_bak.add_argument("--port", help="COM-poort van de VAG KKL USB-kabel")
    p_bak.add_argument(
        "--target",
        choices=("both", "eeprom", "flash"),
        default="both",
        help="Wat uitlezen: both (EEPROM + Flash, standaard), eeprom (1 KB) of flash (512 KB)",
    )
    p_bak.add_argument("--baud", type=int, default=57600, help="Baudrate (57600 snel / 19200 of 10400 extra stabiel)")
    p_bak.add_argument("--single-read", action="store_true", help="Sla 2e verificatie-pass over (niet aanbevolen)")
    p_bak.add_argument("--out-dir", help="Uitvoermap voor backupbestanden (standaard me731_vault_backup_<datum>)")
    p_bak.add_argument("--simulate", action="store_true", help="Test volledig met ingebouwde C167CR BSL simulator")
    p_bak.set_defaults(func=_cmd_bsl_backup)

    p_ei = sub.add_parser("eeprom-inspect", help="Inspecteer een 1 KB ST95080 (of 512 B ST95040) EEPROM-dump")
    p_ei.add_argument("file", help="Pad naar EEPROM .bin dump")
    p_ei.add_argument("--non-blank", action="store_true", help="Verberg volledig lege (00/FF) pagina's")
    p_ei.set_defaults(func=_cmd_eeprom_inspect)

    p_ev = sub.add_parser("eeprom-virginize", help="Maak een ST95080 ME7.3.1 EEPROM-dump virgin (schrijft nieuw bestand)")
    p_ev.add_argument("file", help="Originele 1024-byte ST95080 dump")
    p_ev.add_argument("--out", required=True, help="Uitvoerbestand voor virgin EEPROM")
    p_ev.add_argument("--force", action="store_true", help="Forceer complement-update bij niet-standaard waarde")
    p_ev.add_argument("--overwrite", action="store_true", help="Overschrijf bestaand uitvoerbestand")
    p_ev.set_defaults(func=_cmd_eeprom_virginize)

    p_ed = sub.add_parser("eeprom-diff", help="Vergelijk twee EEPROM-dumps byte-voor-byte")
    p_ed.add_argument("file_a", help="Eerste EEPROM-bestand")
    p_ed.add_argument("file_b", help="Tweede EEPROM-bestand")
    p_ed.set_defaults(func=_cmd_eeprom_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
