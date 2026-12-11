"""Verify Store signatures (RSA PKCS#1 v1.5 with SHA-256) with the standard library only.

The head unit verifies every release again with openssl; this early check
stops a damaged or foreign download before anything reaches the car."""
from __future__ import annotations

import base64
import hashlib
import hmac

# Same key as hu_store/store-release-key.pem (checked by the tests).
STORE_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAuTbCQGjFH2K4nrTpucFB
PaoSE0pxpvjKY8cIM+pZGhksx5yQVM39l3DbohTIliUHBTKkiToJWtNjwdByD4kS
ZC08npZGtU/JlVc6e43zp/BAoRDFHTP/nvHX80GoLs3p+TTUTXLGd4/uriR45bi6
32KkNKCsfnnIsbs3WeU2+ibho8Z5ZsH5dptud7bREVmuek00SWTzC660GQ6ooJVb
hr4Nh9UbrI0IsgMsJV8ihhhIKRfbb94Qk8LIGAs/G7huzM/zQrN54og9yF+t3XQE
RO7JBpSQRJGeZHT5TT8ZMmN1S/Qb4ubf83O3vq7ig+HihrBsV2tMhrhylYZoX484
Du3q8XjZ/Sg8tVsBC+kQt/PJhkFQ5sfCy8gQoLIIOHzZ7paUZmuyhkVYm9NPLrIE
o44R/CVyj9hgFGJRFY+nPRAZPTwxR7ED500JxI1g8dqM8PZsJ1heWgijP0HWAUoG
wxgpbtZdFYP/qgdVv13MsIB5Hq72J6GGOEvdBieKnEEpAgMBAAE=
-----END PUBLIC KEY-----
"""

_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class SignatureError(Exception):
    pass


def _read(der: bytes, pos: int, tag: int) -> tuple[bytes, int]:
    if pos + 2 > len(der) or der[pos] != tag:
        raise SignatureError("malformed public key")
    length = der[pos + 1]
    pos += 2
    if length & 0x80:
        count = length & 0x7F
        if not 1 <= count <= 4 or pos + count > len(der):
            raise SignatureError("malformed public key")
        length = int.from_bytes(der[pos:pos + count], "big")
        pos += count
    if pos + length > len(der):
        raise SignatureError("malformed public key")
    return der[pos:pos + length], pos + length


def load_public_key(pem: str) -> tuple[int, int]:
    """Return (modulus, exponent) of a 'BEGIN PUBLIC KEY' RSA key."""
    body = "".join(line for line in pem.strip().splitlines() if not line.startswith("-----"))
    der = base64.b64decode(body)
    spki, _ = _read(der, 0, 0x30)
    _, pos = _read(spki, 0, 0x30)  # algorithm identifier
    bits, _ = _read(spki, pos, 0x03)
    if not bits or bits[0] != 0:
        raise SignatureError("malformed public key")
    rsa, _ = _read(bits[1:], 0, 0x30)
    modulus, pos = _read(rsa, 0, 0x02)
    exponent, _ = _read(rsa, pos, 0x02)
    return int.from_bytes(modulus, "big"), int.from_bytes(exponent, "big")


def verify(data: bytes, signature: bytes, pem: str | None = None) -> bool:
    modulus, exponent = load_public_key(pem or STORE_KEY_PEM)
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    value = int.from_bytes(signature, "big")
    if value >= modulus:
        return False
    decoded = pow(value, exponent, modulus).to_bytes(size, "big")
    suffix = _SHA256_PREFIX + hashlib.sha256(data).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(suffix) - 3) + b"\x00" + suffix
    return hmac.compare_digest(decoded, expected)
