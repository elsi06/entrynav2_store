"""Check that a confirmed Store plugin refreshes an older bootstrap from the iDrive menu.

The emulator image is switched to the vehicle layout (helpers in /opt/entry-store/wifi,
updater state on a separate writable /var/local, read-only /) and its bootstrap is
marked as the first generation. Opening Store settings and checking for updates
must then bring the bootstrap to the plugin's generation and leave / read-only."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from check_self_update import HMI, PRESS, logged, settings

PREPARE = '''root=/opt/entry-store; state=/var/local/data/entry-store/updater
cd /tmp; mount -o remount,rw /
mv /opt/mini-extensions "$root/wifi" && ln -s "$root/wifi" /opt/mini-extensions
mkdir /export/var-local && cp -a /var/local/. /export/var-local && mount --bind /export/var-local /var/local && mount -o remount,bind,rw,nosuid,nodev,noexec /var/local
sed -e 's/^MostPlugin=.*/MostPlugin=dummyplugin/' -e 's|^#LogFiles=.*|LogFiles=/dev/stdout|' /usr/local/etc/vmostd.conf > /tmp/lab-vmost.conf && mount --bind /tmp/lab-vmost.conf /usr/local/etc/vmostd.conf
dbus-uuidgen >/tmp/lab-machine-id && mount --bind /tmp/lab-machine-id /etc/machine-id
mkdir -p /export/volatile && cp -a /var/volatile/. /export/volatile && mount --bind /export/volatile /var/volatile
mkdir -p "$state" && ln -s "$root/slots" "$state/slots" && ln -s slots/A "$state/current"
"$root/store-switch" enable-vehicle && test "$(readlink "$root/current")" = "$state/current"
cp "$root/store-update.sh" /tmp/new-update.sh && cp "$root/wifi/access.sh" /tmp/new-access.sh
rm "$root/bootstrap-generation" && echo '# generation 1' >> "$root/store-update.sh" && echo '# generation 1' >> "$root/wifi/access.sh"
! cmp -s /tmp/new-update.sh "$root/store-update.sh"
sync; mount -o remount,ro / && awk '$2=="/" && $3=="ext4" && $4~/^ro,/{ok=1} END{exit !ok}' /proc/mounts
'''

VERIFY = '''test "$(cat "$root/bootstrap-generation")" = 2
cmp /tmp/new-update.sh "$root/store-update.sh" && cmp /tmp/new-access.sh "$root/wifi/access.sh"
awk '$0=="bootstrap 2"{found=1} END{exit !found}' /run/entry-store-boot.log
test "$(readlink "$root/current")" = "$state/current" && test "$(cat "$root/current/VERSION")" = 1.0.0
ls -la "$root" "$root/wifi" && cat /run/entry-store-boot.log
awk '$2=="/" && $3=="ext4" && $4~/^ro,/{ok=1} END{exit !ok}' /proc/mounts
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Store image from build_image.py (version 1.0.0, lab release URL)")
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=Path(__file__).resolve().parents[2] / "EntryEvo-Emulator")
    args = parser.parse_args()
    sys.path.insert(0, str(args.emulator.resolve()))
    import product_vm

    output = args.output.resolve()
    output.mkdir(parents=True)
    setup = (args.emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    script = (PREPARE + setup + settings("1.0.0") +
              PRESS + logged(HMI, "EntryStore check result=", 110) + "#sleep 2\n#screenshot\n" + VERIFY)
    commands = output / "controls.cmds"
    commands.write_text(script)
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        disk = Path(temporary) / "private.ext4"
        subprocess.run(["cp", "-c", args.image.resolve(), disk], check=True)
        options = SimpleNamespace(commands=commands, probe=False, width=1280, height=480, display="none")
        product_vm.run(options, run_dir=output, seed_dir=None, persistent_image=disk)
    log = (output / "shell-run.log").read_text(errors="replace")
    statuses = dict(re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$", log, re.M))
    failed = [line for i, line in enumerate(script.splitlines(), 1)
              if line and not line.startswith("#") and statuses.get(str(i)) != "0"]
    if failed:
        raise SystemExit(f"Failed command(s) {failed}. See {output / 'shell-run.log'}")
    print("PASS confirmed Store plugin refreshed the bootstrap from the iDrive menu; / stayed read-only")


if __name__ == "__main__":
    main()
