"""KWP2000 (ISO 14230) frame parsing, NRC decoding, and Alfa 156 ME7.3.1 helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Negative Response Codes (ISO 14230 + Fiat/Alfa MES 5.5.0 car-side table)
KWP_NRC_NAMES: dict[int, str] = {
    0x10: "generalReject",
    0x11: "serviceNotSupported",
    0x12: "subFunctionNotSupportedOrInvalidFormat",
    0x21: "busyRepeatRequest",
    0x22: "conditionsNotCorrectOrRequestSequenceError",
    0x23: "routineNotComplete",
    0x24: "requestSequenceError",
    0x31: "requestOutOfRange",
    0x33: "securityAccessDenied",
    0x35: "invalidKey",
    0x36: "exceedNumberOfAttempts",
    0x37: "requiredTimeDelayNotExpired",
    0x40: "downloadNotAccepted",
    0x41: "improperDownloadType",
    0x42: "canNotDownloadToSpecifiedAddress",
    0x43: "canNotDownloadNumberOfBytesRequested",
    0x50: "uploadNotAccepted",
    0x51: "improperUploadType",
    0x52: "canNotUploadFromSpecifiedAddress",
    0x53: "canNotUploadNumberOfBytesRequested",
    0x71: "transferSuspended",
    0x72: "transferAborted",
    0x74: "illegalAddressInBlockTransfer",
    0x75: "illegalByteCountInBlockTransfer",
    0x76: "illegalBlockTransferType",
    0x77: "blockTransferDataChecksumError",
    0x78: "requestCorrectlyReceivedResponsePending",
    0x79: "incorrectByteCountDuringBlockTransfer",
    0x7E: "subFunctionNotSupportedInActiveSession",
    0x7F: "serviceNotSupportedInActiveSession",
    0x81: "rpmTooHigh",
    0x82: "rpmTooLow",
    0x83: "engineIsRunning",
    0x84: "engineIsNotRunning",
    0x85: "engineRunTimeTooLow",
    0x86: "temperatureTooHigh",
    0x87: "temperatureTooLow",
    0x88: "vehicleSpeedTooHigh",
    0x89: "vehicleSpeedTooLow",
    0x8A: "throttlePedalTooHigh",
    0x8B: "throttlePedalTooLow",
    0x8C: "transmissionRangeNotInNeutral",
    0x8D: "transmissionRangeNotInGear",
    0x8F: "brakeSwitchNotClosed",
    0x90: "shifterLeverNotInPark",
    0x91: "torqueConverterClutchLocked",
    0x92: "voltageTooHigh",
    0x93: "voltageTooLow",
}

_HEX_TOKEN_RE = re.compile(r"^[0-9A-Fa-f]{2}$")
_ERROR_MARKERS = (
    "NO DATA",
    "UNABLE TO CONNECT",
    "BUS INIT: ERROR",
    "BUS INIT: ...ERROR",
    "STOPPED",
    "?",
    "ERROR",
    "FB ERROR",
    "DATA ERROR",
)


@dataclass(frozen=True, slots=True)
class KwpReply:
    """Parsed KWP2000 response from an STN/ELM adapter or raw K-Line frame."""

    ok: bool
    positive: bool
    req_sid: int
    resp_sid: int | None
    payload: bytes
    nrc: int | None
    nrc_name: str | None
    raw: str
    error: str | None = None

    @property
    def payload_hex(self) -> str:
        return self.payload.hex().upper()


@dataclass(frozen=True, slots=True)
class KwpDtc:
    """Decoded Alfa 156 KWP2000 3-byte DTC record (`04 18 00 FF 00`)."""

    code: str
    raw_hex: str
    status: int
    mil_on: bool
    state: str
    signal_flags: list[str]


def kwp_checksum(data: bytes) -> int:
    """ISO 14230 additive modulo-256 checksum."""
    return sum(data) & 0xFF


def build_kwp_frame(target: int, source: int, service_data: bytes) -> bytes:
    """Build a complete physical KWP2000 frame (header + payload + checksum)."""
    if not service_data:
        raise ValueError("KWP2000 service_data must not be empty")
    if len(service_data) <= 63:
        header = bytes([0x80 | len(service_data), target & 0xFF, source & 0xFF])
    elif len(service_data) <= 255:
        header = bytes([0x80, target & 0xFF, source & 0xFF, len(service_data)])
    else:
        raise ValueError(f"KWP2000 payload too large ({len(service_data)} bytes)")
    body = header + service_data
    return body + bytes([kwp_checksum(body)])


def extract_hex_bytes_from_elm(raw: str) -> list[bytes]:
    """Extract clean hex byte lines from an ELM327/STN response (headers off)."""
    lines: list[bytes] = []
    for raw_line in raw.replace("\r", "\n").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("SEARCHING") or upper.startswith("BUS INIT"):
            continue
        if any(marker == upper or upper.startswith(marker) for marker in _ERROR_MARKERS):
            continue
        tokens = line.split()
        if tokens and all(_HEX_TOKEN_RE.match(t) for t in tokens):
            lines.append(bytes(int(t, 16) for t in tokens))
        else:
            # Handle space-stripped hex lines (ATS0)
            compact = line.replace(" ", "")
            if len(compact) >= 2 and len(compact) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", compact):
                lines.append(bytes.fromhex(compact))
    return lines


def parse_kwp_reply(raw: str, req_sid: int) -> KwpReply:
    """Parse a KWP2000 response from ELM/STN output (ATH0).

    Handles `7F <sid> 78` (ResponsePending) lines followed by a final reply.
    """
    clean_raw = " | ".join(line.strip() for line in raw.replace("\r", "\n").splitlines() if line.strip())
    upper = raw.upper()
    frames = extract_hex_bytes_from_elm(raw)

    if not frames:
        err = "NO DATA" if "NO DATA" in upper else (clean_raw or "empty response")
        return KwpReply(
            ok=False,
            positive=False,
            req_sid=req_sid,
            resp_sid=None,
            payload=b"",
            nrc=None,
            nrc_name=None,
            raw=clean_raw,
            error=err,
        )

    pos_sid = (req_sid + 0x40) & 0xFF
    final_nrc: tuple[int, str] | None = None

    # Prefer a positive frame; skip intermediate 7F <sid> 78 ResponsePending frames
    for frame in frames:
        if len(frame) >= 1 and frame[0] == pos_sid:
            return KwpReply(
                ok=True,
                positive=True,
                req_sid=req_sid,
                resp_sid=pos_sid,
                payload=frame[1:],
                nrc=None,
                nrc_name=None,
                raw=clean_raw,
            )
        if len(frame) >= 3 and frame[0] == 0x7F and frame[1] == req_sid:
            nrc = frame[2]
            if nrc == 0x78:
                continue
            final_nrc = (nrc, KWP_NRC_NAMES.get(nrc, f"unknown_0x{nrc:02X}"))

    if final_nrc is not None:
        nrc, nrc_name = final_nrc
        return KwpReply(
            ok=True,
            positive=False,
            req_sid=req_sid,
            resp_sid=0x7F,
            payload=b"",
            nrc=nrc,
            nrc_name=nrc_name,
            raw=clean_raw,
        )

    # Check if only 0x78 ResponsePending was received
    if any(len(f) >= 3 and f[0] == 0x7F and f[1] == req_sid and f[2] == 0x78 for f in frames):
        return KwpReply(
            ok=True,
            positive=False,
            req_sid=req_sid,
            resp_sid=0x7F,
            payload=b"",
            nrc=0x78,
            nrc_name=KWP_NRC_NAMES[0x78],
            raw=clean_raw,
            error="ResponsePending only",
        )

    # Fallback: unexpected framing
    first = frames[0]
    return KwpReply(
        ok=False,
        positive=False,
        req_sid=req_sid,
        resp_sid=first[0] if first else None,
        payload=first[1:] if len(first) > 1 else b"",
        nrc=None,
        nrc_name=None,
        raw=clean_raw,
        error=f"unexpected SID 0x{first[0]:02X}" if first else "unexpected reply",
    )


def parse_kwp_source_address(raw_with_headers: str) -> str | None:
    """Extract ECU source address from an `ATH1` KWP2000 response to `0100`.

    Example: `86 F1 10 41 00 BF 9F B9 91 5E` -> `"10"`.
    """
    for frame in extract_hex_bytes_from_elm(raw_with_headers):
        if len(frame) >= 5 and (frame[0] & 0xC0) == 0x80 and frame[1] == 0xF1:
            return f"{frame[2]:02X}"
    return None


def decode_supported_pids(base_pid: int, payload: bytes) -> list[int]:
    """Decode a 4-byte OBD-II Mode 01/09 supported-PID bitmask."""
    if len(payload) < 4:
        return []
    word = int.from_bytes(payload[:4], "big")
    out: list[int] = []
    for bit in range(32):
        if word & (1 << (31 - bit)):
            out.append(base_pid + bit + 1)
    return out


def bytes_to_clean_ascii(data: bytes) -> str | None:
    """Return printable ASCII text if data looks meaningfully textual, else None."""
    stripped = data.replace(b"\x00", b"").strip()
    if not stripped:
        return None
    printable = sum(1 for b in stripped if 0x20 <= b <= 0x7E)
    if printable / len(stripped) < 0.75:
        return None
    text = "".join(chr(b) if 0x20 <= b <= 0x7E else "." for b in stripped).strip()
    return text or None


def decode_kwp_dtcs(payload: bytes) -> list[KwpDtc]:
    """Decode Alfa 156 KWP2000 `18 00 FF 00` response payload (`[count][DTC0 DTC1 status]...`)."""
    if not payload:
        return []
    count = payload[0]
    records = payload[1:]
    prefixes = ("P", "C", "B", "U")
    state_map = {
        0x00: "no_longer_detected",
        0x20: "stored",
        0x40: "intermittent",
        0x60: "present_or_fatal",
    }
    dtcs: list[KwpDtc] = []
    for i in range(count):
        off = i * 3
        if off + 3 > len(records):
            break
        b0, b1, status = records[off], records[off + 1], records[off + 2]
        prefix = prefixes[(b0 >> 6) & 0x03]
        code = f"{prefix}{b0 & 0x3F:02X}{b1:02X}"
        sig_flags: list[str] = []
        if status & 0x08:
            sig_flags.append("invalid_signal")
        if status & 0x04:
            sig_flags.append("no_signal")
        if status & 0x02:
            sig_flags.append("signal_low")
        if status & 0x01:
            sig_flags.append("signal_high")
        dtcs.append(
            KwpDtc(
                code=code,
                raw_hex=f"{b0:02X}{b1:02X}{status:02X}",
                status=status,
                mil_on=bool(status & 0x80),
                state=state_map.get(status & 0x60, "unknown"),
                signal_flags=sig_flags,
            )
        )
    return dtcs
