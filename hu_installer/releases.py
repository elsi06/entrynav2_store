"""Find, download and verify signed Store releases and the base kit.

Store releases are the GitHub releases of the Store repository carrying the
signed slot files. The base kit (bootstrap and Wi-Fi helpers) is attached to
releases as entrynav2-store-base.tar.gz with a detached signature .sig."""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import re
import ssl
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Callable

from . import trust

REPOSITORY = "elsi06/entrynav2_store"
API = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=100"
SLOT_FILES = ("VERSION", "libMiniExtensions.so", "MiniExtensions.manifest", "MiniExtensions.xml",
              "MiniExtensions_ALL_Texts.zip", "MiniExtensions_ALL_Images.zip", "LICENSE.md", "NOTICE")
NOTES = "RELEASE_NOTES.txt"
BASE_KIT = "entrynav2-store-base.tar.gz"
BASE_TOP = "entrynav2-store-base"
MAX_DOWNLOAD = 64 * 1024 * 1024
_VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")

Fetcher = Callable[[str, int], bytes]


class ReleaseError(Exception):
    pass


@dataclasses.dataclass
class Release:
    tag: str
    version: str
    prerelease: bool
    assets: dict[str, str]  # name -> download URL
    published: str = ""

    @property
    def key(self) -> tuple[int, int, int]:
        return version_key(self.version)

    @property
    def has_base_kit(self) -> bool:
        return BASE_KIT in self.assets and BASE_KIT + ".sig" in self.assets


@dataclasses.dataclass
class BaseKit:
    path: Path
    sha256: str
    firmware: list[str]
    min_version: str
    data: bytes
    generation: int = 1  # of the bootstrap outside the slots


def version_key(text: str) -> tuple[int, int, int]:
    match = _VERSION.fullmatch(text)
    if not match:
        raise ReleaseError(f"invalid version {text!r}")
    return tuple(int(part) for part in match.groups())


def ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if not context.cert_store_stats().get("x509_ca"):
        # Frozen builds on macOS and some Linux distributions find no default CA store.
        for bundle in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt"):
            if os.path.exists(bundle):
                context.load_verify_locations(bundle)
                break
    return context


def fetch(url: str, limit: int = MAX_DOWNLOAD) -> bytes:
    if not url.startswith("https://"):
        raise ReleaseError("only HTTPS downloads are allowed")
    request = urllib.request.Request(url, headers={"User-Agent": "entrynav2-store-installer",
                                                   "Accept": "application/octet-stream, application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60, context=ssl_context()) as response:
            data = response.read(limit + 1)
    except OSError as exc:
        raise ReleaseError(f"download failed: {exc}") from exc
    if len(data) > limit:
        raise ReleaseError("download larger than expected")
    return data


def list_releases(fetcher: Fetcher = fetch) -> list[Release]:
    """Signed Store releases, newest version first."""
    try:
        entries = json.loads(fetcher(API, 4 * 1024 * 1024))
    except ValueError as exc:
        raise ReleaseError("unexpected answer from GitHub") from exc
    releases: dict[str, Release] = {}
    for entry in entries:
        if entry.get("draft"):
            continue
        match = re.match(r"v(\d+\.\d+\.\d+)(?:[-+].*)?$", entry.get("tag_name", ""))
        if not match:
            continue
        assets = {a["name"]: a["browser_download_url"] for a in entry.get("assets", [])
                  if isinstance(a, dict) and a.get("browser_download_url", "").startswith("https://")}
        if not all(name in assets for name in SLOT_FILES + ("MANIFEST", "MANIFEST.sig")):
            continue
        try:
            version_key(match.group(1))
        except ReleaseError:
            continue
        release = Release(entry["tag_name"], match.group(1), bool(entry.get("prerelease")), assets,
                          entry.get("published_at") or "")
        # Several tags can carry the same version (beta.1, beta.2): keep the newest publication.
        if release.version not in releases or release.published > releases[release.version].published:
            releases[release.version] = release
    return sorted(releases.values(), key=lambda r: r.key, reverse=True)


def verify_release_dir(folder: Path) -> str:
    """Check signature, file list and digests of a release folder; return its version."""
    try:
        manifest = (folder / "MANIFEST").read_bytes()
        signature = (folder / "MANIFEST.sig").read_bytes()
    except OSError as exc:
        raise ReleaseError(f"{folder}: MANIFEST or MANIFEST.sig missing") from exc
    if not trust.verify(manifest, signature):
        raise ReleaseError(f"{folder}: the release signature is not valid")
    records: dict[str, str] = {}
    for line in manifest.decode("ascii", "replace").splitlines():
        parts = line.split()
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]) or parts[1] in records:
            raise ReleaseError(f"{folder}: malformed MANIFEST")
        records[parts[1]] = parts[0]
    if set(records) - set(SLOT_FILES) - {NOTES} or not set(SLOT_FILES) <= set(records):
        raise ReleaseError(f"{folder}: unexpected file list")
    for name, digest in records.items():
        path = folder / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ReleaseError(f"{folder}: {name} is missing or damaged")
    text = (folder / "VERSION").read_bytes()
    version = text.decode("ascii", "replace").strip()
    if text != (version + "\n").encode():
        raise ReleaseError(f"{folder}: invalid VERSION")
    version_key(version)
    return version


