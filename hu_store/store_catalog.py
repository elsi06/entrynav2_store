"""Validate catalog submissions, delegate the catalog key and sign the runtime app catalog for iDrive."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

from app_package import AA_REPOSITORIES, DISPLAY_NAME, MANIFEST, PERMISSIONS, TARGET, asset_name, validate_source
from store_release import version_number

HERE = Path(__file__).resolve().parent
# Format 1 and 2 stay published for Stores that predate format 3. They are signed with the Store
# release key. Format 3 is signed with the catalog key, which the release key delegates in
# catalog-key.txt. Each format has its own file, signature and serial on the head unit.
CATALOGS = {1: "store-catalog.txt", 2: "store-catalog-2.txt", 3: "store-catalog-3.txt"}
LEGACY = (1, 2)
CATALOG = CATALOGS[1]
HEADERS = {version: f"entrynav2-store-catalog {version}" for version in CATALOGS}
HEADER = HEADERS[1]
DELEGATION = "catalog-key.txt"
DELEGATION_KEY = "catalog-key.pem"
DELEGATION_HEADER = "entrynav2-store-catalog-key 1"
CHANNEL = "entrynav2-store-v1"
FINGERPRINT = r"[0-9A-F]{64}"
SERIAL = r"[1-9][0-9]{0,9}"
MAX_APPS = 256
MAX_BYTES = 65536
RESERVED_IDS = {"android-auto", "entryaad", "miniextensions"}
RESERVED_REPOSITORIES = AA_REPOSITORIES
FIELDS = {"id", "name", "repository", "fingerprint"}
# A submission may list versions the head unit must no longer offer. Format 2 and 3 carry them.
OPTIONAL = {"withdrawn"}
MAX_WITHDRAWN = 64
# Publisher keys the head unit must no longer trust, for any app. Only format 3 carries them.
REVOKED = "revoked.txt"
MAX_REVOKED = 256
# A format 3 catalog expires. Publish a new one well before, or catalog apps stop updating.
DEFAULT_VALID_DAYS = 90
MAX_VALID_DAYS = 366
EPOCH = r"[1-9][0-9]{0,10}"


def version_key(version):
    return tuple(int(part) for part in version.split("."))


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate JSON field: {key}")
        fields[key] = value
    return fields


def check_entry(entry):
    if not isinstance(entry, dict) or not FIELDS <= set(entry) <= FIELDS | OPTIONAL or \
            not all(isinstance(entry[f], str) for f in FIELDS):
        raise ValueError(f"Each catalog app needs exactly the string fields {sorted(FIELDS)}, "
                         f"optionally {sorted(OPTIONAL)}")
    if "withdrawn" in entry:
        withdrawn = entry["withdrawn"]
        if not isinstance(withdrawn, list) or not all(isinstance(v, str) for v in withdrawn) or \
                len(withdrawn) > MAX_WITHDRAWN:
            raise ValueError(f"withdrawn for {entry.get('id')} must list up to {MAX_WITHDRAWN} version strings")
        for version in withdrawn:
            version_number(version)
        if len(set(withdrawn)) != len(withdrawn):
            raise ValueError(f"withdrawn for {entry.get('id')} lists a version twice")
    validate_source(entry["id"], entry["repository"])
    if entry["id"] in RESERVED_IDS or entry["repository"].casefold() in RESERVED_REPOSITORIES:
        raise ValueError(f"Reserved app or repository: {entry['id']}")
    if not re.fullmatch(DISPLAY_NAME, entry["name"]) or entry["name"] != entry["name"].strip():
        raise ValueError(f"Invalid display name for {entry['id']}")
    if not re.fullmatch(FINGERPRINT, entry["fingerprint"]):
        raise ValueError(f"Fingerprint for {entry['id']} must be 64 uppercase hex digits")
    return entry


def load_revoked(directory):
    """Read revoked.txt: one uppercase publisher key fingerprint per line, # comments allowed."""
    path = directory / REVOKED
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError(f"Unexpected {REVOKED}")
    revoked = []
    for number, line in enumerate(path.read_text(encoding="ascii").split("\n"), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if not re.fullmatch(FINGERPRINT, line):
            raise ValueError(f"{REVOKED}:{number}: expected 64 uppercase hex digits")
        if line in revoked:
            raise ValueError(f"{REVOKED}:{number}: fingerprint listed twice")
        revoked.append(line)
    if len(revoked) > MAX_REVOKED:
        raise ValueError(f"{REVOKED} supports up to {MAX_REVOKED} fingerprints")
    return sorted(revoked)


def load(directory):
    """Read one JSON file per app, named <id>.json, from a catalog submission directory."""
    entries = []
    ids, repositories = set(), set()
    revoked = set(load_revoked(directory))
    for path in sorted((directory / "apps").glob("*")):
        if path.name.startswith("."):
            continue
        if path.is_symlink() or not path.is_file() or path.suffix != ".json" or path.stat().st_size > 4096:
            raise ValueError(f"Unexpected catalog file: {path.name}")
        entry = check_entry(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields))
        if path.stem != entry["id"]:
            raise ValueError(f"{path.name} must be named {entry['id']}.json")
        repository = entry["repository"].casefold()
        if entry["id"] in ids or repository in repositories:
            raise ValueError(f"Duplicate app ID or repository: {entry['id']}")
        if entry["fingerprint"] in revoked:
            raise ValueError(f"{entry['id']}: the publisher key is revoked in {REVOKED}")
        ids.add(entry["id"])
        repositories.add(repository)
        entries.append(entry)
    if len(entries) > MAX_APPS:
        raise ValueError(f"The catalog supports up to {MAX_APPS} apps")
    return sorted(entries, key=lambda e: (e["name"].casefold(), e["id"]))


