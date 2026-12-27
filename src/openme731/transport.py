"""Serial transports (OBDLink SX / ELM327 AT transport, raw FTDI VAG KKL K-Line) and ME7.3.1 simulators."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class PortInfo:
    device: str
    description: str
    hwid: str
    score: int
    likely_role: str


def list_serial_ports() -> list[PortInfo]:
    """List available serial ports, scored so OBDLink SX and FTDI VAG KKL adapters come first."""
    from serial.tools import list_ports

    ports: list[PortInfo] = []
    for p in list_ports.comports():
        desc = p.description or ""
        hwid = p.hwid or ""
        blob = f"{desc} {hwid} {p.manufacturer or ''}".upper()
        score = 0
        role = "serial"
        if "OBDLINK" in blob or "STN" in blob:
            score += 100
            role = "OBDLink SX / STN (KWP2000/CAN)"
        elif "0403:6015" in blob:
            score += 70
            role = "FTDI FT-X (OBDLink SX / USB serial)"
        elif "0403:6001" in blob or "FTDI" in blob:
            score += 60
            role = "FTDI FT232R (VAG KKL / Boot Mode or ELM)"
        elif "CH340" in blob or "1A86:7523" in blob:
            score += 30
            role = "CH340 USB-Serial (KKL/ELM)"
        if "USB" in blob:
            score += 10
        if "BLUETOOTH" in blob:
            score -= 20
        ports.append(PortInfo(device=p.device, description=desc, hwid=hwid, score=score, likely_role=role))

    ports.sort(key=lambda x: (-x.score, x.device))
    return ports


class Transport(ABC):
    """Abstract AT/OBD command transport (OBDLink SX / STN11xx / ELM327)."""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def exchange(self, cmd: str, timeout_s: float = 2.0) -> str: ...


class SerialTransport(Transport):
    """pyserial AT-command transport for OBDLink SX (STN1110/1130) & ELM327 USB adapters."""

    def __init__(
        self,
        port: str | None = None,
        baud_candidates: tuple[int, ...] = (115200, 38400, 500000),
    ) -> None:
        self._requested_port = port
        self._baud_candidates = baud_candidates
        self._ser: Any = None
        self._active_port = port or ""
        self._active_baud = 0

    @property
    def name(self) -> str:
        if self._active_port and self._active_baud:
            return f"{self._active_port}@{self._active_baud}"
        return self._requested_port or "auto"

    def open(self) -> None:
        import serial

        port = self._requested_port
        if not port:
            found = list_serial_ports()
            if not found:
                raise RuntimeError(
                    "Geen seriële COM-poort gevonden. Sluit de OBDLink SX USB-kabel aan en probeer opnieuw."
                )
            port = found[0].device

        last_err: Exception | None = None
        for baud in self._baud_candidates:
            ser = None
            try:
                ser = serial.Serial(port=port, baudrate=baud, timeout=0.25, write_timeout=1.0)
                time.sleep(0.15)
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                ser.write(b"\rATZ\r")
                ser.flush()
                reply = self._read_until_prompt(ser, timeout_s=2.0)
                if "ELM" in reply.upper() or "STN" in reply.upper() or ">" in reply:
                    self._ser = ser
                    self._active_port = port
                    self._active_baud = baud
                    return
                ser.write(b"ATI\r")
                ser.flush()
                reply = self._read_until_prompt(ser, timeout_s=1.2)
                if "ELM" in reply.upper() or "STN" in reply.upper():
                    self._ser = ser
                    self._active_port = port
                    self._active_baud = baud
                    return
                ser.close()
            except Exception as exc:
                last_err = exc
                if ser is not None:
                    try:
                        ser.close()
                    except Exception:
                        pass

        raise RuntimeError(
            f"Kon geen ELM327/STN-adapter bereiken op {port} (geprobeerde bauds: {self._baud_candidates}): {last_err}"
        )

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    def exchange(self, cmd: str, timeout_s: float = 2.0) -> str:
        if self._ser is None:
            raise RuntimeError("SerialTransport is not open")
        self._ser.reset_input_buffer()
        self._ser.write((cmd.strip() + "\r").encode("ascii"))
        self._ser.flush()
        return self._read_until_prompt(self._ser, timeout_s=timeout_s)

    @staticmethod
    def _read_until_prompt(ser: Any, timeout_s: float) -> str:
        deadline = time.monotonic() + timeout_s
        buf = bytearray()
        while time.monotonic() < deadline:
            waiting = ser.in_waiting
            chunk = ser.read(waiting or 1)
            if chunk:
                buf.extend(chunk)
                if b">" in chunk:
                    break
        text = buf.decode("ascii", errors="ignore")
        if ">" in text:
            text = text.split(">", 1)[0]
        return text.strip()


class RawByteLink(ABC):
    """Abstract raw byte link for dumb FTDI K-Line cables (VAG KKL USB / C167 BSL)."""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    def open(self, baudrate: int = 9600) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def purge(self) -> None: ...

    @abstractmethod
    def write(self, data: bytes) -> None: ...

    @abstractmethod
    def read_exact(self, count: int, timeout_s: float = 1.0) -> bytes: ...


class RawKlineTransport(RawByteLink):
    """Direct FTDI UART transport for VAG KKL USB cables (C167 Boot Mode / raw K-Line)."""

    def __init__(self, port: str) -> None:
        self._port = port
        self._ser: Any = None
        self._baud = 9600

    @property
    def name(self) -> str:
        return f"KKL:{self._port}@{self._baud}"

    def open(self, baudrate: int = 9600) -> None:
        import serial

        self._baud = baudrate
        self._ser = serial.Serial(
            port=self._port,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.05,
            write_timeout=1.0,
        )
        # Keep DTR/RTS inactive/known on typical FT232R KKL transceivers
        try:
            self._ser.dtr = False
            self._ser.rts = False
        except Exception:
            pass
        time.sleep(0.05)
        self.purge()

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    def purge(self) -> None:
        if self._ser is None:
            return
        self._ser.reset_input_buffer()
        self._ser.reset_output_buffer()

    def write(self, data: bytes) -> None:
        if self._ser is None:
            raise RuntimeError("RawKlineTransport is not open")
        self._ser.write(data)
        self._ser.flush()

    def read_exact(self, count: int, timeout_s: float = 1.0) -> bytes:
        if self._ser is None:
            raise RuntimeError("RawKlineTransport is not open")
        deadline = time.monotonic() + timeout_s
        out = bytearray()
        while len(out) < count and time.monotonic() < deadline:
            chunk = self._ser.read(count - len(out))
            if chunk:
                out.extend(chunk)
        return bytes(out)


class MockME731Transport(Transport):
    """Realistic Bosch Motronic ME7.3.1 (Alfa Romeo 156 GTA 3.2 V6) + OBDLink SX simulator."""

    def __init__(self, *, allow_mem_read: bool = False, allow_prog_session: bool = True) -> None:
        self._open = False
        self._headers = False
        self._physical = False
        self._session = 0x81
        self._seed_counter = 0
        self._allow_mem_read = allow_mem_read
        self._allow_prog_session = allow_prog_session

    @property
    def name(self) -> str:
        return "SIMULATOR(Alfa156GTA_ME7.3.1)"

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def exchange(self, cmd: str, timeout_s: float = 2.0) -> str:
        if not self._open:
            raise RuntimeError("MockME731Transport is not open")
        c = cmd.strip().upper().replace(" ", "")

        # Adapter AT / ST commands
        if c == "ATZ":
            self._headers = False
            self._physical = False
            self._session = 0x81
            return "ELM327 v1.4b"
        if c == "ATI":
            return "ELM327 v1.4b"
        if c == "STI":
            return "STN1130 v5.10.1"
        if c == "ATRV":
            return "12.6V"
        if c == "ATDP":
            return "ISO 14230-4 (KWP FAST)"
        if c == "ATDPN":
            return "5"
        if c == "ATH1":
            self._headers = True
            return "OK"
        if c == "ATH0":
            self._headers = False
            return "OK"
        if c == "ATPC":
            self._physical = False
            self._session = 0x81
            return "OK"
        if c == "ATFI":
            self._physical = True
            return "BUS INIT: OK"
        if c == "ATSI":
            self._physical = True
            return "BUS INIT: OK"
        if c.startswith("AT") or c.startswith("ST"):
            return "OK"

        # StopCommunication
        if c == "82":
            self._physical = False
            self._session = 0x81
            return "C2"

        # Functional OBD-II Mode 01 / 09
        if c == "0100":
            if self._headers:
                return "86 F1 10 41 00 BF 9F B9 91 5E"
            return "41 00 BF 9F B9 91"
        if c == "0120":
            return "41 20 00 00 00 00"
        if c == "0900":
            return "NO DATA"

        # Physical KWP2000 services
        if c == "3E":
            return "7E"
        if c == "8300":
            return "C3 00 01 32 00 14 02"

        if c.startswith("1A") and len(c) == 4:
            opt = c[2:]
            id_map: dict[str, bytes] = {
                "80": b"0261207609 1037366559 ",
                "91": b"55188321   ",
                "92": b"0261207609",
                "94": b"1037366559",
                "97": bytes.fromhex("7C86190205"),
                "99": b"20030415",
            }
            if opt in id_map:
                return f"5A {opt} " + " ".join(f"{b:02X}" for b in id_map[opt])
            return "7F 1A 12"

        if c.startswith("10") and len(c) == 4:
            sub = int(c[2:], 16)
            if sub in (0x81, 0x86, 0x89):
                self._session = sub
                return f"50 {sub:02X}"
            if sub == 0x85:
                if self._allow_prog_session:
                    self._session = 0x85
                    return "50 85"
                return "7F 10 22"
            return "7F 10 12"

        if c.startswith("27") and len(c) == 4:
            lvl = int(c[2:], 16)
            if lvl in (0x01, 0x03) and (lvl == 0x01 or self._session == 0x85):
                self._seed_counter += 1
                s = (0x4A1B + self._seed_counter * 0x1357) & 0xFFFF
                return f"67 {lvl:02X} {(s >> 8) & 0xFF:02X} {s & 0xFF:02X}"
            if lvl == 0x05 and self._session == 0x85:
                self._seed_counter += 1
                s = (0x9102 + self._seed_counter * 0x0241) & 0xFFFF
                return f"67 05 {(s >> 8) & 0xFF:02X} {s & 0xFF:02X}"
            return "7F 27 12"

        if c.startswith("23") and len(c) == 10:
            if self._allow_mem_read:
                return "63 DE AD BE EF"
            return "7F 23 33"

        if c == "1800FF00":
            return "58 00"

        if c.startswith("21") and len(c) == 4:
            lid = int(c[2:], 16)
            if lid in (0x01, 0x30, 0x31):
                return f"61 {lid:02X} 00 12 34 56"
            return "7F 21 12"

        if c == "1101":
            self._session = 0x81
            return "51 01"

        return f"7F {c[:2]} 11"


class MockC167BslTransport(RawByteLink):
    """Realistic Infineon C167CR Boot Mode simulator (half-duplex K-Line echo + 0xD5 ID)."""

    def __init__(self, *, chip_id: int | None = 0xD5, echo: bool = True) -> None:
        self._chip_id = chip_id
        self._echo = echo
        self._open = False
        self._rx = bytearray()

    @property
    def name(self) -> str:
        return "SIMULATOR(C167CR_BSL)"

    def open(self, baudrate: int = 9600) -> None:
        self._open = True
        self._rx.clear()

    def close(self) -> None:
        self._open = False

    def purge(self) -> None:
        self._rx.clear()

    def write(self, data: bytes) -> None:
        if not self._open:
            raise RuntimeError("MockC167BslTransport is not open")
        if self._echo:
            self._rx.extend(data)
        if data == b"\x00" and self._chip_id is not None:
            self._rx.append(self._chip_id)

    def read_exact(self, count: int, timeout_s: float = 1.0) -> bytes:
        if not self._open:
            raise RuntimeError("MockC167BslTransport is not open")
        out = bytes(self._rx[:count])
        del self._rx[:count]
        return out
