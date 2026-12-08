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


def package(app_id, repository, version, payload, output, key, notes=None, name=None, description=None):
    validate_source(app_id, repository)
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
        total = 0
        destinations = set()
        for group in sorted(payload.iterdir()):
            if group.name not in ("bin", "plugin") or group.is_symlink() or not group.is_dir():
                raise ValueError(f"Unexpected payload directory: {group.name}")
            for f in sorted(group.iterdir()):
                if not re.fullmatch(LEAF, f.name) or f.is_symlink() or not f.is_file():
                    raise ValueError(f"Unexpected file: {f}")
                size = f.stat().st_size
                total += size
                if not 0 < size <= 8 * 1024 * 1024 or total > 32 * 1024 * 1024 or len(rows) >= 69:
                    raise ValueError("Package exceeds v1 file count or size limits")
                destinations.add(f"{group.name}/{f.name}")
                dest = assets / (group.name + "--" + f.name)
                shutil.copyfile(f, dest)
                mode = "0755" if group.name == "bin" or f.name.endswith(".so") else "0644"
                rows.append(f"file {mode} {size} {hashlib.sha256(dest.read_bytes()).hexdigest()} {group.name}/{f.name}")
        if app_id == "android-auto" and destinations != AA_FILES:
            raise ValueError("Android Auto requires its two binaries and five EntryAad plugin files")
        if len(rows) == 5:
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
    args = parser.parse_args()
    package(args.app_id, args.repository, args.version, args.payload, args.output, args.signing_key, args.notes, args.name, args.description)