def render(entries, serial, version=1, expires=None, revoked=()):
    if not re.fullmatch(SERIAL, str(serial)):
        raise ValueError("Catalog serial must be a positive integer of up to 10 digits")
    if (version >= 3) != (expires is not None) or (version < 3 and revoked):
        raise ValueError("Only format 3 carries expires and revoke lines, and it needs expires")
    rows = [HEADERS[version], f"serial {serial}"]
    if version >= 3:
        if not re.fullmatch(EPOCH, str(expires)):
            raise ValueError("Catalog expiry must be a positive Unix time")
        rows.append(f"expires {expires}")
    rows += [f"app {e['id']} {e['fingerprint']} {e['repository']} {e['name']}" for e in entries]
    if version >= 2:
        # After every app line, ordered by app ID and then version, so the head unit can check the order.
        rows += [f"withdraw {e['id']} {v}" for e in sorted(entries, key=lambda e: e["id"])
                 for v in sorted(e.get("withdrawn", ()), key=version_key)]
    if version >= 3:
        # Last, sorted and distinct. A revoked key cannot also be pinned for an app.
        pinned = {e["fingerprint"] for e in entries}
        if len(revoked) > MAX_REVOKED or len(set(revoked)) != len(revoked) or \
                not all(re.fullmatch(FINGERPRINT, f) and f not in pinned for f in revoked):
            raise ValueError("Invalid revoked fingerprints")
        rows += [f"revoke {f}" for f in sorted(revoked)]
    data = ("\n".join(rows) + "\n").encode("ascii")
    if len(data) > MAX_BYTES:
        raise ValueError("Catalog exceeds 64 KiB")
    return data


def parse(data, version=None, full=False):
    """Mirror of the head unit's strict parser, used by tests and before signing.

    Without a version, the header selects the format. Format 2 adds withdraw lines after the apps.
    Format 3 adds an expires line after the serial and revoke lines at the end. Returns
    (serial, entries), or with full a dict that also holds the format, expiry and revoked keys.
    """
    if len(data) > MAX_BYTES:
        raise ValueError("Catalog exceeds 64 KiB")
    lines = data.decode("ascii").split("\n")
    versions = [v for v, header in HEADERS.items() if header == lines[0] and version in (None, v)]
    if lines[-1] != "" or len(lines) < 3 or not versions:
        raise ValueError("Unsupported catalog")
    fmt = versions[0]
    match = re.fullmatch(rf"serial ({SERIAL})", lines[1])
    if not match:
        raise ValueError("Invalid catalog serial")
    body = lines[2:-1]
    expires = None
    if fmt >= 3:
        found = re.fullmatch(rf"expires ({EPOCH})", body[0]) if body else None
        if not found:
            raise ValueError("Invalid catalog expiry")
        expires = int(found[1])
        body = body[1:]
    entries, revoked = [], []
    by_id = {}
    for line in body:
        parts = line.split(" ", 4)
        if fmt >= 3 and parts[0] == "revoke" and len(parts) == 2 and re.fullmatch(FINGERPRINT, parts[1]):
            revoked.append(parts[1])
            continue
        if fmt >= 2 and parts[0] == "withdraw" and len(parts) == 3 and parts[1] in by_id:
            version_number(parts[2])
            by_id[parts[1]].setdefault("withdrawn", []).append(parts[2])
            continue
        if len(parts) != 5 or parts[0] != "app":
            raise ValueError("Invalid catalog entry")
        entries.append(check_entry(dict(id=parts[1], fingerprint=parts[2], repository=parts[3], name=parts[4])))
        by_id[parts[1]] = entries[-1]
    for entry in entries:
        check_entry(entry)
    if len(entries) > MAX_APPS or len({e["id"] for e in entries}) != len(entries) or \
            len({e["repository"].casefold() for e in entries}) != len(entries):
        raise ValueError("Duplicate or too many catalog entries")
    # Rendering again checks the order of every line kind and rejects a revoked key pinned for an app.
    if render(entries, match[1], fmt, expires, revoked) != data:
        raise ValueError("Catalog is not in canonical form")
    if full:
        return dict(format=fmt, serial=int(match[1]), expires=expires, entries=entries, revoked=revoked)
    return int(match[1]), entries


