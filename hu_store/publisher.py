"""Validate or build a signed Store release from a publisher's repository."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from app_package import (DISPLAY_NAME, MAX_FILE_BYTES, MAX_FILES, MAX_TOTAL_BYTES, TARGET, destination,
                         package, permission_list, validate_source)
from store_release import version_number

# Optional fields per publisher schema. Fields outside this list and the required ones are errors.
# Schema 3 adds permissions. A new package field that the head unit must understand also raises
# the package's requires line.
OPTIONAL_FIELDS = {
    1: {"description", "release_notes"},
    2: {"description", "release_notes", "min_store_version"},
    3: {"description", "release_notes", "min_store_version", "permissions"},
}


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate JSON field: {key}")
        fields[key] = value
    return fields


def source_file(root, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative or any(
            ord(c) < 32 or ord(c) == 127 for c in relative):
        raise ValueError(f"Expected a repository-relative file path: {relative!r}")
    path = root
    for part in relative.split("/"):
        if part in ("", ".", "..") or part.casefold() == ".git":
            raise ValueError(f"Invalid repository-relative path: {relative}")
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Symlinks are not supported in publisher inputs: {relative}")
    if not path.is_file():
        raise ValueError(f"Missing regular publisher input: {relative}")
    return path


def load_manifest(root, repository=None):
    path = source_file(root, "entrynav2-store.json")
    if path.stat().st_size > 65536:
        raise ValueError("Publisher manifest exceeds 64 KiB")
    manifest = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    required = {"schema", "id", "name", "repository", "target", "files"}
    if not isinstance(manifest, dict):
        raise ValueError("Publisher manifest must be an object")
    if type(manifest.get("schema")) is not int or manifest["schema"] not in OPTIONAL_FIELDS:
        raise ValueError("Unsupported publisher schema (expected integer 1, 2 or 3)")
    optional = OPTIONAL_FIELDS[manifest["schema"]]
    missing = required - manifest.keys()
    unknown = manifest.keys() - required - optional
    if missing or unknown:
        raise ValueError(f"Invalid publisher fields. Missing {sorted(missing)}, unknown {sorted(unknown)}")
    if "min_store_version" in manifest:
        if not isinstance(manifest["min_store_version"], str):
            raise ValueError("min_store_version must be a major.minor.patch string")
        version_number(manifest["min_store_version"])
    if "permissions" in manifest:
        if not isinstance(manifest["permissions"], list):
            raise ValueError("permissions must be a list of names")
        permission_list(manifest["permissions"])
    if not all(isinstance(manifest[field], str) for field in ("id", "name", "repository", "target")):
        raise ValueError("Publisher identity, name and target must be strings")
    validate_source(manifest["id"], manifest["repository"])
    if repository and repository.casefold() != manifest["repository"].casefold():
        raise ValueError("Publisher repository must match the repository producing the release")
    if not re.fullmatch(DISPLAY_NAME, manifest["name"]):
        raise ValueError("Invalid publisher display name")
    if manifest["target"] != TARGET:
        raise ValueError(f"Unsupported target. Expected {TARGET}")
    if not isinstance(manifest["files"], dict) or not 1 <= len(manifest["files"]) <= MAX_FILES:
        raise ValueError(f"Specify between 1 and {MAX_FILES} package files")
    return manifest


def run(root, version, repository=None, output=None, signing_key=None):
    """An unsigned CI job exercises the same package builder using a throwaway key."""
    root = root.resolve(strict=True)
    version_number(version)
    manifest = load_manifest(root, repository)
    if (output is None) != (signing_key is None):
        raise ValueError("A release build requires both output and signing key")
    with tempfile.TemporaryDirectory(prefix="entrynav2-publisher-") as tmp:
        work = Path(tmp)
        payload = work / "payload"
        names = set()
        total = 0
        for dest, relative in manifest["files"].items():
            destination(dest)
            if dest.startswith("share/") and manifest["schema"] < 2:
                raise ValueError(f"share/ destinations require schema 2: {dest}")
            if dest.casefold() in names or any(n.startswith(dest.casefold() + "/") or dest.casefold().startswith(n + "/")
                                               for n in names):
                raise ValueError(f"Ambiguous package destination: {dest}")
            names.add(dest.casefold())
            source = source_file(root, relative)
            if signing_key and source.samefile(signing_key):
                raise ValueError("Publisher inputs cannot contain the signing key")
            size = source.stat().st_size
            total += size
            if not 0 < size <= MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                raise ValueError(f"File exceeds package size limits or is empty: {relative}")
            target = payload / dest
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, target)

        text_files = {}
        for field in ("description", "release_notes"):
            if field in manifest:
                source = source_file(root, manifest[field])
                if signing_key and source.samefile(signing_key):
                    raise ValueError("Publisher inputs cannot contain the signing key")
                text_files[field] = source
        if signing_key is None:
            signing_key = work / "validation.pem"
            output = work / "release"
            subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                            "rsa_keygen_bits:2048", "-out", signing_key], check=True, stderr=subprocess.DEVNULL)
        package(manifest["id"], manifest["repository"], version, payload, output, signing_key,
                notes=text_files.get("release_notes"), name=manifest["name"], description=text_files.get("description"),
                requires=manifest.get("min_store_version"), permissions=manifest.get("permissions", ()))
    return manifest["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("validate", "build"):
        cmd = commands.add_parser(command)
        cmd.add_argument("--root", type=Path, default=Path("."))
        cmd.add_argument("--version", required=True)
        cmd.add_argument("--repository", help="Expected GitHub owner/repository")
        if command == "build":
            cmd.add_argument("--output", type=Path, required=True, help="New directory for release assets")
            cmd.add_argument("--signing-key", type=Path, required=True)
    args = parser.parse_args()
    try:
        app = run(args.root, args.version, args.repository, getattr(args, "output", None),
                  getattr(args, "signing_key", None))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Publisher validation failed: {error}\n")
    print(f"{args.command} succeeded for {app} {args.version}")


if __name__ == "__main__":
    main()
