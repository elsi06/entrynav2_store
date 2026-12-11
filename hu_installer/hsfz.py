"""Minimal BMW HSFZ client (diagnostics over IP on the ENET cable).

Only three operations are implemented: vehicle identification over UDP,
ReadDataByIdentifier (0x22) and ECUReset (0x11). No session changes, security
access, coding or flashing.
"""
from __future__ import annotations

import re
import socket
import struct
import sys
import time

DIAG_PORT = 6801
IDENT_PORT = 6811
CTRL_DIAG = 0x0001
CTRL_ACK = 0x0002
CTRL_IDENT = 0x0011
TESTER = 0xF4
HU = 0x63
MAX_FRAME = 65536
# Apple's <netinet/in.h> defines IP_BOUND_IF as 25; Python does not export it.
DARWIN_IP_BOUND_IF = 25
BROADCASTS = ("169.254.255.255", "255.255.255.255")


class HsfzError(Exception):
    pass


class NegativeResponse(HsfzError):
    def __init__(self, service: int, nrc: int):
        super().__init__(f"negative response to 0x{service:02X}: NRC 0x{nrc:02X}")
        self.service = service
        self.nrc = nrc


def frame(control: int, body: bytes = b"") -> bytes:
    return struct.pack(">IH", len(body), control) + body


def bind_interface(sock: socket.socket, interface: str | None) -> None:
    """On macOS a source bind alone does not pick the egress interface when
    several adapters own link-local routes; IP_BOUND_IF does."""
    if interface and sys.platform == "darwin":
        sock.setsockopt(socket.IPPROTO_IP, DARWIN_IP_BOUND_IF, socket.if_nametoindex(interface))


def open_tcp(host: str, port: int, source: str | None = None, interface: str | None = None,
             timeout: float = 5.0) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        bind_interface(sock, interface)
        if source:
            sock.bind((source, 0))
        sock.connect((host, port))
        return sock
    except BaseException:
        sock.close()
        raise


def _recv_exact(sock: socket.socket, length: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("no complete HSFZ response in time")
        sock.settimeout(remaining)
        try:
            part = sock.recv(length - len(data))
        except socket.timeout as exc:
            raise TimeoutError("no complete HSFZ response in time") from exc
        if not part:
            raise ConnectionError("connection closed by the vehicle")
        data.extend(part)
    return bytes(data)


def read_frame(sock: socket.socket, deadline: float) -> tuple[int, bytes]:
    length, control = struct.unpack(">IH", _recv_exact(sock, 6, deadline))
    if length > MAX_FRAME:
        raise HsfzError(f"oversize HSFZ frame ({length} bytes)")
    return control, _recv_exact(sock, length, deadline)


def request(host: str, uds: bytes, ecu: int = HU, *, port: int = DIAG_PORT, source: str | None = None,
            interface: str | None = None, timeout: float = 5.0, pending_limit: float = 30.0) -> bytes:
    """Send one UDS request on a fresh connection and return the ECU's answer.

    The answer is either the positive response (SID + 0x40 ...) or a negative
    response (7F SID NRC) other than "response pending"."""
    if not uds:
        raise ValueError("empty UDS request")
    with open_tcp(host, port, source, interface, timeout) as sock:
        sock.sendall(frame(CTRL_DIAG, bytes((TESTER, ecu)) + uds))
        start = time.monotonic()
        deadline = start + timeout
        for _ in range(256):
            control, body = read_frame(sock, deadline)
            if 0x40 <= control <= 0x4F:
                raise HsfzError(f"gateway cannot route to ECU 0x{ecu:02X} (HSFZ control 0x{control:04X})")
            if control != CTRL_DIAG or len(body) < 3 or body[0] != ecu or body[1] != TESTER:
                continue  # acknowledgement, announcement or someone else's traffic
            answer = body[2:]
            if answer[0] == 0x7F and len(answer) >= 3 and answer[1] == uds[0]:
                if answer[2] == 0x78:
                    deadline = min(time.monotonic() + timeout, start + pending_limit)
                    continue
                return answer
            if answer[0] == (uds[0] | 0x40):
                return answer
        raise HsfzError("too many unrelated frames")


def read_did(host: str, did: int, ecu: int = HU, **kwargs) -> bytes:
    answer = request(host, b"\x22" + did.to_bytes(2, "big"), ecu, **kwargs)
    if answer[0] == 0x7F:
        raise NegativeResponse(0x22, answer[2])
    if answer[:3] != b"\x62" + did.to_bytes(2, "big"):
        raise HsfzError(f"unexpected answer {answer.hex()}")
    return answer[3:]


def ecu_reset(host: str, ecu: int = HU, reset_type: int = 0x01, **kwargs) -> str:
    """Request ECUReset (default hardReset). Returns 'accepted', 'refused:0xNN'
    or 'no-answer' (the unit may restart before it answers)."""
    try:
        answer = request(host, bytes((0x11, reset_type)), ecu, **kwargs)
    except (TimeoutError, ConnectionError):
        return "no-answer"
    if answer[0] == 0x7F:
        return f"refused:0x{answer[2]:02X}"
    return "accepted" if answer[:2] == bytes((0x51, reset_type)) else f"unexpected:{answer.hex()}"


_VIN = re.compile(rb"VIN([A-HJ-NPR-Z0-9]{17})")
_DIAGADR = re.compile(rb"DIAGADR([0-9A-Fa-f]{1,4})")


def parse_identification(body: bytes) -> dict:
    vin = _VIN.search(body)
    addr = _DIAGADR.search(body)
    return {"vin": vin.group(1).decode() if vin else None,
            "diag_address": addr.group(1).decode() if addr else None,
            "raw": body[:200].decode("ascii", "replace")}


def identify(sources: list[tuple[str | None, str | None]], targets=BROADCASTS, port: int = IDENT_PORT,
             wait: float = 2.0) -> list[dict]:
    """Broadcast a vehicle identification request from each ENET source address
    and collect the gateways that answer."""
    found: dict[str, dict] = {}
    for source, interface in sources:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            bind_interface(sock, interface)
            sock.bind((source or "", 0))
            for target in targets:
                try:
                    sock.sendto(frame(CTRL_IDENT), (target, port))
                except OSError:
                    pass
            deadline = time.monotonic() + wait
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                sock.settimeout(remaining)
                try:
                    data, (address, _) = sock.recvfrom(4096)
                except (socket.timeout, TimeoutError):
                    break
                except OSError:
                    break  # e.g. Windows ICMP port unreachable reset
                if len(data) < 6:
                    continue
                length, control = struct.unpack(">IH", data[:6])
                if control != CTRL_IDENT or length == 0:
                    continue
                entry = parse_identification(data[6:6 + length])
                entry.update(gateway=address, source=source, interface=interface)
                found.setdefault(address, entry)
        finally:
            sock.close()
    return list(found.values())
