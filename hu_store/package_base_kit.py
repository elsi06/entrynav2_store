"""Package the version-independent Store base kit for the vehicle installer.

The kit holds the stable bootstrap (fetcher, slot switch, update hook, release
key and URL), the Wi-Fi helpers and the HMI hook, but no Store plugin. Its
install.sh installs whichever signed Store release it is given. Sign the kit
with the Store release key so the installer can verify it before use."""
import argparse
import hashlib
import io
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
TOP = "entrynav2-store-base"
BOOT = ("store-fetch", "store-switch", "store-update.sh", "release-url", "release.pem", "bootstrap-generation")
WIFI = ("lease.sh", "wifi.sh", "access.sh", "store-ca.pem", "store-network.sh", "store-online")
EXECUTABLE = {"store-fetch", "store-switch", "store-update.sh", "lease.sh", "wifi.sh", "access.sh",
              "store-network.sh", "store-online", "install.sh"}
CHANNEL = "https://raw.githubusercontent.com/elsi06/entrynav2_store/beta-channel"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Store image built by build_image.py")
    parser.add_argument("output", type=Path, help="new .tar.gz file")
    parser.add_argument("--firmware", action="append", default=[],
                        help="additional tested firmware build (the image's own build is always included)")
    parser.add_argument("--min-version", default="0.2.0", help="oldest Store release the kit may install")
    parser.add_argument("--signing-key", type=Path, help="Store release private key; writes OUTPUT.sig")
    parser.add_argument("--public-key", type=Path, default=HERE / "store-release-key.pem")
    parser.add_argument("--debugfs", default=shutil.which("debugfs") or "/opt/homebrew/opt/e2fsprogs/sbin/debugfs")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.min_version):
        raise ValueError("--min-version must look like 0.2.0")

    def read_guest(path):
        result = subprocess.run([args.debugfs, "-R", "cat " + path, args.image], capture_output=True, check=True)
        if not result.stdout or len(result.stderr.splitlines()) > 1:
            raise ValueError(f"Cannot read {path}: {result.stderr.decode()}")
        return result.stdout

    files = {}
    for name in BOOT:
        files["bootstrap/" + name] = read_guest("/opt/entry-store/" + name)
    for name in WIFI:
        files["wifi/" + name] = read_guest("/opt/mini-extensions/" + name)
    if files["bootstrap/release.pem"].strip() != args.public_key.read_bytes().strip():
        raise ValueError("Image does not use the publisher's Store key")
    if files["bootstrap/release-url"].decode().strip() != CHANNEL:
        raise ValueError("Image does not use the Store beta channel")
    if files["bootstrap/store-update.sh"] != (HERE / "store-update.sh").read_bytes():
        raise ValueError("Image carries another store-update.sh; rebuild it")
    if files["bootstrap/bootstrap-generation"] != (HERE / "bootstrap-generation").read_bytes():
        raise ValueError("Image carries another bootstrap generation; rebuild it")
    if b"enable-vehicle" not in files["bootstrap/store-switch"]:
        raise ValueError("Image lacks the vehicle slot switch; rebuild it")
    firmware = read_guest("/etc/version").decode().splitlines()[0].strip()
    builds = sorted({firmware, *args.firmware})
    if not all(re.fullmatch(r"[0-9]{12}", build) for build in builds):
        raise ValueError("Unrecognized firmware build")
    files["hmi.conf"] = (HERE / "hmi-update.conf").read_bytes()
    files["firmware"] = "".join(b + "\n" for b in builds).encode()
    files["min-version"] = (args.min_version + "\n").encode()
    files["LICENSE"] = (HERE.parent / "LICENSE").read_bytes()
    files["DISCLAIMER.md"] = (HERE.parent / "DISCLAIMER.md").read_bytes()
    sums = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in sorted(files.items()))
    files["SHA256SUMS"] = sums.encode()
    files["install.sh"] = (HERE / "vehicle_install.sh").read_bytes()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.output, "x:gz", format=tarfile.USTAR_FORMAT) as archive:
        for directory in (TOP, TOP + "/bootstrap", TOP + "/wifi"):
            info = tarfile.TarInfo(directory)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            archive.addfile(info)
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(f"{TOP}/{name}")
            info.size = len(data)
            info.mode = 0o755 if Path(name).name in EXECUTABLE else 0o644
            archive.addfile(info, io.BytesIO(data))
    if args.signing_key:
        subprocess.run(["openssl", "dgst", "-sha256", "-sign", args.signing_key,
                        "-out", str(args.output) + ".sig", args.output], check=True)
    print(args.output, "firmware", " ".join(builds))


if __name__ == "__main__":
    main()
