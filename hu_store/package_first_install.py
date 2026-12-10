"""Package a locally built EntryNav2 Store image for a first installation over ENET."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--debugfs", default=shutil.which("debugfs") or "/opt/homebrew/opt/e2fsprogs/sbin/debugfs")
    parser.add_argument("--public-key", type=Path, default=Path(__file__).with_name("store-release-key.pem"))
    args = parser.parse_args()

    def read_guest(path):
        result = subprocess.run([args.debugfs, "-R", "cat " + path, args.image],
                                capture_output=True, check=True)
        if not result.stdout or len(result.stderr.splitlines()) > 1:
            raise ValueError(f"Cannot read {path}: {result.stderr.decode()}")
        return result.stdout

    plugin = ("VERSION", "libMiniExtensions.so", "MiniExtensions.manifest", "MiniExtensions.xml",
              "MiniExtensions_ALL_Texts.zip", "MiniExtensions_ALL_Images.zip", "NOTICE", "LICENSE.md")
    sources = {"slots/A/" + name: "/opt/entry-store/slots/A/" + name for name in plugin}
    for name in ("store-fetch", "store-switch", "store-update.sh", "release-url", "release.pem"):
        sources[name] = "/opt/entry-store/" + name
    for name in ("lease.sh", "wifi.sh", "access.sh", "store-ca.pem", "store-network.sh", "store-online"):
        sources["wifi/" + name] = "/opt/mini-extensions/" + name

    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        root = Path(temp) / "entrynav2-store"
        payload = root / "payload"
        hashes = []
        for name, guest_path in sources.items():
            data = read_guest(guest_path)
            path = payload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            executable = path.suffix in (".sh", ".so") or path.name in ("store-fetch", "store-switch", "store-online")
            path.chmod(0o755 if executable else 0o644)
            hashes.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
        if (payload / "release.pem").read_bytes().strip() != args.public_key.read_bytes().strip():
            raise ValueError("Image does not use the publisher's Store key")
        if (payload / "release-url").read_text().strip() != "https://raw.githubusercontent.com/elsi06/entrynav2_store/beta-channel":
            raise ValueError("Image does not use the Store beta channel")
        firmware = read_guest("/etc/version").decode().strip()
        if not re.fullmatch(r"[0-9]{12}", firmware):
            raise ValueError("Unrecognized firmware build")
        (root / "firmware").write_text(firmware + "\n")
        (root / "SHA256SUMS").write_text("".join(hashes))
        shutil.copyfile(Path(__file__).with_name("first_install.sh"), root / "first_install.sh")
        archive = Path(temp) / "package.tar.gz"
        with tarfile.open(archive, "w:gz", format=tarfile.USTAR_FORMAT) as tar:
            tar.add(root, arcname=root.name)
        args.output.hardlink_to(archive)
    print(args.output)


if __name__ == "__main__":
    main()
