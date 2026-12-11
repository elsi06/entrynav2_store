"""Test fixtures: a signing key, signed releases, base kits and a fake head-unit root."""
from __future__ import annotations

import hashlib
import io
import subprocess
import tarfile
from pathlib import Path

from .releases import SLOT_FILES

STORE_SWITCH_STUB = """#!/bin/sh
R=$ENTRY_STORE_TEST_ROOT
[ "$1" = enable-vehicle ] && [ "$(readlink "$R/opt/entry-store/current")" = slots/A ] || exit 1
ln -sfn "$R/var/local/data/entry-store/updater/current" "$R/opt/entry-store/current"
"""


def signing_key(folder: Path) -> tuple[Path, str]:
    key = folder / "test-key.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", key],
                   check=True, capture_output=True)
    public = subprocess.run(["openssl", "pkey", "-in", key, "-pubout"], check=True, capture_output=True, text=True)
    return key, public.stdout


def sign(key: Path, path: Path) -> Path:
    signature = Path(str(path) + ".sig") if path.suffix == ".gz" else path.with_name(path.name + ".sig")
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out", signature, path], check=True)
    return signature


def make_release(folder: Path, version: str, key: Path) -> Path:
    release = folder / f"release-{version}"
    release.mkdir()
    for name in SLOT_FILES:
        data = (version + "\n").encode() if name == "VERSION" else f"{name} of {version}\n".encode()
        (release / name).write_bytes(data)
    manifest = "".join(f"{hashlib.sha256((release / n).read_bytes()).hexdigest()}  {n}\n" for n in SLOT_FILES)
    (release / "MANIFEST").write_text(manifest)
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out", release / "MANIFEST.sig",
                    release / "MANIFEST"], check=True)
    return release


def make_base_kit(folder: Path, public_pem: str, install_script: Path, firmware=("202402191339",),
                  min_version="0.2.0", generation=2, name="entrynav2-store-base.tar.gz") -> Path:
    files = {"bootstrap/bootstrap-generation": f"{generation}\n".encode(),
             "bootstrap/store-update.sh": f"#!/bin/sh\n# generation {generation}\nexit 0\n".encode(), "bootstrap/store-fetch": b"#!/bin/sh\nexit 0\n", "bootstrap/store-switch": STORE_SWITCH_STUB.encode(),
             "bootstrap/release-url": b"https://example\n",
             "bootstrap/release.pem": public_pem.encode(), "hmi.conf": b"[Service]\nExecStartPre=-/x\n",
             "firmware": "".join(f + "\n" for f in firmware).encode(), "min-version": (min_version + "\n").encode()}
    for name in ("lease.sh", "wifi.sh", "access.sh", "store-ca.pem", "store-network.sh", "store-online"):
        files["wifi/" + name] = f"{name} {generation}\n".encode()
    sums = "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in sorted(files.items()))
    files["SHA256SUMS"] = sums.encode()
    files["install.sh"] = install_script.read_bytes()
    path = folder / name
    with tarfile.open(path, "w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo("entrynav2-store-base/" + name)
            info.size, info.mode = len(data), 0o755
            archive.addfile(info, io.BytesIO(data))
    return path


def make_unit(root: Path, firmware: str = "202402191339") -> Path:
    for directory in ("etc/systemd/system", "opt/hmi/data/ro", "proc", "run", "var/local/data", "tmp"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "etc/version").write_text(firmware + "\n")
    (root / "etc/systemd/system/HmiMain3D.service").write_text(
        "[Service]\nExecStart=/opt/hmi/bin/HmiMain3D --fullscreen\n")
    (root / "proc/mounts").write_text("/dev/root / ext4 ro,relatime 0 0\n")
    return root
