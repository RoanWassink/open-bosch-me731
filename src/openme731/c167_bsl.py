"""Infineon C167CR Hardware Bootstrap Loader (BSL) read-only handshake probe.

Works over a dumb FTDI K-Line UART cable (VAG KKL USB, FT232R) — NOT an ELM327/OBDLink SX.
This module currently implements ONLY the read-only C167 BSL identification handshake:
  1. Power ECU ON with Connector A Pin 20 tied to GND (C167 P0L.4 = 0 at reset).
  2. Send a single 0x00 auto-baud byte at 9600 baud (8N1).
  3. Strip the half-duplex K-Line echo (0x00).
  4. Read the 1-byte C167 mask-ROM silicon identification byte:
       - 0xD5 -> Infineon C167CR / C167CS / C167SR (standard Bosch ME7.3.1)
       - 0xC5 -> C167 / C166 derivative
       - 0x55 -> legacy C166

No flash or EEPROM write routines are shipped until verified on a test-bench ME7.3.1 ECU.
"""

from __future__ import annotations

from dataclasses import dataclass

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
        # Non-echo interface (full duplex bench) returned chip ID directly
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

    # 2 bytes received: expected [0x00 echo, chip_id]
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
