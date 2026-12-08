"""Build a disposable emulator image and two matching signed Store updates."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from store_release import package

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="new emulator image path")
    parser.add_argument("fixtures", type=Path, help="new directory for the signed good/ and bad/ assets")
    parser.add_argument("--android-auto-cache", type=Path, required=True)
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    args = parser.parse_args()
    if args.image.exists() or args.fixtures.exists():
        parser.error("Image and fixture paths must be new")
    args.fixtures.parent.mkdir(parents=True, exist_ok=True)
    args.image.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.fixtures.parent) as tmp, tempfile.TemporaryDirectory(dir=args.image.parent) as disks:
        work = Path(tmp)
        disk = Path(disks) / "lab.ext4"
        key, pem, plugin = work / "lab.key", work / "lab.pem", work / "plugin"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072",
                        "-out", key], stderr=subprocess.DEVNULL, check=True)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", pem], check=True)
        subprocess.run([sys.executable, HERE / "build_image.py", disk, "--android-auto-cache", args.android_auto_cache,
                        "--emulator", args.emulator, "--store-public-key", pem, "--store-version", "1.0.0",
                        "--store-release-url", "file:///export/store-release", "--export-store-plugin", plugin],
                       check=True)
        texts = plugin / "MiniExtensions_ALL_Texts.zip"
        with zipfile.ZipFile(texts) as original:
            entries = {name: original.read(name) for name in original.namelist()}
        with zipfile.ZipFile(texts, "w") as catalog:
            for name, data in entries.items():
                # Include a visible change independent of the status label's VERSION file.
                data = data.replace(b"930=Store-Einstellungen\n", b"930=Store-Einstellungen 1.0.1\n")
                data = data.replace(b"930=Store settings\n", b"930=Store settings 1.0.1\n")
                catalog.writestr(name, data)
        releases = work / "releases"
        notes = work / "notes.txt"
        notes.write_text("Die Store-Einstellungen zeigen Version 1.0.1.\n"
                         "Die Update-Ansicht zeigt diese signierten Versionshinweise.\n"
                         "Beim ersten Start prüft der Updater das Store-Menü.\n", encoding="utf-8")
        package(plugin, releases / "good", "1.0.1", key, notes)
        (plugin / "libMiniExtensions.so").write_bytes(b"Intentionally invalid emulator test plugin\n")
        package(plugin, releases / "bad", "1.0.2", key)
        # Return the image and the corresponding fixtures together after successful builds.
        args.image.hardlink_to(disk)
        try:
            releases.rename(args.fixtures)
        except OSError:
            args.image.unlink()
            raise
    print(f"Test image: {args.image}\nSigned fixtures: {args.fixtures}")


if __name__ == "__main__":
    main()
