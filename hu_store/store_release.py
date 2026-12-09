"""Sign the complete Store HMI plugin as individual GitHub release assets."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

FILES = (
    "VERSION", "libMiniExtensions.so", "MiniExtensions.manifest", "MiniExtensions.xml",
    "MiniExtensions_ALL_Texts.zip", "MiniExtensions_ALL_Images.zip", "LICENSE.md", "NOTICE",
)


def version_number(value):
    if not re.fullmatch(r"(0|[1-9][0-9]{0,5})(\.(0|[1-9][0-9]{0,5})){2}", value):
        raise ValueError(f"Invalid numeric Store version: {value}")
    return value


NOTES = "RELEASE_NOTES.txt"
MAX_NOTES_BYTES = 8192


def readable_text(raw, label):
    if len(raw) > MAX_NOTES_BYTES:
        raise ValueError(f"{label} exceeds 8192 bytes")
    text = raw.decode("utf-8").replace("\r\n", "\n")
    if not text.strip() or any(c not in "\n\t" and (ord(c) < 32 or 127 <= ord(c) <= 159) for c in text):
        raise ValueError(f"{label} must contain readable UTF-8 text")
    return text.encode("utf-8")


def release_notes(path):
    with path.open("rb") as source:
        return readable_text(source.read(MAX_NOTES_BYTES + 1), "Release notes")


def package(plugin, output, version, signing_key, notes=None):
    version_number(version)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "assets"
        staged.mkdir()
        (staged / "VERSION").write_text(version + "\n", encoding="ascii")
        for name in FILES[1:]:
            source = plugin / name
            if not source.is_file() or source.is_symlink():
                raise ValueError(f"Missing regular plugin file: {source}")
            shutil.copyfile(source, staged / name)
        names = FILES
        if notes is not None:
            (staged / NOTES).write_bytes(release_notes(notes))
            names = (*FILES, NOTES)
        records = [f"{hashlib.sha256((staged / name).read_bytes()).hexdigest()}  {name}\n" for name in names]
        manifest = staged / "MANIFEST"
        manifest.write_text("".join(records), encoding="ascii")
        subprocess.run(["openssl", "dgst", "-sha256", "-sign", signing_key,
                        "-out", staged / "MANIFEST.sig", manifest], check=True)
        staged.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path, help="plugin directory exported by build_image.py")
    parser.add_argument("output", type=Path, help="new directory for release assets")
    parser.add_argument("--version", required=True, type=version_number)
    parser.add_argument("--signing-key", required=True, type=Path, help="publisher's private RSA key")
    parser.add_argument("--notes", type=Path, help="optional UTF-8 release notes file, at most 8192 bytes")
    args = parser.parse_args()
    package(args.plugin, args.output, args.version, args.signing_key, args.notes)
