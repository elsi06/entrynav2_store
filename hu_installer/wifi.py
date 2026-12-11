"""Home Wi-Fi profiles in the format of tools/mini_extensions/wifi.sh.

The head unit stores /var/local/data/mini-extensions/<SSID as hex> containing
the 64-digit WPA-PSK, and an empty auto/<SSID as hex> to connect automatically.
The PSK is derived here, so the passphrase itself never leaves this computer."""
from __future__ import annotations

import hashlib
import re


def ssid_hex(ssid: str) -> str:
    raw = ssid.encode("utf-8")
    if not 1 <= len(raw) <= 32:
        raise ValueError("The network name must be 1 to 32 bytes long")
    return raw.hex()


def derive_psk(ssid: str, passphrase: str) -> str:
    """WPA2-Personal key: PBKDF2-HMAC-SHA1(passphrase, SSID, 4096, 32 bytes).
    A 64-digit hexadecimal value is taken as the raw key."""
    if re.fullmatch(r"[0-9A-Fa-f]{64}", passphrase):
        return passphrase.lower()
    if not 8 <= len(passphrase) <= 63 or any(not 32 <= ord(c) <= 126 for c in passphrase):
        raise ValueError("The Wi-Fi password must be 8 to 63 printable ASCII characters")
    key = hashlib.pbkdf2_hmac("sha1", passphrase.encode("ascii"), ssid.encode("utf-8"), 4096, 32)
    return key.hex()


def profile_payload(ssid: str, passphrase: str, auto: bool) -> bytes:
    """One line read by the remote script from its standard input."""
    return f"{ssid_hex(ssid)} {derive_psk(ssid, passphrase)} {'auto' if auto else 'manual'}\n".encode("ascii")