def download_release(release: Release, cache: Path, fetcher: Fetcher = fetch,
                     progress: Callable[[str], None] | None = None) -> Path:
    folder = cache / "releases" / release.version
    try:
        if verify_release_dir(folder) == release.version:
            return folder
    except ReleaseError:
        pass
    folder.mkdir(parents=True, exist_ok=True)
    names = ["MANIFEST", "MANIFEST.sig", *SLOT_FILES] + ([NOTES] if NOTES in release.assets else [])
    for name in names:
        if progress:
            progress(f"{release.tag}/{name}")
        data = fetcher(release.assets[name], MAX_DOWNLOAD)
        (folder / name).write_bytes(data)
    version = verify_release_dir(folder)
    if version != release.version:
        raise ReleaseError(f"{release.tag} contains Store {version}")
    return folder


def inspect_base_kit(path: Path, signature: bytes | None) -> BaseKit:
    data = path.read_bytes()
    if signature is not None and not trust.verify(data, signature):
        raise ReleaseError(f"{path.name}: the base kit signature is not valid")
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
        members = archive.getmembers()
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ReleaseError(f"{path.name}: not a base kit ({exc})") from exc
    for member in members:
        name = PurePosixPath(member.name)
        if name.is_absolute() or ".." in name.parts or not name.parts or name.parts[0] != BASE_TOP:
            raise ReleaseError(f"{path.name}: unexpected path {member.name!r}")
        if not (member.isfile() or member.isdir()):
            raise ReleaseError(f"{path.name}: unexpected link {member.name!r}")

    def read(name: str) -> str:
        try:
            handle = archive.extractfile(f"{BASE_TOP}/{name}")
        except KeyError as exc:
            raise ReleaseError(f"{path.name}: {name} missing") from exc
        return handle.read().decode("ascii", "replace") if handle else ""

    read("install.sh")
    read("SHA256SUMS")
    firmware = [line.strip() for line in read("firmware").splitlines() if line.strip()]
    minimum = read("min-version").strip()
    version_key(minimum)
    generation = read("bootstrap/bootstrap-generation").strip()
    if not generation.isdigit() or generation.startswith("0"):
        raise ReleaseError(f"{path.name}: invalid bootstrap generation")
    return BaseKit(path, hashlib.sha256(data).hexdigest(), firmware, minimum, data, int(generation))


def download_base_kit(releases: list[Release], cache: Path, fetcher: Fetcher = fetch) -> BaseKit:
    for release in releases:
        if not release.has_base_kit:
            continue
        folder = cache / "base-kits" / release.version
        folder.mkdir(parents=True, exist_ok=True)
        path, sig = folder / BASE_KIT, folder / (BASE_KIT + ".sig")
        if not (path.exists() and sig.exists()):
            path.write_bytes(fetcher(release.assets[BASE_KIT], MAX_DOWNLOAD))
            sig.write_bytes(fetcher(release.assets[BASE_KIT + ".sig"], 4096))
        return inspect_base_kit(path, sig.read_bytes())
    raise ReleaseError("No published release carries the Store base kit yet. Pass --base-kit with a local kit.")


def cached_releases(cache: Path) -> list[str]:
    """Versions available offline, newest first."""
    found = []
    for folder in (cache / "releases").glob("*"):
        try:
            found.append(verify_release_dir(folder))
        except ReleaseError:
            continue
    return sorted(found, key=version_key, reverse=True)
