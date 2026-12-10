"""Package the vehicle updater retrofit from a Store build containing the new switch helper."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--debugfs", default=shutil.which("debugfs") or "/opt/homebrew/opt/e2fsprogs/sbin/debugfs")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
        tmp = Path(directory)
        root = tmp / "entry-store-updater"
        root.mkdir()
        files = {"hmi.conf": (HERE / "hmi-update.conf").read_bytes()}
        for name in ("store-switch", "store-update.sh"):
            result = subprocess.run([args.debugfs, "-R", f"cat /opt/entry-store/{name}", args.image],
                                    capture_output=True, check=True)
            if not result.stdout or len(result.stderr.splitlines()) > 1:
                raise ValueError(f"Missing {name}")
            files[name] = result.stdout
        if b"enable-vehicle" not in files["store-switch"] or files["store-update.sh"] != (HERE / "store-update.sh").read_bytes():
            raise ValueError("Rebuild the image with the vehicle updater")
        for name, data in files.items():
            (root / name).write_bytes(data)
        (root / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
                                                for name, data in files.items()))
        shutil.copyfile(HERE / "retrofit_updater.sh", root / "install.sh")
        with tarfile.open(tmp / "kit.tgz", "w:gz") as bundle:
            bundle.add(root, arcname=root.name)
        args.output.hardlink_to(tmp / "kit.tgz")


if __name__ == "__main__":
    main()
