"""Drive the Apps lifecycle on a private clone of the emulator image."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=Path(__file__).resolve().parents[2] / "EntryEvo-Emulator")
    args = parser.parse_args()
    sys.path.insert(0, str(args.emulator.resolve()))
    import product_vm

    output = args.output.resolve()
    output.mkdir(parents=True)
    setup = (args.emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    down = "lab_knob_turn -1\n#sleep 2\n"
    press = "lab_knob_press\n#sleep 3\n"
    cache = "/opt/mini-extensions/aa-cache"
    first, latest = "0.13.0-rc.23", "1.0.0"
    active = "/opt/entry-store-aa/active"

    def installed(version):
        return (f'test "$($BB readlink {active})" = {version} && '
                f'(while read kind mode size hash name; do test "$kind" != file || '
                f'$BB cmp "/$name" "{cache}/{version}/${{name##*/}}" || exit 1; done < {cache}/{version}/UPDATE)\n')

    up = "lab_knob_turn 1\n#sleep 1\n"
    removed = ("test ! -e /opt/entry-store-aa && test ! -L /opt/aa && "
               "test ! -L /opt/hmi/data/ro/Plugins/EntryAad\n")
    def wait_log(path, pattern):
        return (f'for i in $($BB seq 1 30); do $BB grep -aFq "{pattern}" {path} && break; '
                f'$BB sleep 1; done; $BB grep -aFq "{pattern}" {path}\n#sleep 2\n')

    dlt = "/run/dlt-receive.log"
    script = output / "controls.cmds"
    script.write_text(setup + "lab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n" +
                      down * 3 + wait_log(dlt, "Preview for entryPoint of app 'MiniExtensions'") + press +
                      wait_log(dlt, "recording state 10 for app") + down + press +
                      wait_log("/run/hmi.log", "EntryStore Android Auto action=0") + "#screenshot\n" +
                      f"$BB mv {cache}/{latest} /tmp/store-latest\n" + press + installed(first) +
                      f"$BB mv /tmp/store-latest {cache}/{latest}\n" +
                      f"$BB mv {cache}/{latest}/EntryAad.xml /tmp/store-plugin.xml\n" +
                      f"echo damaged > {cache}/{latest}/EntryAad.xml\n" +
                      down + press + installed(first) +
                      f"$BB mv /tmp/store-plugin.xml {cache}/{latest}/EntryAad.xml\n" +
                      press + installed(latest) + "#screenshot\n" + down + press + removed +
                      up * 2 + press + installed(latest) + down * 2 + press + removed + "#screenshot\n" +
                      f"$BB mv {cache}/{latest} /tmp/store-latest\n" + up * 2 + press + installed(first) +
                      f"$BB mv /tmp/store-latest {cache}/{latest}\n" +
                      down * 3 + "#screenshot\n" + press +
                      wait_log("/run/hmi.log", f"EntryStore notes version={latest} available=1") +
                      "#screenshot\n" + press + "#screenshot\n" + installed(first))
    options = SimpleNamespace(commands=script, probe=False, width=1280, height=480, display="none")
    with tempfile.TemporaryDirectory(dir=output) as temp:
        disk = Path(temp) / "test.ext4"
        subprocess.run(["cp", "-c", args.image.resolve(), disk], check=True)
        product_vm.run(options, run_dir=output, persistent_image=disk)
    log = (output / "shell-run.log").read_text()
    statuses = re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$", log, re.M)
    expected_statuses = [(str(i), "0") for i, line in enumerate(script.read_text().splitlines(), 1)
                         if line and not line.startswith("#")]
    if statuses != expected_statuses:
        raise RuntimeError(f"Guest check failed: {output}")
    actions = re.findall(r"EntryStore Android Auto action=(\d+) version=(\S*) ok=(\d+)", (output / "export/hmi.log").read_text(errors="replace"))
    expected = [("0", "", "1"), ("1", first, "1"), ("2", first, "0"), ("2", latest, "1"),
                ("3", "", "1"), ("1", latest, "1"), ("3", "", "1"), ("1", first, "1"), ("4", first, "1")]
    if actions != expected:
        raise RuntimeError(f"Unexpected menu actions: {actions}")
    print("PASS: Android Auto installed, updated, deleted and release notes opened through iDrive")


if __name__ == "__main__":
    main()
