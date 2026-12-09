"""Create signed GitHub release assets for a native EntryNav2 Store app."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from store_release import MAX_NOTES_BYTES, readable_text, release_notes, version_number

APP_ID = r"[a-z][a-z0-9-]{0,47}"
REPOSITORY = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,38}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}"
LEAF = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
DISPLAY_NAME = r"[A-Za-z0-9][A-Za-z0-9 ._()-]{0,39}"
MANIFEST = "store-package.manifest"
TARGET = "entryevo-002.176.001-armhf"
MAX_FILES = 256
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_SHARE_DEPTH = 4
MAX_PATH = 200

# Declared, not enforced: the driver reviews them before installing, and catalog maintainers
# ask for a reason for each. A new name needs a Store that knows it, so it raises PERMISSIONS_STORE.
PERMISSIONS = ("background", "network", "system-files", "vehicle-bus", "wifi")
PERMISSIONS_STORE = "0.2.0"

AA_REPOSITORIES = {"elsi06/entrynav2-android-auto", "jiraiya43/entrynav2-android-auto"}
AA_FILES = {"bin/aa-supervisor", "bin/entry-aad", "plugin/libEntryAad.so", "plugin/EntryAad.manifest",
            "plugin/EntryAad.xml", "plugin/EntryAad_ALL_Images.zip", "plugin/EntryAad_ALL_Texts.zip"}


def validate_source(app_id, repository):
    if not re.fullmatch(APP_ID, app_id) or app_id in {"entryaad", "miniextensions"}:
        raise ValueError("Choose a distinct lowercase app ID")
    if not re.fullmatch(REPOSITORY, repository) or any(p in (".", "..") for p in repository.split("/")):
        raise ValueError("Expected a GitHub owner/repository name")
    if app_id == "android-auto" and repository.casefold() not in AA_REPOSITORIES:
        raise ValueError("Android Auto requires a curated publisher repository")


def destination(path):
    """Check an installed path. bin/ and plugin/ are flat; share/ may nest up to four levels."""
    parts = path.split("/")
    flat = len(parts) == 2 and parts[0] in ("bin", "plugin")
    nested = parts[0] == "share" and 2 <= len(parts) <= MAX_SHARE_DEPTH + 1
    if not (flat or nested) or len(path) > MAX_PATH or not all(re.fullmatch(LEAF, p) for p in parts[1:]):
        raise ValueError(f"Invalid Store file destination: {path}")
    return path


def permission_list(permissions):
    """Return the canonical, sorted list of declared permissions."""
    if isinstance(permissions, str) or not all(isinstance(p, str) for p in permissions):
        raise ValueError("Permissions must be a list of names")
    names = list(permissions)
    unknown = sorted(set(names) - set(PERMISSIONS))
    if unknown:
        raise ValueError(f"Unknown permissions {unknown}. Known: {', '.join(PERMISSIONS)}")
    if len(set(names)) != len(names):
        raise ValueError("Each permission may be declared once")
    return sorted(names)


def newer_store(a, b):
    """The higher of two numeric Store versions, or b when a is None."""
    if a is None:
        return b
    return max(a, b, key=lambda v: tuple(int(x) for x in v.split(".")))


def asset_name(path):
    return path.replace("/", "--")


def file_mode(path):
    group, leaf = path.split("/", 1)[0], path.rsplit("/", 1)[1]
    return "0755" if group == "bin" or (group == "plugin" and leaf.endswith(".so")) else "0644"


def package(app_id, repository, version, payload, output, key, notes=None, name=None, description=None,
            requires=None, permissions=()):
    validate_source(app_id, repository)
    if requires is not None:
        version_number(requires)
    permissions = permission_list(permissions)
    if permissions:
        # Older Stores do not know the permissions line, so they report that they need an update.
        requires = newer_store(requires, PERMISSIONS_STORE)
    name = app_id[:40] if name is None else name
    if not re.fullmatch(DISPLAY_NAME, name):
        raise ValueError("Expected a display name of up to 40 simple characters")
    version_number(version)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        assets = Path(tmp) / "release"
        assets.mkdir()
        rows = ["entrynav2-store-package 1", f"app {app_id}", f"source {repository}",
                f"target {TARGET}", f"version {version}"]
        if requires is not None:
            # A head unit reads this line before the file list, so older Stores can explain
            # that they need an update instead of failing on file types they do not know.
            rows.append(f"requires {requires}")
        if permissions:
            rows.append("permissions " + ",".join(permissions))
        header = len(rows)
        total = 0
        destinations = set()
        names = set()
        for group in sorted(payload.iterdir()):
            if group.name not in ("bin", "plugin", "share") or group.is_symlink() or not group.is_dir():
                raise ValueError(f"Unexpected payload directory: {group.name}")
            pending = [group]
            files = []
            while pending:
                for f in sorted(pending.pop().iterdir()):
                    if f.is_symlink() or not (f.is_file() or f.is_dir()):
                        raise ValueError(f"Unexpected file: {f}")
                    if f.is_dir() and group.name == "share":
                        pending.append(f)
                    elif f.is_file():
                        files.append(f)
                    else:
                        raise ValueError(f"Unexpected directory: {f}")
            for f in sorted(files):
                path = destination(f.relative_to(payload).as_posix())
                size = f.stat().st_size
                total += size
                if not 0 < size <= MAX_FILE_BYTES or total > MAX_TOTAL_BYTES or len(rows) - header >= MAX_FILES:
                    raise ValueError("Package exceeds file count or size limits")
                asset = asset_name(path)
                if asset.casefold() in names or path.casefold() in destinations:
                    raise ValueError(f"Ambiguous package file: {path}")
                names.add(asset.casefold())
                destinations.add(path.casefold())
                dest = assets / asset
                shutil.copyfile(f, dest)
                rows.append(f"file {file_mode(path)} {size} {hashlib.sha256(dest.read_bytes()).hexdigest()} {path}")
        if app_id == "android-auto" and destinations != {f.casefold() for f in AA_FILES}:
            raise ValueError("Android Auto requires its two binaries and five EntryAad plugin files")
        if len(rows) == header:
            raise ValueError("Empty payload")
        if notes:
            data = release_notes(notes)
            (assets / "RELEASE_NOTES.txt").write_bytes(data)
            rows.append(f"notes {len(data)} {hashlib.sha256(data).hexdigest()}")
        (assets / MANIFEST).write_text("\n".join(rows) + "\n", encoding="ascii")
        subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out",
                        assets / (MANIFEST + ".sig"), assets / MANIFEST], check=True)
        if description is not None:
            with description.open("rb") as stream:
                body = readable_text(stream.read(MAX_NOTES_BYTES + 1), "App description")
            about = assets / "store-description.txt"
            header = f"entrynav2-store-description 1\napp {app_id}\nsource {repository}\n\n"
            about.write_bytes(header.encode("ascii") + body)
            subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out",
                            assets / "store-description.txt.sig", about], check=True)
        descriptor = assets / "store-source.txt"
        descriptor.write_text(f"entrynav2-store-source 1\napp {app_id}\nname {name}\nsource {repository}\n",
                              encoding="ascii")
        subprocess.run(["openssl", "rsa", "-in", key, "-pubout", "-out",
                        assets / "store-source-key.pem"], check=True)
        subprocess.run(["openssl", "dgst", "-sha256", "-sign", key, "-out",
                        assets / "store-source.txt.sig", descriptor], check=True)
        assets.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app_id")
    parser.add_argument("repository")
    parser.add_argument("version")
    parser.add_argument("payload", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--signing-key", required=True, type=Path)
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--name", help="App name shown when adding this repository in iDrive")
    parser.add_argument("--description", type=Path, help="UTF-8 app description shown before installation (up to 8192 bytes)")
    parser.add_argument("--permission", action="append", default=[], choices=PERMISSIONS,
                        help="declare a permission the driver reviews before installation (repeatable)")
    args = parser.parse_args()
    package(args.app_id, args.repository, args.version, args.payload, args.output, args.signing_key, args.notes, args.name,
            args.description, permissions=args.permission)
