"""Validate catalog submissions and sign the runtime app catalog for iDrive."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.error
import urllib.request

from app_package import AA_REPOSITORIES, DISPLAY_NAME, MANIFEST, TARGET, validate_source
from store_release import version_number

# Format 1 stays published for Stores that predate format 2. Newer Stores prefer format 2, which
# is where new line types go. Each format has its own file, signature and serial on the head unit.
CATALOGS = {1: "store-catalog.txt", 2: "store-catalog-2.txt"}
CATALOG = CATALOGS[1]
HEADERS = {version: f"entrynav2-store-catalog {version}" for version in CATALOGS}
HEADER = HEADERS[1]
CHANNEL = "entrynav2-store-v1"
FINGERPRINT = r"[0-9A-F]{64}"
SERIAL = r"[1-9][0-9]{0,9}"
MAX_APPS = 256
MAX_BYTES = 65536
RESERVED_IDS = {"android-auto", "entryaad", "miniextensions"}
RESERVED_REPOSITORIES = AA_REPOSITORIES
FIELDS = {"id", "name", "repository", "fingerprint"}
# A submission may list versions the head unit must no longer offer. Only format 2 carries them.
OPTIONAL = {"withdrawn"}
MAX_WITHDRAWN = 64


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


def load(directory):
    """Read one JSON file per app, named <id>.json, from a catalog submission directory."""
    entries = []
    ids, repositories = set(), set()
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
        ids.add(entry["id"])
        repositories.add(repository)
        entries.append(entry)
    if len(entries) > MAX_APPS:
        raise ValueError(f"The catalog supports up to {MAX_APPS} apps")
    return sorted(entries, key=lambda e: (e["name"].casefold(), e["id"]))


def render(entries, serial, version=1):
    if not re.fullmatch(SERIAL, str(serial)):
        raise ValueError("Catalog serial must be a positive integer of up to 10 digits")
    rows = [HEADERS[version], f"serial {serial}"]
    rows += [f"app {e['id']} {e['fingerprint']} {e['repository']} {e['name']}" for e in entries]
    if version >= 2:
        # After every app line, ordered by app ID and then version, so the head unit can check the order.
        rows += [f"withdraw {e['id']} {v}" for e in sorted(entries, key=lambda e: e["id"])
                 for v in sorted(e.get("withdrawn", ()), key=version_key)]
    data = ("\n".join(rows) + "\n").encode("ascii")
    if len(data) > MAX_BYTES:
        raise ValueError("Catalog exceeds 64 KiB")
    return data


def parse(data, version=None):
    """Mirror of the head unit's strict parser, used by tests and before signing.

    Without a version, the header selects the format. Format 2 adds withdraw lines after the apps.
    """
    if len(data) > MAX_BYTES:
        raise ValueError("Catalog exceeds 64 KiB")
    lines = data.decode("ascii").split("\n")
    versions = [v for v, header in HEADERS.items() if header == lines[0] and version in (None, v)]
    if lines[-1] != "" or len(lines) < 3 or not versions:
        raise ValueError("Unsupported catalog")
    match = re.fullmatch(rf"serial ({SERIAL})", lines[1])
    if not match:
        raise ValueError("Invalid catalog serial")
    entries = []
    by_id = {}
    for line in lines[2:-1]:
        parts = line.split(" ", 4)
        if versions[0] >= 2 and parts[0] == "withdraw" and len(parts) == 3 and parts[1] in by_id:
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
    if render(entries, match[1], versions[0]) != data:
        raise ValueError("Catalog is not in canonical form")
    return int(match[1]), entries


def fingerprint(public_key):
    der = subprocess.run(["openssl", "pkey", "-pubin", "-in", public_key, "-outform", "DER"],
                         check=True, capture_output=True).stdout
    return hashlib.sha256(der).hexdigest().upper()


def verify(key, signature, data, work):
    (work / "data").write_bytes(data)
    (work / "data.sig").write_bytes(signature)
    result = subprocess.run(["openssl", "dgst", "-sha256", "-verify", key, "-signature", work / "data.sig",
                             work / "data"], capture_output=True)
    return result.returncode == 0


def check_online(entry, base="https://raw.githubusercontent.com"):
    """Confirm the repository publishes a signed channel matching the submitted identity and key."""

    def get(name, limit=24576):
        url = f"{base}/{entry['repository']}/{CHANNEL}/{name}"
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                data = response.read(limit + 1)
        except urllib.error.URLError as error:
            raise ValueError(f"{entry['id']}: cannot read {name} from the {CHANNEL} branch ({error})")
        if len(data) > limit:
            raise ValueError(f"{entry['id']}: {name} is too large")
        return data

    with tempfile.TemporaryDirectory(prefix="entrynav2-catalog-") as tmp:
        work = Path(tmp)
        key = work / "key.pem"
        key.write_bytes(get("store-source-key.pem", 8192))
        if fingerprint(key) != entry["fingerprint"]:
            raise ValueError(f"{entry['id']}: published key does not match the submitted fingerprint")
        descriptor = get("store-source.txt", 8192)
        if not verify(key, get("store-source.txt.sig", 8192), descriptor, work):
            raise ValueError(f"{entry['id']}: store-source.txt signature is invalid")
        lines = descriptor.decode("ascii", "replace").split("\n")
        if len(lines) != 5 or lines[4] or lines[:3] != ["entrynav2-store-source 1", f"app {entry['id']}", f"name {entry['name']}"] or \
                not lines[3].startswith("source ") or lines[3][7:].casefold() != entry["repository"].casefold():
            raise ValueError(f"{entry['id']}: catalog ID, name or repository differ from the published app")
        manifest = get(MANIFEST, 131072)
        if not verify(key, get(MANIFEST + ".sig", 8192), manifest, work):
            raise ValueError(f"{entry['id']}: package manifest signature is invalid")
        header = manifest.decode("ascii", "replace").split("\n")[:4]
        if len(header) != 4 or header[:2] != ["entrynav2-store-package 1", f"app {entry['id']}"] or \
                header[2].casefold() != f"source {entry['repository']}".casefold() or header[3] != f"target {TARGET}":
            raise ValueError(f"{entry['id']}: published package identity or target differs")


def build(directory, output, serial, signing_key):
    """Write every catalog format with the same entries and serial, each with its own signature."""
    entries = load(directory)
    catalogs = {name: render(entries, serial, version) for version, name in CATALOGS.items()}
    for version, name in CATALOGS.items():
        parse(catalogs[name], version)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "catalog"
        staged.mkdir()
        for name, data in catalogs.items():
            (staged / name).write_bytes(data)
            subprocess.run(["openssl", "dgst", "-sha256", "-sign", signing_key, "-out",
                            staged / (name + ".sig"), staged / name], check=True)
        staged.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="check catalog/apps/*.json")
    validate.add_argument("directory", type=Path)
    validate.add_argument("--online", action="store_true",
                          help=f"also verify each app's signed {CHANNEL} branch on GitHub")
    sign = commands.add_parser("build", help="write the signed runtime catalog")
    sign.add_argument("directory", type=Path)
    sign.add_argument("output", type=Path, help="new directory for store-catalog.txt, store-catalog-2.txt and their signatures")
    sign.add_argument("--serial", required=True, help="strictly increasing number, for example 2026120801")
    sign.add_argument("--signing-key", required=True, type=Path, help="Store release private key")
    args = parser.parse_args()
    try:
        if args.command == "validate":
            entries = load(args.directory)
            if args.online:
                for entry in entries:
                    check_online(entry)
            print(f"Catalog valid: {len(entries)} apps")
        else:
            build(args.directory, args.output, args.serial, args.signing_key)
            print(f"Catalog {args.serial} written to {args.output}")
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Catalog check failed: {error}\n")


if __name__ == "__main__":
    main()
