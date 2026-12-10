"""Drive a catalog app through the generic iDrive menu against a signed HTTPS fixture."""
import argparse
from datetime import datetime, timezone
import json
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
APP = "sample-reader"
REPO = "StoreLab/sample-reader"


def releases(work, seed, key):
    payload = work / "payload"
    (payload / "bin").mkdir(parents=True)
    feed = seed / REPO / "releases/latest/download"
    feed.mkdir(parents=True)
    # 1.1.0 adds wifi, so its update review shows only that permission.
    for v, permissions in (("1.0.0", ["network"]), ("1.1.0", ["network", "wifi"])):
        (payload/"bin/reader").write_text(f"#!/bin/sh\necho {v}\n")
        notes = work/"notes"
        notes.write_text(f"Package update {v} for the emulator.\n")
        assets = work/v
        package(APP, REPO, v, payload, assets, key, notes, permissions=permissions)
        target = feed if v == "1.0.0" else seed/"new-release"
        target.mkdir(exist_ok=True)
        for f in assets.iterdir():
            data = f.read_bytes()
            header = f"HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n"
            (target/f.name).write_bytes(header.encode("ascii")+data)


def commands(emulator):
    setup = (emulator/"android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    network = (HERE/"wifi-test.cmds").read_text().split('"$w" off')[0]
    def wait(path, pattern, count=1):
        quoted = shlex.quote(pattern)
        return (f'for i in $($BB seq 1 80); do test "$($BB grep -aFc {quoted} {path})" -ge {count} && break; '
                f'$BB sleep 1; done; test "$($BB grep -aFc {quoted} {path})" -ge {count}\n#sleep 2\n')
    def result(operation, code=0, count=1):
        return wait("/run/hmi.log", f"EntryStore Sample reader operation={operation} result={code}", count)
    down = "lab_knob_turn -1\n#sleep 2\n"
    press = "lab_knob_press\n#sleep 3\n"
    top = "lab_knob_turn 1\n#sleep 1\n" * 10  # the dial stops at the first visible control
    def at(row):
        # The app screen lists only the controls that apply to the app's state.
        return top + down*row + press
    def review(listed, count=1):
        return wait("/run/hmi.log", f"EntryStore Sample reader review={listed}", count) + "#screenshot\n"
    approved = f"/var/local/data/entry-store/permissions/{APP}"
    offer = f"/run/entry-store-app-offers/{APP}"
    slots = f"/opt/entry-store-apps/{APP}"
    binpath = f"{slots}/active/bin/reader"
    feed = f"/export/{REPO}/releases/latest/download"
    return (f"date -u -s '{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}'\n" + network + setup +
            "lab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n" + down*3 +
            wait("/run/dlt-receive.log","Preview for entryPoint of app 'MiniExtensions'") +
            press + wait("/run/dlt-receive.log","recording state 10 for app") +
            down*2 + press + wait("/run/hmi.log","EntryStore Sample reader action=0") + "#screenshot\n" +
            # Not installed and not checked: Check for updates, Description. The check has the focus.
            press + result("check") + f'test "$($BB cat {offer}/PERMISSIONS)" = network\n#screenshot\n' +
            # Offered: Install, Check, Release notes, Description. Install opens the review on Cancel.
            at(0) + review("network") + press +
            wait("/run/hmi.log", "EntryStore Sample reader review=cancel") + f"test ! -e {slots}\n" +
            at(0) + review("network", 2) + down + press + result("install") +
            f'test "$({binpath})" = 1.0.0 && test "$($BB cat {approved}/1.0.0)" = network\n#screenshot\n' +
            # Installed: Check, Release notes, Description, Delete, Delete app data.
            f"$BB cp /export/new-release/* {feed}/\n" +
            at(0) + result("check", count=2) + f'test "$($BB cat {offer}/NEW_PERMISSIONS)" = wifi\n' +
            # Newer release: Update, Check, Release notes, Description, Delete, Delete app data.
            at(2) + wait("/run/hmi.log","EntryStore notes version=1.1.0 available=1") + "#screenshot\n" +
            "lab_hardkey_press BACK\n#sleep 4\n" +
            f"$BB cp {feed}/bin--reader /tmp/original-reader && $BB cp {feed}/RELEASE_NOTES.txt {feed}/bin--reader\n" +
            # The last review ended on Install; a new one still opens on Cancel.
            at(0) + review("wifi") + press + wait("/run/hmi.log", "EntryStore Sample reader review=cancel", 2) +
            at(0) + review("wifi", 2) + down + press + result("update",5) +
            f'test "$({binpath})" = 1.0.0\n' +
            f"$BB cp /tmp/original-reader {feed}/bin--reader\n" + at(0) + review("wifi", 3) +
            down + press + result("update") +
            f'test "$({binpath})" = 1.1.0 && test "$($BB cat {approved}/1.1.0)" = network,wifi && '
            f'test -e {approved}/1.0.0\n#screenshot\n' +
            # Up to date with a kept slot: Check, Release notes, Description, Restore version 1.0.0, Delete, Delete app data.
            f'test "$($BB readlink {slots}/previous)" = 1.0.0\n' + at(3) + result("rollback") +
            f'test "$({binpath})" = 1.0.0 && test ! -e {slots}/previous && test ! -e {slots}/1.1.0\n#screenshot\n' +
            f'test "$($BB readlink {slots}/active)" = 1.0.0\n' +
            # Rolled back, 1.1.0 offered again: Update, Check, Release notes, Description, Delete, Delete app data.
            at(4) + result("delete") + f"test ! -e {slots} && test ! -e {approved}\n#screenshot\n")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1]/"EntryEvo-Emulator")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path[:0] = [str(emulator), str(emulator/"android_auto"), str(emulator/"android_auto/tests")]
    import product_vm
    out = args.output.resolve()
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        key = work/"publisher.key"
        subprocess.run(["openssl","genpkey","-algorithm","RSA","-pkeyopt","rsa_keygen_bits:2048","-out",key],
                       stderr=subprocess.DEVNULL,check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",work/"release.pem"],check=True)
        config = work/"catalog.json"
        config.write_text(json.dumps([dict(id=APP, name="Sample reader", repository=REPO, public_key="release.pem")]))
        image = work/"image.ext4"
        subprocess.run([sys.executable,HERE/"build_image.py",image,"--emulator",emulator,"--app-catalog",config],check=True)
        seed = prepare_wifi_test(work,emulator)
        releases(work, seed, key)
        script = out/"controls.cmds"
        script.write_text(commands(emulator))
        product_vm.run(SimpleNamespace(commands=script,probe=False,width=1280,height=480,display="none"),
                       run_dir=out,seed_dir=seed,persistent_image=image)
    log = (out/"shell-run.log").read_text(errors="replace")
    results = dict(re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$",log,re.M))
    for i,line in enumerate(script.read_text().splitlines(),1):
        if line and not line.startswith("#") and results.get(str(i)) != "0":
            raise RuntimeError(f"Failed command {i}: {line}")
    print("PASS: signed native catalog app reviewed, installed, previewed, updated, rolled back and deleted through iDrive")


if __name__ == "__main__":
    main()
