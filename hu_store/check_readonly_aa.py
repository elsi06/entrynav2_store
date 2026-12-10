"""Install the original signed Android Auto package from iDrive with a read-only root and an isolated WLAN."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace

from check import FILES, REPO, installed, operation
from check_self_update import DOWN, PRESS, UP, logged
from check_wifi import prepare_wifi_test

HERE = Path(__file__).resolve().parent


def response(seed, path, data):
    target = seed / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(f"HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)


def fixture(seed, archive):
    version = re.fullmatch(r"entrynav2-android-auto-(\d+\.\d+\.\d+)-armhf\.tar", archive.name)[1]
    data = archive.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    prefix = f"{REPO}/releases/download/v{version}/"
    assets = []
    for name, content in ((archive.name, data), (archive.name + ".sha256", f"{digest}  {archive.name}\n".encode())):
        response(seed, prefix + name, content)
        assets.append({"name": name, "browser_download_url": "https://github.com/" + prefix + name,
                       "digest": "sha256:" + hashlib.sha256(content).hexdigest()})
    response(seed, f"repos/{REPO}/releases/latest", json.dumps(
        {"tag_name": "v" + version, "draft": False, "prerelease": False, "assets": assets}).encode())
    with tarfile.open(archive) as tar:
        for name in FILES:
            entry = tar.getmember(f"entrynav2-android-auto-{version}/{name}")
            assert entry.isfile()
            path = seed / "reference" / ("bin" if name.startswith("opt/aa/") else "plugin") / Path(name).name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(tar.extractfile(entry).read())
        damaged = bytearray(data)
        damaged[tar.getmember(f"entrynav2-android-auto-{version}/UPDATE.sig").offset_data] ^= 1
        (seed / "bad.tar").write_bytes(damaged)
    return version, hashlib.sha256(damaged).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("image", "archive", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path[:0] = [str(emulator), str(emulator / "android_auto"), str(emulator / "android_auto/tests")]
    import product_vm
    from build import arm_compiler
    output = args.output.resolve()
    output.mkdir()
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        base = Path(tmp)
        seed = prepare_wifi_test(base, emulator)
        subprocess.run([*arm_compiler(), HERE / "test_aa_write_guard.c", HERE / "aa_write_window.c",
                        "-o", seed / "interrupt-installer"], check=True)
        ver, bad_hash = fixture(seed, args.archive)
        wifi = (HERE / "wifi-test.cmds").read_text().split('ip route show proto')[0].replace("sleep 500", "sleep 1800")
        hmi = (emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
        ro = 'awk \'$2=="/" && $3=="ext4" && $4~/^ro,/{ok=1} END{exit !ok}\' /proc/mounts\n'
        boot = """mkdir /export/var-local /export/volatile && cp -a /var/local/. /export/var-local && cp -a /var/volatile/. /export/volatile
mount --bind /export/var-local /var/local && mount -o remount,bind,rw,nosuid,nodev,noexec /var/local && mount --bind /export/volatile /var/volatile
sed -e 's/^MostPlugin=.*/MostPlugin=dummyplugin/' -e 's|^#LogFiles=.*|LogFiles=/dev/stdout|' /usr/local/etc/vmostd.conf >/tmp/lab-vmost.conf && mount --bind /tmp/lab-vmost.conf /usr/local/etc/vmostd.conf
dbus-uuidgen >/tmp/lab-machine-id && mount --bind /tmp/lab-machine-id /etc/machine-id
"""
        enter = ("for attempt in 1 2 3; do lab_knob_press; for i in $(seq 1 9); do "
                 "grep -aq 'recording state 10 for app' /run/dlt-receive.log && break 2; sleep 1; done; done\n")
        script = output / "commands"
        script.write_text("date -u -s '" + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") + "'\n" +
            boot + wifi + "mount -o remount,ro /\n" + ro +
            '/export/interrupt-installer; test "$?" -eq 137\n' +
            'for i in $(seq 1 10); do grep -q " / ext4 ro," /proc/mounts && break; sleep 1; done\n' + ro + hmi +
            "lab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n" + DOWN*3 + enter +
            logged("/run/dlt-receive.log", "recording state 10 for app") + "#sleep 3\n" + DOWN + PRESS +
            logged("/run/hmi.log", "EntryStore Android Auto action=0") + operation("check") +
            f'test "$(cat /run/entry-store-aa/current/VERSION)" = {ver}\n' + ro +
            'set -- /run/entry-store-aa-tools.*/aa-install; test "$#" = 1 && t=${1%/*}\n' +
            f'if "$t/aa-install" install {ver} /export/bad.tar {bad_hash}; then false; else test ! -e /opt/entry-store-aa; fi\n' + ro +
            # Offered: Install, Check for updates, Release notes, Description.
            UP*10 + operation("install") + installed(ver, "reference") + ro + "#screenshot\n" +
            'awk \'$2=="/var/local" && $4~/noexec/{ok=1} END{exit !ok}\' /proc/mounts\n' +
            # Installed: Restart head unit, Check for updates, Release notes, Description, Delete.
            UP*10 + DOWN*4 + operation("delete") + 'test ! -e /opt/entry-store-aa && test ! -L /opt/aa && test ! -L /opt/hmi/data/ro/Plugins/EntryAad\n' + ro +
            f'if "$t/store-install" install android-auto {REPO} {ver} /run/missing-slot; then false; else test ! -e /opt/entry-store-aa/active; fi\n' + ro)
        disk = base / "guest.ext4"
        subprocess.run(["cp", "-c", args.image.resolve(), disk], check=True)
        product_vm.run(SimpleNamespace(commands=script, probe=False, width=1280, height=480, display="none"),
                       run_dir=output, seed_dir=seed, persistent_image=disk)
    codes = dict(re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$", (output/"shell-run.log").read_text(errors="replace"), re.M))
    failures = [i for i, line in enumerate(script.read_text().splitlines(), 1)
                if line and not line.startswith("#") and codes.get(str(i)) != "0"]
    if failures:
        raise RuntimeError(f"Failed guest commands {failures} in {output}")
    print("PASS iDrive install and delete via home Wi-Fi, signed files, failure cleanup, root ro and data noexec")


if __name__ == "__main__":
    main()
