"""Enroll a GitHub repository through iDrive and exercise its signed app across two boots."""
import argparse
import hashlib
from datetime import datetime, timezone
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from app_package import package
from check_wifi import prepare_wifi_test

HERE = Path(__file__).resolve().parent
REPO = "a/b"
APP = "sample-reader"
TITLE = "Sample reader"
EXECUTABLE = f"/opt/entry-store-apps/{APP}/active/bin/reader"
SOURCE = f"/var/local/data/entry-store/sources/{APP}"
PRESS = "lab_knob_press\n#sleep 2\n"
DOWN = "lab_knob_turn -1\n#sleep 1\n"
UP = "lab_knob_turn 1\n#sleep 1\n"


def release(directory, key, version, seed, channel):
    work = directory / version
    payload = work / "payload"
    (payload / "bin").mkdir(parents=True)
    (payload / "bin/reader").write_text(f"#!/bin/sh\necho {version}\n")
    notes = work / "notes"
    notes.write_text(f"Release notes for reader {version}.\n")
    description = seed / "expected-description"
    description.write_text("Browse saved café guides.\n"
                           "Read them offline.\n"
                           "Use the iDrive dial.\n"
                           "Choose a city to begin.\n", encoding="utf-8")
    assets = work / "assets"
    package(APP, REPO, version, payload, assets, key, notes, name=TITLE, description=description)
    (seed / "expected-key.pem").write_bytes((assets / "store-source-key.pem").read_bytes())
    der = subprocess.check_output(["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER"])
    (seed / "expected-fingerprint").write_text(hashlib.sha256(der).hexdigest().upper() + "\n")
    feed = seed / REPO / channel
    feed.mkdir(parents=True)
    for asset in assets.iterdir():
        data = asset.read_bytes()
        headers = f"HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n"
        (feed / asset.name).write_bytes(headers.encode("ascii") + data)


def wait_for(log, message):
    pattern = shlex.quote(message)
    return (f"for i in $($BB seq 1 24); do $BB grep -aFq {pattern} {log} && break; "
            f"$BB sleep 1; done; $BB grep -aFq {pattern} {log}\n#sleep 2\n")


def hmi(message):
    return wait_for("/run/hmi.log", f"EntryStore {message}")


def operation(name, code=0):
    return hmi(f"{TITLE} operation={name} result={code}")


# Moves the files the running system keeps open off /, so / can be remounted read-only later.
# The copies live on /export, which this run discards: only the last phase may use it.
RELOCATE = """mkdir /export/var-local /export/volatile && cp -a /var/local/. /export/var-local && cp -a /var/volatile/. /export/volatile
mount --bind /export/var-local /var/local && mount -o remount,bind,rw,nosuid,nodev,noexec /var/local && mount --bind /export/volatile /var/volatile
"""


