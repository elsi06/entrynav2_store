"""Find the ENET adapter and head-unit candidates on Windows, macOS and Linux."""
from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import sys
import time

from . import hsfz

LINK_LOCAL = ipaddress.IPv4Network("169.254.0.0/16")
DEFAULT_HU = "169.254.1.0"  # default link-local candidate of the EntryEvo; others are ARP-claimed
_IPV4 = re.compile(r"(?<![\d.])(169\.254\.\d{1,3}\.\d{1,3})(?![\d.])")


def _is_unit_address(text: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return ip in LINK_LOCAL and ip.packed[2:] not in (b"\x00\x00", b"\xff\xff")


def _run(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10, errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_ifconfig(text: str) -> list[tuple[str, str]]:
    result, name = [], None
    for line in text.splitlines():
        header = re.match(r"^([A-Za-z0-9_.-]+):? ", line)
        if header and not line[0].isspace():
            name = header.group(1).rstrip(":")
            continue
        match = re.search(r"\binet (?:addr:)?(\d+\.\d+\.\d+\.\d+)", line)
        if match and name and _is_unit_address(match.group(1)):
            result.append((name, match.group(1)))
    return result


def parse_ip_addr(text: str) -> list[tuple[str, str]]:
    result = []
    for line in text.splitlines():
        match = re.match(r"^\d+:\s+(\S+?)(?:@\S+)?\s+inet\s+(\d+\.\d+\.\d+\.\d+)/", line)
        if match and _is_unit_address(match.group(2)):
            result.append((match.group(1), match.group(2)))
    return result


def link_local_addresses() -> list[tuple[str | None, str]]:
    """Return (interface, address) pairs for local 169.254.x.x addresses."""
    if sys.platform == "darwin":
        return parse_ifconfig(_run(["ifconfig"]))
    if sys.platform.startswith("linux"):
        found = parse_ip_addr(_run(["ip", "-4", "-o", "addr", "show"]))
        return found or parse_ifconfig(_run(["ifconfig"]))
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    addresses = sorted({info[4][0] for info in infos if _is_unit_address(info[4][0])})
    if not addresses:  # Windows: getaddrinfo can miss a freshly configured APIPA address
        addresses = sorted({ip for ip in re.findall(r"169\.254\.\d+\.\d+", _run(["ipconfig"]))
                            if _is_unit_address(ip)})
    return [(None, address) for address in addresses]


def parse_neighbours(text: str) -> list[str]:
    result = []
    for line in text.splitlines():
        lower = line.lower()
        if "ff:ff:ff:ff:ff:ff" in lower or "ff-ff-ff-ff-ff-ff" in lower or "incomplete" in lower or "failed" in lower:
            continue
        for ip in _IPV4.findall(line):
            if _is_unit_address(ip) and ip not in result:
                result.append(ip)
    return result


def neighbours() -> list[str]:
    text = _run(["arp", "-a"])
    if sys.platform.startswith("linux"):
        text += "\n" + _run(["ip", "-4", "neigh", "show"])
    return parse_neighbours(text)


def ssh_banner(host: str, port: int = 22, source: str | None = None, interface: str | None = None,
               timeout: float = 3.0) -> str | None:
    try:
        with hsfz.open_tcp(host, port, source, interface, timeout) as sock:
            deadline = time.monotonic() + timeout
            data = b""
            while b"\n" not in data and len(data) < 1024:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                sock.settimeout(remaining)
                part = sock.recv(256)
                if not part:
                    return None
                data += part
    except OSError:
        return None
    line = data.split(b"\n", 1)[0].rstrip(b"\r")
    if line.startswith((b"SSH-2.0-", b"SSH-1.99-")) and all(32 <= c < 127 for c in line):
        return line.decode("ascii")
    return None


def hu_address_from_did(data: bytes) -> str | None:
    """DID 0x172A (MGU-like layout, unverified on EntryEvo): 00 + IPv4 + mask + gateway."""
    if len(data) == 13 and data[0] == 0:
        candidate = str(ipaddress.IPv4Address(data[1:5]))
        if _is_unit_address(candidate):
            return candidate
    return None