def fingerprint(public_key):
    der = subprocess.run(["openssl", "pkey", "-pubin", "-in", public_key, "-outform", "DER"],
                         check=True, capture_output=True).stdout
    return hashlib.sha256(der).hexdigest().upper()


def public_key(key, output):
    """Write the public half of a private or public RSA key as PEM, the form the head unit reads."""
    text = Path(key).read_text(encoding="ascii", errors="replace")
    pubin = ["-pubin"] if "PRIVATE KEY" not in text else []
    subprocess.run(["openssl", "rsa", *pubin, "-in", key, "-pubout", "-out", output],
                   check=True, capture_output=True)
    return output


def sign(key, path):
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out", f"{path}.sig", path],
                   check=True, capture_output=True)


def verify(key, signature, data, work):
    (work / "data").write_bytes(data)
    (work / "data.sig").write_bytes(signature)
    result = subprocess.run(["openssl", "dgst", "-sha256", "-verify", key, "-signature", work / "data.sig",
                             work / "data"], capture_output=True)
    return result.returncode == 0


def render_delegation(generation, key_fingerprint):
    if not re.fullmatch(SERIAL, str(generation)) or not re.fullmatch(FINGERPRINT, key_fingerprint):
        raise ValueError("Delegation needs a positive generation of up to 10 digits and a key fingerprint")
    return f"{DELEGATION_HEADER}\ngeneration {generation}\nkey {key_fingerprint}\n".encode("ascii")


def parse_delegation(data):
    match = re.fullmatch(rf"{DELEGATION_HEADER}\ngeneration ({SERIAL})\nkey ({FINGERPRINT})\n",
                         data.decode("ascii", "replace"))
    if not match:
        raise ValueError(f"{DELEGATION} is not in canonical form")
    return int(match[1]), match[2]


def delegate(root_key, catalog_key, generation, output):
    """Let the Store release key vouch for a catalog key. Raise the generation for every new key.

    A head unit that accepted a generation refuses every lower one, so rotating the catalog key
    with a higher generation also retires the old key on head units that saw the new one.
    """
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "delegation"
        staged.mkdir()
        key = public_key(catalog_key, staged / DELEGATION_KEY)
        (staged / DELEGATION).write_bytes(render_delegation(generation, fingerprint(key)))
        sign(root_key, staged / DELEGATION)
        staged.rename(output)


def check_delegation(directory, root_public):
    """Verify a delegation directory against the Store release public key. Returns (generation, fingerprint)."""
    data = (directory / DELEGATION).read_bytes()
    generation, key_fingerprint = parse_delegation(data)
    with tempfile.TemporaryDirectory(prefix="entrynav2-delegation-") as tmp:
        if not verify(root_public, (directory / f"{DELEGATION}.sig").read_bytes(), data, Path(tmp)):
            raise ValueError(f"{DELEGATION} is not signed by the Store release key")
    if fingerprint(directory / DELEGATION_KEY) != key_fingerprint:
        raise ValueError(f"{DELEGATION_KEY} does not match the fingerprint in {DELEGATION}")
    return generation, key_fingerprint


def check_online(entry, base="https://raw.githubusercontent.com"):
    """Confirm the repository publishes a signed channel matching the submitted identity and key.

    Returns the signature-checked package manifest.
    """
    return _published(entry, base)


def _get(entry, base, name, limit=24576):
    url = f"{base}/{entry['repository']}/{CHANNEL}/{name}"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read(limit + 1)
    except urllib.error.URLError as error:
        raise ValueError(f"{entry['id']}: cannot read {name} from the {CHANNEL} branch ({error})")
    if len(data) > limit:
        raise ValueError(f"{entry['id']}: {name} is too large")
    return data