def open_repositories(emulator, position=3, opened="repositories opened", relocate=False):
    network = (HERE / "wifi-test.cmds").read_text().split('"$w" off')[0]
    setup = (emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    return (f"date -u -s '{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}'\n" + (RELOCATE if relocate else "") +
            network + setup +
            "lab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n" + DOWN * 3 +
            wait_for("/run/dlt-receive.log", "Preview for entryPoint of app 'MiniExtensions'") +
            PRESS + wait_for("/run/dlt-receive.log", "recording state 10 for app") +
            DOWN * position + PRESS + hmi(opened))


def turn(steps):
    return f"lab_knob_turn {steps}\n#sleep 1\n" if steps else ""


def spell(text):
    """Type on the iDrive URL speller and select OK.

    Its ring runs a-z, ".", "-", "/", "a@", OK, delete, EN and back to "a"; turning right moves
    forward and it opens on "p". Reach OK backwards from "a" one detent at a time: long turns
    can end one detent short, and delete takes a detent without showing focus.
    """
    ring = "abcdefghijklmnopqrstuvwxyz.-/"
    position, keys = ring.index("p"), ""
    for char in text:
        keys += turn(ring.index(char) - position) + "#screenshot\n" + PRESS
        position = ring.index(char)
    return keys + turn(-position) + turn(-1) + turn(-1) + turn(-1) + "#screenshot\n" + PRESS


def enroll():
    # Add repository opens the speller. OK looks the repository up at once.
    return (f"test ! -e {SOURCE}\n" + PRESS + wait_for("/run/dlt-receive.log", "recording state 1005 for app") +
            spell(REPO) + hmi(f"repository input={REPO} valid=1") + hmi("repository operation=discover result=0") +
            f"test ! -e {SOURCE} && $BB cmp /run/entry-store-source-preview/FINGERPRINT /export/expected-fingerprint\n" +
            wait_for("/run/dlt-receive.log", "recording state 1002 for app") + "#screenshot\n" + PRESS +
            wait_for("/run/dlt-receive.log", "recording state 1003 for app") + "#screenshot\n" + PRESS +
            hmi("repository operation=trust result=0") +
            f'test "$(cat {SOURCE}/REPO)" = {REPO} && $BB cmp {SOURCE}/KEY.pem /export/expected-key.pem\n')


# A vehicle mounts / read-only: updates, deletes and installs must open their own write window
# and leave / read-only again.
READ_ONLY = "awk '$2==\"/\" && $3==\"ext4\" && $4~/^ro,/{ok=1} END{exit !ok}' /proc/mounts\n"
MOUNT_READ_ONLY = "cd /tmp; mount -o remount,ro /\n" + READ_ONLY


def install():
    # Not installed: opening the app checks by itself, Check for updates keeps the focus.
    # Offered: Install, Check for updates (focused), Release notes, Description.
    return (DOWN + PRESS + hmi(f"{TITLE} action=0") + operation("check") +
            DOWN * 2 + PRESS + hmi(f"description app={APP} available=1") +
            f"test ! -e {EXECUTABLE} && $BB cmp /run/entry-store-app-offers/{APP}/DESCRIPTION /export/expected-description\n"
            "#screenshot\n" + PRESS + hmi("description page=2/2") + "#screenshot\n" +
            "lab_hardkey_press BACK\n#sleep 3\n" +
            UP * 5 + PRESS + operation("install") + f'test "$({EXECUTABLE})" = 1.0.0\n#screenshot\n')


def update_and_delete(channel="releases/latest/download"):
    feed = f"/export/{REPO}/{channel}"
    return (f'test "$(cat {SOURCE}/REPO)" = {REPO} && test "$({EXECUTABLE})" = 1.0.0\n' + MOUNT_READ_ONLY +
            DOWN + PRESS + hmi(f"{TITLE} action=0") + PRESS + operation("check") +
            # Newer release: Update, Check for updates, Release notes, Description, Delete, Delete app data.
            UP * 6 + DOWN * 2 + PRESS + hmi("notes version=1.1.0 available=1") + "#screenshot\n" +
            "lab_hardkey_press BACK\n#sleep 3\n" + UP * 6 +
            f"$BB cp {feed}/bin--reader /tmp/good-reader && $BB cp {feed}/RELEASE_NOTES.txt {feed}/bin--reader\n" +
            PRESS + operation("update", 5) + f'test "$({EXECUTABLE})" = 1.0.0\n' +
            f"$BB cp /tmp/good-reader {feed}/bin--reader\n" + PRESS + operation("update") +
            f'test "$({EXECUTABLE})" = 1.1.0\n#screenshot\n' +
            # Up to date with a kept slot: Check, Release notes, Description, Restore version, Delete, Delete app data.
            '"$w" off && test ! -e /sys/class/net/minihome\n' + UP * 6 + DOWN * 4 + PRESS + operation("delete") +
            f"test ! -e /opt/entry-store-apps/{APP} && test -s {SOURCE}/KEY.pem\n#screenshot\n" + READ_ONLY +
            # Removed, 1.1.0 still offered: Install, Check for updates, Release notes, Description, Delete app data.
            UP * 6 + DOWN * 3 + PRESS + hmi(f"description app={APP} available=1") +
            f"$BB cmp /run/entry-store-app-offers/{APP}/DESCRIPTION /export/expected-description\n" +
            # Installing again creates the app's directory on the read-only root, as on a vehicle.
            '"$w" connect 53746f72654c6162 </dev/null && test -s /run/mini-extensions/lease && "$w" internet\n' +
            "lab_hardkey_press BACK\n#sleep 3\n" + UP * 6 + PRESS + operation("install") +
            f'test "$({EXECUTABLE})" = 1.1.0\n#screenshot\n' + READ_ONLY)


def verify(run_dir, script):
    log = (run_dir / "shell-run.log").read_text(errors="replace")
    statuses = dict(re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$", log, re.M))
    for i, line in enumerate(script.read_text().splitlines(), 1):
        if line and not line.startswith("#") and statuses.get(str(i)) != "0":
            raise RuntimeError(f"Failed guest command {i} in {run_dir}: {line}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    parser.add_argument("--migrate-channel", action="store_true",
                        help="Enroll a legacy release and publish its update on the dedicated Store branch")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path[:0] = [str(emulator), str(emulator / "android_auto"), str(emulator / "android_auto/tests")]
    import product_vm
    output = args.output.resolve()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        work = Path(temp)
        disk = work / "test.ext4"
        subprocess.run(["cp", "-c", args.image.resolve(), disk], check=True)
        key = work / "publisher.key"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        channel = "entrynav2-store-v1" if args.migrate_channel else "releases/latest/download"
        for version, controls in (("1.0.0", enroll() + install()), ("1.1.0", update_and_delete(channel))):
            phase = work / version
            phase.mkdir()
            seed = prepare_wifi_test(phase, emulator, hosts=("raw.githubusercontent.com",))
            release_channel = "releases/latest/download" if version == "1.0.0" else channel
            release(work, key, version, seed, release_channel)
            if release_channel == "releases/latest/download":
                raw = seed / REPO / "entrynav2-store-v1"
                raw.mkdir(parents=True)
                for name in ("store-source.txt", "store-package.manifest"):
                    (raw / name).write_bytes(b"HTTP/1.0 404 Not Found\r\nContent-Length: 0\r\n\r\n")
            expected = "latest" if release_channel == "releases/latest/download" else release_channel
            controls += f'test "$(cat {SOURCE}/CHANNEL)" = {expected}\n'
            run_dir = output / version
            run_dir.mkdir()
            script = run_dir / "controls.cmds"
            # The last phase runs on a read-only root, as a vehicle does.
            script.write_text(open_repositories(emulator, relocate=version == "1.1.0") + controls)
            product_vm.run(SimpleNamespace(commands=script, probe=False, width=1280, height=480,
                                           display="none"), run_dir=run_dir, seed_dir=seed, persistent_image=disk)
            verify(run_dir, script)
    print("PASS: iDrive repository enrollment, automatic check, paged description before install, reboot, release notes, update, offline deletion and a new install on a read-only root")


if __name__ == "__main__":
    main()
