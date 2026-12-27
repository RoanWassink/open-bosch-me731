"""Infineon C167CR Hardware Bootstrap Loader (BSL) probe & clean-room Read-Only Backup tool.

Works over a dumb FTDI K-Line UART cable (VAG KKL USB, FT232R) — NOT an ELM327/OBDLink SX.
This module is 100% READ-ONLY:
  - `probe_c167_bsl`: verifies C167 Boot Mode handshake (`0x00` -> `0xD5`).
  - `C167BootSession`: uploads the clean-room, strictly read-only Stage 1 (32 B) + Stage 2
    C167 agent (`openme731.c167_agent`) and reads:
      * 512 KB external AM29F400BB Flash (`0x800000..0x87FFFF`) with per-chunk XOR + retry.
      * 1 KB external ST95080 SPI EEPROM (`CS = P4.7`) with per-chunk XOR + retry.
  - `run_bootmode_backup`: high-level double-read SHA-256 verified Vault Backup workflow.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from openme731.c167_agent import (
    AGENT_MAGIC,
    AGENT_TRAILER,
    CMD_PING,
    CMD_READ_EE_SR,
    CMD_READ_EEPROM,
    CMD_READ_MEM,
    CMD_RESET,
    ME731_EEPROM_SIZE,
    ME731_FLASH_BASE,
    ME731_FLASH_SIZE,
    STAGE1_LOADER,
    STAGE2_RO_AGENT,
)
from openme731.eeprom import inspect_eeprom
from openme731.transport import RawByteLink

C167_CHIP_IDS: dict[int, str] = {
    0xD5: "Infineon C167CR / C167CS / C167SR (Bosch ME7.3.1)",
    0xC5: "Infineon C167 / C166 derivative (0xC5)",
    0x55: "Siemens C166 / pre-C167 (0x55)",
}


@dataclass(frozen=True, slots=True)
class BslProbeResult:
    ok: bool
    baudrate: int
    echo_received: bool
    chip_id: int | None
    chip_name: str | None
    raw_rx_hex: str
    message: str


@dataclass(frozen=True, slots=True)
class BslConnectInfo:
    baudrate: int
    echo_received: bool
    chip_id: int
    chip_name: str
    idchip: int
    stage1_bytes: int
    stage2_bytes: int


@dataclass(frozen=True, slots=True)
class BootBackupResult:
    ok: bool
    target: str
    double_read: bool
    baudrate: int
    chip_id: int | None
    idchip_hex: str | None
    eeprom_sr_hex: str | None
    eeprom_sha256: str | None
    eeprom_double_verified: bool
    eeprom_path: str | None
    eeprom_summary: dict[str, object] | None
    flash_sha256: str | None
    flash_double_verified: bool
    flash_path: str | None
    manifest_path: str | None
    duration_s: float
    message: str


def _xor_bytes(data: bytes) -> int:
    acc = 0
    for b in data:
        acc ^= b
    return acc


def probe_c167_bsl(link: RawByteLink, baudrate: int = 9600, timeout_s: float = 1.0) -> BslProbeResult:
    """Send the single 0x00 auto-baud byte and check for the C167 BSL chip-ID reply."""
    link.open(baudrate=baudrate)
    try:
        link.purge()
        link.write(b"\x00")
        # Expect up to 2 bytes on a half-duplex K-Line cable: [echo 0x00, chip_id]
        rx = link.read_exact(2, timeout_s=timeout_s)
    finally:
        link.close()

    raw_hex = rx.hex().upper()
    if not rx:
        return BslProbeResult(
            ok=False,
            baudrate=baudrate,
            echo_received=False,
            chip_id=None,
            chip_name=None,
            raw_rx_hex=raw_hex,
            message=(
                "Geen enkele byte (zelfs geen K-Line echo) ontvangen. "
                "Controleer of dit de VAG KKL USB-kabel is, de 12V-voeding op de kabel/ECU staat, "
                "en K-Line (A53) + GND goed zijn aangesloten."
            ),
        )

    if len(rx) == 1:
        if rx[0] == 0x00:
            return BslProbeResult(
                ok=False,
                baudrate=baudrate,
                echo_received=True,
                chip_id=None,
                chip_name=None,
                raw_rx_hex=raw_hex,
                message=(
                    "K-Line echo (0x00) ontvangen, maar geen C167 Boot Mode ID. "
                    "De kabel werkt, maar de ECU staat NIET in Boot Mode: "
                    "schakel 12V uit, houd Connector A Pin 20 aan GND, zet 12V aan en probeer opnieuw."
                ),
            )
        chip_id = rx[0]
        chip_name = C167_CHIP_IDS.get(chip_id)
        if chip_name:
            return BslProbeResult(
                ok=True,
                baudrate=baudrate,
                echo_received=False,
                chip_id=chip_id,
                chip_name=chip_name,
                raw_rx_hex=raw_hex,
                message=f"C167 Boot Mode actief! Chip ID 0x{chip_id:02X}: {chip_name}",
            )
        return BslProbeResult(
            ok=False,
            baudrate=baudrate,
            echo_received=False,
            chip_id=chip_id,
            chip_name=None,
            raw_rx_hex=raw_hex,
            message=f"Onverwachte byte ontvangen (0x{chip_id:02X}) zonder echo.",
        )

    echo_ok = rx[0] == 0x00
    chip_id = rx[1]
    chip_name = C167_CHIP_IDS.get(chip_id)
    if echo_ok and chip_name:
        return BslProbeResult(
            ok=True,
            baudrate=baudrate,
            echo_received=True,
            chip_id=chip_id,
            chip_name=chip_name,
            raw_rx_hex=raw_hex,
            message=f"C167 Boot Mode actief! Chip ID 0x{chip_id:02X}: {chip_name}",
        )

    return BslProbeResult(
        ok=False,
        baudrate=baudrate,
        echo_received=echo_ok,
        chip_id=chip_id,
        chip_name=chip_name,
        raw_rx_hex=raw_hex,
        message=f"Onverwacht antwoord op 0x00: {raw_hex} (verwacht 00D5 voor C167CR).",
    )


class C167BootSession:
    """Strictly read-only C167CR Boot Mode session over a dumb FTDI K-Line link."""

    def __init__(self, link: RawByteLink, *, baudrate: int = 57600, timeout_s: float = 1.5) -> None:
        self._link = link
        self._baudrate = baudrate
        self._timeout_s = timeout_s
        self._echo = True
        self._connected = False
        self.info: BslConnectInfo | None = None

    def _write_and_strip_echo(self, data: bytes, chunk_bytes: int = 16) -> None:
        """Write bytes in small bursts and verify/strip half-duplex K-Line echo."""
        for off in range(0, len(data), chunk_bytes):
            part = data[off : off + chunk_bytes]
            self._link.write(part)
            if self._echo:
                echo = self._link.read_exact(len(part), timeout_s=self._timeout_s)
                if echo != part:
                    raise RuntimeError(
                        f"K-Line echo mismatch bij offset {off}: verzonden={part.hex().upper()}, "
                        f"ontvangen={echo.hex().upper() or '(leeg)'}"
                    )

    def connect(self, on_status: Callable[[str], None] | None = None) -> BslConnectInfo:
        """Perform 0x00 handshake, upload Stage 1 (32 B) + Stage 2 read-only agent, verify Ready Banner."""
        if on_status:
            on_status(f"Verbinden in C167 Boot Mode op {self._baudrate} baud...")
        self._link.open(baudrate=self._baudrate)
        try:
            self._link.purge()
            self._link.write(b"\x00")
            rx = self._link.read_exact(2, timeout_s=self._timeout_s)
            if not rx:
                raise RuntimeError(
                    "Geen K-Line echo of C167 ID ontvangen. Controleer VAG KKL-kabel, 12V-voeding en K-Line."
                )
            if len(rx) == 1:
                if rx[0] == 0x00:
                    raise RuntimeError(
                        "K-Line echo (0x00) ontvangen, maar ECU staat NIET in Boot Mode "
                        "(Pin 20 aan GND vóór contact AAN!)."
                    )
                self._echo = False
                chip_id = rx[0]
            else:
                if rx[0] != 0x00:
                    raise RuntimeError(f"Onverwachte echo/reply op 0x00: {rx.hex().upper()}")
                self._echo = True
                chip_id = rx[1]

            if chip_id != 0xD5:
                raise RuntimeError(
                    f"Onverwacht C167 Chip ID 0x{chip_id:02X} (verwacht 0xD5 voor Bosch ME7.3.1 C167CR)."
                )

            if on_status:
                on_status("C167CR (0xD5) herkend — Stage 1 & 2 read-only agent uploaden...")

            # Upload 32-byte primary loader to 0xFA40
            self._write_and_strip_echo(STAGE1_LOADER, chunk_bytes=16)
            # Short pause so C167 mask ROM jumps to 0xFA40 and arms S0RIC
            time.sleep(0.015)

            # Upload Stage 2 read-only agent to 0xFA60
            self._write_and_strip_echo(STAGE2_RO_AGENT, chunk_bytes=32)

            # Expect 4-byte Ready Banner: 'O', '7', IDCHIP_LO, IDCHIP_HI
            banner = self._link.read_exact(4, timeout_s=max(2.0, self._timeout_s))
            if len(banner) != 4 or banner[:2] != AGENT_MAGIC:
                raise RuntimeError(
                    f"Stage 2 read-only agent antwoordde niet met 'O7' banner (ontvangen: {banner.hex().upper() or 'leeg'})."
                )
            idchip = banner[2] | (banner[3] << 8)
            info = BslConnectInfo(
                baudrate=self._baudrate,
                echo_received=self._echo,
                chip_id=chip_id,
                chip_name=C167_CHIP_IDS[chip_id],
                idchip=idchip,
                stage1_bytes=len(STAGE1_LOADER),
                stage2_bytes=len(STAGE2_RO_AGENT),
            )
            self.info = info
            self._connected = True
            return info
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self._connected = False
        self._link.close()

    def __enter__(self) -> C167BootSession:
        self.connect()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def ping(self) -> bool:
        if not self._connected:
            raise RuntimeError("C167BootSession is niet verbonden")
        self._write_and_strip_echo(bytes([CMD_PING]))
        reply = self._link.read_exact(2, timeout_s=self._timeout_s)
        return reply == AGENT_MAGIC

    def read_eeprom_status(self) -> int:
        if not self._connected:
            raise RuntimeError("C167BootSession is niet verbonden")
        self._write_and_strip_echo(bytes([CMD_READ_EE_SR]))
        reply = self._link.read_exact(2, timeout_s=self._timeout_s)
        if len(reply) != 2 or reply[1] != AGENT_TRAILER:
            raise RuntimeError(f"Ongeldig ST95080 RDSR-antwoord: {reply.hex().upper() or 'leeg'}")
        return reply[0]

    def read_memory(
        self,
        start_addr: int = ME731_FLASH_BASE,
        length: int = ME731_FLASH_SIZE,
        *,
        chunk_size: int = 1024,
        retries: int = 3,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> bytes:
        """Read external/internal C167 memory read-only with per-chunk XOR checksum & retry."""
        if not self._connected:
            raise RuntimeError("C167BootSession is niet verbonden")
        if length <= 0 or chunk_size <= 0 or chunk_size > 4096:
            raise ValueError("Ongeldige lengte of chunk_size")

        out = bytearray()
        while len(out) < length:
            addr = start_addr + len(out)
            n = min(chunk_size, length - len(out))
            req = bytes(
                [
                    CMD_READ_MEM,
                    addr & 0xFF,
                    (addr >> 8) & 0xFF,
                    (addr >> 16) & 0xFF,
                    n & 0xFF,
                    (n >> 8) & 0xFF,
                ]
            )
            chunk = self._read_checked_block(req, expected_len=n, retries=retries, label=f"Flash 0x{addr:06X}")
            out.extend(chunk)
            if progress_cb:
                progress_cb(len(out), length)
        return bytes(out)

    def read_eeprom(
        self,
        length: int = ME731_EEPROM_SIZE,
        *,
        chunk_size: int = 128,
        retries: int = 3,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> bytes:
        """Read ST95080 SPI EEPROM (CS = P4.7) read-only with per-chunk XOR checksum & retry."""
        if not self._connected:
            raise RuntimeError("C167BootSession is niet verbonden")
        if length <= 0 or chunk_size <= 0 or chunk_size > 1024:
            raise ValueError("Ongeldige EEPROM-lengte of chunk_size")

        out = bytearray()
        while len(out) < length:
            off = len(out)
            n = min(chunk_size, length - off)
            req = bytes(
                [
                    CMD_READ_EEPROM,
                    off & 0xFF,
                    (off >> 8) & 0xFF,
                    n & 0xFF,
                    (n >> 8) & 0xFF,
                ]
            )
            chunk = self._read_checked_block(req, expected_len=n, retries=retries, label=f"EEPROM 0x{off:04X}")
            out.extend(chunk)
            if progress_cb:
                progress_cb(len(out), length)
        return bytes(out)

    def software_reset(self) -> bool:
        if not self._connected:
            return False
        self._write_and_strip_echo(bytes([CMD_RESET]))
        reply = self._link.read_exact(1, timeout_s=self._timeout_s)
        return reply == bytes([AGENT_TRAILER])

    def _read_checked_block(self, req: bytes, *, expected_len: int, retries: int, label: str) -> bytes:
        # Scale timeout generously for chunk transfer at active baud rate (10 bits/byte + 1.5s margin)
        transfer_s = (expected_len * 10.0) / max(1200, self._baudrate)
        chunk_timeout = max(self._timeout_s, transfer_s * 2.5 + 1.0)
        last_err: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                self._link.purge()
                self._write_and_strip_echo(req, chunk_bytes=len(req))
                raw = self._link.read_exact(expected_len + 2, timeout_s=chunk_timeout)
                if len(raw) != expected_len + 2:
                    raise RuntimeError(f"Onvolledig blok ({len(raw)}/{expected_len + 2} bytes)")
                payload = raw[:expected_len]
                rx_xor = raw[expected_len]
                trailer = raw[expected_len + 1]
                calc_xor = _xor_bytes(payload)
                if trailer != AGENT_TRAILER:
                    raise RuntimeError(f"Ongeldige trailer 0x{trailer:02X} (verwacht 0x55)")
                if rx_xor != calc_xor:
                    raise RuntimeError(f"XOR-checksum fout (ontvangen 0x{rx_xor:02X}, berekend 0x{calc_xor:02X})")
                return payload
            except Exception as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(0.05)

        raise RuntimeError(f"{label} lezen mislukt na {retries} pogingen: {last_err}")


def _is_uniform_bytes(data: bytes) -> bool:
    if not data:
        return True
    first = data[0]
    return all(b == first for b in data)


def run_bootmode_backup(
    link: RawByteLink,
    *,
    out_dir: Path,
    target: str = "both",
    baudrate: int = 57600,
    double_read: bool = True,
    flash_size: int = ME731_FLASH_SIZE,
    eeprom_size: int = ME731_EEPROM_SIZE,
    status_cb: Callable[[str], None] | None = None,
    progress_cb: Callable[[str, int, int], None] | None = None,
) -> BootBackupResult:
    """Run a 100% read-only, SHA-256 double-read verified ME7.3.1 Boot Mode Vault Backup."""
    if target not in ("eeprom", "flash", "both"):
        raise ValueError(f"Ongeldig target: {target!r} (kies 'eeprom', 'flash' of 'both')")

    t0 = time.monotonic()
    session = C167BootSession(link, baudrate=baudrate)
    info: BslConnectInfo | None = None
    ee_sr: int | None = None
    ee_bytes: bytes | None = None
    ee_sha: str | None = None
    ee_verified = False
    ee_summary: dict[str, object] | None = None
    ee_path: Path | None = None
    fl_bytes: bytes | None = None
    fl_sha: str | None = None
    fl_verified = False
    fl_path: Path | None = None

    try:
        info = session.connect(on_status=status_cb)
        if status_cb:
            status_cb(f"Agent actief! C167 IDCHIP=0x{info.idchip:04X} ({info.baudrate} baud)")

        if target in ("eeprom", "both"):
            ee_sr = session.read_eeprom_status()
            if status_cb:
                status_cb(f"ST95080 Status Register = 0x{ee_sr:02X} — EEPROM pass 1/2 lezen...")
            pass1 = session.read_eeprom(
                length=eeprom_size,
                progress_cb=(lambda d, t: progress_cb("EEPROM 1/2" if double_read else "EEPROM", d, t))
                if progress_cb
                else None,
            )
            sha1 = hashlib.sha256(pass1).hexdigest()
            if double_read:
                if status_cb:
                    status_cb("EEPROM pass 2/2 verificatie lezen...")
                pass2 = session.read_eeprom(
                    length=eeprom_size,
                    progress_cb=(lambda d, t: progress_cb("EEPROM 2/2", d, t)) if progress_cb else None,
                )
                sha2 = hashlib.sha256(pass2).hexdigest()
                if sha1 != sha2:
                    raise RuntimeError(
                        f"EEPROM double-read verificatie MISLUKT! Pass 1 ({sha1[:12]}) != Pass 2 ({sha2[:12]}). "
                        "Controleer kabel/voeding en probeer opnieuw."
                    )
                ee_verified = True
            ee_bytes = pass1
            ee_sha = sha1
            ee_info = inspect_eeprom(ee_bytes)
            ee_summary = {
                "chip_guess": ee_info.chip_guess,
                "bosch_hw": ee_info.identity.bosch_hw,
                "bosch_sw": ee_info.identity.bosch_sw,
                "alfa_drawing": ee_info.identity.alfa_drawing,
                "iso_code": ee_info.identity.iso_code_hex,
                "virgin_status": ee_info.virgin_status,
                "valid_cs_pages": ee_info.valid_cs_pages,
            }

        if target in ("flash", "both"):
            if status_cb:
                status_cb(f"AM29F400BB Flash ({flash_size // 1024} KB) pass 1/{2 if double_read else 1} lezen...")
            pass1 = session.read_memory(
                start_addr=ME731_FLASH_BASE,
                length=flash_size,
                progress_cb=(lambda d, t: progress_cb("Flash 1/2" if double_read else "Flash", d, t))
                if progress_cb
                else None,
            )
            if _is_uniform_bytes(pass1):
                raise RuntimeError(
                    f"Flash-dump bevat alleen uniforme bytes (0x{pass1[0]:02X}) — "
                    "externe flash AM29F400BB niet gelezen! Controleer voeding/Boot Mode."
                )
            sha1 = hashlib.sha256(pass1).hexdigest()
            if double_read:
                if status_cb:
                    status_cb(f"AM29F400BB Flash ({flash_size // 1024} KB) pass 2/2 verificatie lezen...")
                pass2 = session.read_memory(
                    start_addr=ME731_FLASH_BASE,
                    length=flash_size,
                    progress_cb=(lambda d, t: progress_cb("Flash 2/2", d, t)) if progress_cb else None,
                )
                sha2 = hashlib.sha256(pass2).hexdigest()
                if sha1 != sha2:
                    raise RuntimeError(
                        f"Flash double-read verificatie MISLUKT! Pass 1 ({sha1[:12]}) != Pass 2 ({sha2[:12]}). "
                        "Probeer een lagere baudrate (bijv. 19200)."
                    )
                fl_verified = True
            fl_bytes = pass1
            fl_sha = sha1

        # Save verified vault backup files
        out_dir.mkdir(parents=True, exist_ok=True)
        if ee_bytes is not None:
            ee_path = out_dir / "me731_eeprom_1k.bin"
            ee_path.write_bytes(ee_bytes)
        if fl_bytes is not None:
            fl_path = out_dir / "me731_flash_512k.bin"
            fl_path.write_bytes(fl_bytes)

        duration_s = round(time.monotonic() - t0, 1)
        manifest_path = out_dir / "backup_manifest.json"
        manifest = {
            "tool": "openme731_bsl_backup",
            "read_only": True,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "target": target,
            "double_read": double_read,
            "baudrate": info.baudrate,
            "chip_id_hex": f"0x{info.chip_id:02X}",
            "idchip_hex": f"0x{info.idchip:04X}",
            "eeprom_sr_hex": f"0x{ee_sr:02X}" if ee_sr is not None else None,
            "eeprom_sha256": ee_sha,
            "eeprom_double_verified": ee_verified,
            "eeprom_file": ee_path.name if ee_path else None,
            "eeprom_summary": ee_summary,
            "flash_sha256": fl_sha,
            "flash_double_verified": fl_verified,
            "flash_file": fl_path.name if fl_path else None,
            "flash_bytes": len(fl_bytes) if fl_bytes is not None else 0,
            "duration_s": duration_s,
        }
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        return BootBackupResult(
            ok=True,
            target=target,
            double_read=double_read,
            baudrate=info.baudrate,
            chip_id=info.chip_id,
            idchip_hex=f"0x{info.idchip:04X}",
            eeprom_sr_hex=f"0x{ee_sr:02X}" if ee_sr is not None else None,
            eeprom_sha256=ee_sha,
            eeprom_double_verified=ee_verified,
            eeprom_path=str(ee_path) if ee_path else None,
            eeprom_summary=ee_summary,
            flash_sha256=fl_sha,
            flash_double_verified=fl_verified,
            flash_path=str(fl_path) if fl_path else None,
            manifest_path=str(manifest_path),
            duration_s=duration_s,
            message="Kluis-backup geslaagd en geverifieerd!" if double_read else "Backup geslaagd (enkele read).",
        )
    finally:
        session.close()


def backup_result_to_dict(res: BootBackupResult) -> dict[str, object]:
    return asdict(res)