def _published(entry, base):
    with tempfile.TemporaryDirectory(prefix="entrynav2-catalog-") as tmp:
        work = Path(tmp)
        key = work / "key.pem"
        key.write_bytes(_get(entry, base, "store-source-key.pem", 8192))
        if fingerprint(key) != entry["fingerprint"]:
            raise ValueError(f"{entry['id']}: published key does not match the submitted fingerprint")
        descriptor = _get(entry, base, "store-source.txt", 8192)
        if not verify(key, _get(entry, base, "store-source.txt.sig", 8192), descriptor, work):
            raise ValueError(f"{entry['id']}: store-source.txt signature is invalid")
        lines = descriptor.decode("ascii", "replace").split("\n")
        if len(lines) != 5 or lines[4] or lines[:3] != ["entrynav2-store-source 1", f"app {entry['id']}", f"name {entry['name']}"] or \
                not lines[3].startswith("source ") or lines[3][7:].casefold() != entry["repository"].casefold():
            raise ValueError(f"{entry['id']}: catalog ID, name or repository differ from the published app")
        manifest = _get(entry, base, MANIFEST, 131072)
        if not verify(key, _get(entry, base, MANIFEST + ".sig", 8192), manifest, work):
            raise ValueError(f"{entry['id']}: package manifest signature is invalid")
        header = manifest.decode("ascii", "replace").split("\n")[:4]
        if len(header) != 4 or header[:2] != ["entrynav2-store-package 1", f"app {entry['id']}"] or \
                header[2].casefold() != f"source {entry['repository']}".casefold() or header[3] != f"target {TARGET}":
            raise ValueError(f"{entry['id']}: published package identity or target differs")
        return manifest


# Review aid for declared permissions. The head unit cannot enforce them: Store apps run with full
# rights and plugins load into the HMI process. These patterns only point reviewers at files that
# look like they do more than the app declares. A match is a question for the publisher, not proof.
PERMISSION_HINTS = {
    "background": [rb"\bdaemon\b", rb"\bsetsid\b", rb"\bnohup\b", rb"start-stop-daemon"],
    "network": [rb"\bgetaddrinfo\b", rb"\bgethostbyname\b", rb"https?://", rb"\bcurl\b", rb"\bwget\b"],
    "system-files": [rb"/opt/(?!entry-store-apps/)[A-Za-z]", rb"/etc/[A-Za-z]",
                     rb"/var/(?!local/data/entry-store-apps/)[A-Za-z]", rb"\bmount\b", rb"/dev/(?:mmcblk|sd[a-z]|mtd)"],
    "vehicle-bus": [rb"/dev/can", rb"\bv?can[0-9]\b", rb"\bAF_CAN\b", rb"\bMOST\b", rb"\bHSFZ\b", rb"\bDoIP\b",
                    rb"\bUDS\b", rb"/dev/ipc"],
    "wifi": [rb"wpa_supplicant", rb"\bwpa_cli\b", rb"\bwlan[0-9]\b", rb"\bhostapd\b", rb"\biw(?:config|list)\b"],
}
assert set(PERMISSION_HINTS) == set(PERMISSIONS)


def permission_hints(manifest, files):
    """Name undeclared permissions that the payload bytes hint at. files maps installed path to bytes."""
    declared = set()
    for line in manifest.decode("ascii", "replace").split("\n"):
        if line.startswith("permissions "):
            declared = set(line.split(" ", 1)[1].split(","))
    hints = []
    for path, data in sorted(files.items()):
        for permission, patterns in sorted(PERMISSION_HINTS.items()):
            if permission in declared:
                continue
            found = sorted({m.group().decode("ascii", "replace") for p in patterns for m in re.finditer(p, data)})
            if found:
                hints.append((path, permission, found[:5]))
    return hints


def audit(entry, base="https://raw.githubusercontent.com"):
    """Download the published payload, check it against the signed manifest and return permission hints."""
    manifest = _published(entry, base)
    files = {}
    for line in manifest.decode("ascii").split("\n"):
        parts = line.split(" ")
        if len(parts) != 5 or parts[0] != "file":
            continue
        _, _, size, digest, path = parts
        data = _get(entry, base, asset_name(path), int(size))
        if len(data) != int(size) or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"{entry['id']}: {path} differs from the signed manifest")
        files[path] = data
    return permission_hints(manifest, files)


def build(directory, output, serial, catalog_key, delegation, legacy_key=None,
          valid_days=DEFAULT_VALID_DAYS, root_public=HERE / "store-release-key.pem", now=None):
    """Write the signed catalog formats with the same entries and serial.

    Format 3 is signed with catalog_key, whose delegation from the Store release key is copied next
    to it. Format 1 and 2 are written only with legacy_key, the Store release private key, for Stores
    that predate format 3. Without it they stay as last published and old Stores keep that catalog.
    """
    if not 1 <= int(valid_days) <= MAX_VALID_DAYS:
        raise ValueError(f"A catalog stays valid for 1 to {MAX_VALID_DAYS} days")
    expires = int(now if now is not None else time.time()) + int(valid_days) * 86400
    entries = load(directory)
    revoked = load_revoked(directory)
    check_delegation(delegation, root_public)
    with tempfile.TemporaryDirectory(prefix="entrynav2-catalog-key-") as tmp:
        if fingerprint(public_key(catalog_key, Path(tmp) / "key.pem")) != parse_delegation(
                (delegation / DELEGATION).read_bytes())[1]:
            raise ValueError(f"The catalog signing key is not the key delegated in {DELEGATION}")
    versions = [3, *(LEGACY if legacy_key else ())]
    catalogs = {CATALOGS[v]: render(entries, serial, v, *((expires, revoked) if v >= 3 else ())) for v in versions}
    for version in versions:
        parse(catalogs[CATALOGS[version]], version)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "catalog"
        staged.mkdir()
        for version in versions:
            name = CATALOGS[version]
            (staged / name).write_bytes(catalogs[name])
            sign(catalog_key if version >= 3 else legacy_key, staged / name)
        for name in (DELEGATION, f"{DELEGATION}.sig", DELEGATION_KEY):
            shutil.copyfile(delegation / name, staged / name)
        staged.rename(output)
    return expires


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="check catalog/apps/*.json and catalog/revoked.txt")
    validate.add_argument("directory", type=Path)
    validate.add_argument("--online", action="store_true",
                          help=f"also verify each app's signed {CHANNEL} branch on GitHub")
    validate.add_argument("--audit", action="store_true",
                          help="with --online, download each payload and list hints of undeclared permissions")
    trust = commands.add_parser("delegate", help="let the Store release key vouch for a catalog key")
    trust.add_argument("output", type=Path, help=f"new directory for {DELEGATION}, its signature and {DELEGATION_KEY}")
    trust.add_argument("--root-key", required=True, type=Path, help="Store release private key")
    trust.add_argument("--catalog-key", required=True, type=Path, help="catalog key, private or public, RSA")
    trust.add_argument("--generation", required=True,
                       help="positive number, higher than every earlier delegation; head units refuse lower ones")
    sign_parser = commands.add_parser("build", help="write the signed runtime catalog")
    sign_parser.add_argument("directory", type=Path)
    sign_parser.add_argument("output", type=Path,
                             help="new directory for the catalog files, their signatures and the key delegation")
    sign_parser.add_argument("--serial", required=True, help="strictly increasing number, for example 2026120801")
    sign_parser.add_argument("--catalog-key", required=True, type=Path, help="catalog private key")
    sign_parser.add_argument("--delegation", required=True, type=Path, help="directory written by delegate")
    sign_parser.add_argument("--root-public-key", type=Path, default=HERE / "store-release-key.pem",
                             help="Store release public key that signed the delegation")
    sign_parser.add_argument("--legacy-signing-key", type=Path,
                             help="Store release private key; also write format 1 and 2 for Stores before format 3")
    sign_parser.add_argument("--valid-days", type=int, default=DEFAULT_VALID_DAYS,
                             help=f"days until format 3 expires (default {DEFAULT_VALID_DAYS}, at most {MAX_VALID_DAYS})")
    args = parser.parse_args()
    try:
        if args.command == "validate":
            entries = load(args.directory)
            revoked = load_revoked(args.directory)
            if args.audit and not args.online:
                parser.error("--audit needs --online")
            for entry in entries if args.online else ():
                if args.audit:
                    for path, permission, found in audit(entry):
                        print(f"::warning::{entry['id']}: {path} mentions {', '.join(found)} "
                              f"but the app does not declare {permission}")
                else:
                    check_online(entry)
            print(f"Catalog valid: {len(entries)} apps, {len(revoked)} revoked keys")
        elif args.command == "delegate":
            delegate(args.root_key, args.catalog_key, args.generation, args.output)
            print(f"Catalog key generation {args.generation} delegated in {args.output}")
        else:
            expires = build(args.directory, args.output, args.serial, args.catalog_key, args.delegation,
                            args.legacy_signing_key, args.valid_days, args.root_public_key)
            print(f"Catalog {args.serial} written to {args.output}, valid until "
                  f"{time.strftime('%Y-%m-%d', time.gmtime(expires))}")
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Catalog check failed: {error}\n")


if __name__ == "__main__":
    main()
