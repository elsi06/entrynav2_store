"""Drive two Store updates across three cold boots of one private emulator disk."""
import argparse
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

STORE = "/opt/entry-store"
DLT = "/run/dlt-receive.log"
HMI = "/run/hmi.log"
BOOT = "/run/entry-store-boot.log"
DOWN = "lab_knob_turn -1\n#sleep 2\n"
PRESS = "lab_knob_press\n#sleep 3\n"
UP = "lab_knob_turn 1\n#sleep 2\n"


def wait_for(command, seconds=45):
    return (f"#timeout {seconds + 30}\n"
            f"for i in $($BB seq 1 {seconds}); do ({command}) && break; $BB sleep 1; done; "
            f"({command})\n")


def logged(path, text, seconds=45):
    return wait_for(f"$BB grep -aFq {shlex.quote(text)} {path}", seconds)


def open_apps():
    return ("lab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n" + DOWN * 3 +
            logged(DLT, "Preview for entryPoint of app 'MiniExtensions'") +
            "for attempt in 1 2 3; do lab_knob_press; for i in $(seq 1 9); do "
            "grep -aq 'recording state 10 for app' /run/dlt-receive.log && break 2; sleep 1; done; done\n" +
            logged(DLT, "recording state 10 for app") + "#sleep 2\n")


def settings(version):
    return (open_apps() + DOWN * 4 +
            PRESS + logged(HMI, f"EntryStore settings version={version}") + "#sleep 2\n#screenshot\n")


def version_of(package):
    value = (package / "VERSION").read_text().strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError(f"Unexpected fixture version: {value}")
    return value


def read_notes(package, version):
    has_notes = (package / "RELEASE_NOTES.txt").is_file()
    # After the check: Update store, Check for updates, Release notes.
    script = (UP * 5 + DOWN * 2 + PRESS +
              logged(HMI, f"EntryStore notes version={version} available={int(has_notes)}") +
              logged(DLT, "recording state 96 for app") + "#sleep 3\n#screenshot\n")
    if has_notes:
        script += ("$BB tail -n +2 /run/entry-store-notes > /tmp/store-notes-body && "
                   "$BB cmp /export/store-release/RELEASE_NOTES.txt /tmp/store-notes-body\n" +
                   PRESS + logged(HMI, "EntryStore notes page=2/") + "#sleep 2\n#screenshot\n")
    else:
        script += 'test "$($BB cat /run/entry-store-notes)" = ' + version + "\n"
    return (script + f"test ! -e {STORE}/pending\n" +
            "lab_hardkey_press BACK\n#sleep 4\n" + UP * 5)


def boot(product_vm, disk, destination, setup, version, package=None, outcome=None, attempted=None):
    destination.mkdir()
    with tempfile.TemporaryDirectory(dir=destination) as directory:
        seed = Path(directory)
        if package:
            shutil.copytree(package, seed / "store-release")
        if outcome == "rollback":
            # Send the normal VMOST startup sequence to the replacement HMI.
            setup = setup.replace("lab_start_hmi\n", "lab_start_hmi\n" +
                                  logged(BOOT, f"rollback {version}", 300), 1)
        script = setup
        if outcome:
            script += logged(BOOT, f"{outcome} {version}", 220)
            script += f"test ! -e {STORE}/pending\n"
        script += (f'test "$($BB cat {STORE}/current/VERSION)" = {version}\n'
                   f'slot=$($BB readlink -f {STORE}/current); '
                   '$BB grep -lF "$slot/libMiniExtensions.so" /proc/[0-9]*/maps\n')
        script += settings(version)
        if package:
            candidate = version_of(package)
            # Without a known release only Check for updates is shown, and it has the focus.
            script += (PRESS + logged(HMI, "EntryStore check result=0", 110) +
                       f'test "$($BB cat /run/entry-store-available)" = {candidate}\n' +
                       "#sleep 2\n#screenshot\n" + read_notes(package, candidate) +
                       PRESS + logged(DLT, "recording state 3750 for app") + DOWN + PRESS + logged(HMI, "EntryStore update requested") +
                       logged(HMI, "EntryStore update result=0", 110) +
                       f"test -s {STORE}/pending\n" +
                       f'test "$($BB cat {STORE}/current/VERSION)" = {version}\n' +
                       "#sleep 2\n#screenshot\n")
        if outcome:
            script += f"$BB cp {BOOT} /export/store-boot.log\n"
        commands = destination / "controls.cmds"
        commands.write_text(script)
        options = SimpleNamespace(commands=commands, probe=False, width=1280, height=480, display="none")
        product_vm.run(options, run_dir=destination, seed_dir=seed, persistent_image=disk)

    log = (destination / "shell-run.log").read_text(errors="replace")
    statuses = dict(re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$", log, re.M))
    failed = [line for i, line in enumerate(script.splitlines(), 1)
              if line and not line.startswith("#") and statuses.get(str(i)) != "0"]
    if failed:
        raise RuntimeError(f"{destination.name}: failed command(s) {failed}. See {destination/'shell-run.log'}")
    if outcome:
        history = (destination / "export/store-boot.log").read_text().splitlines()
        if history != [f"trial {attempted}", f"{outcome} {version}"]:
            raise RuntimeError(f"Unexpected boot history in {destination}: {history}")
    print(f"PASS {destination.name}: Store {version} opened through iDrive", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("fixtures", type=Path, help="directory containing good/ and bad/ signed release fixtures")
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=Path(__file__).resolve().parents[2] / "EntryEvo-Emulator")
    args = parser.parse_args()
    sys.path.insert(0, str(args.emulator.resolve()))
    import product_vm

    good = args.fixtures / "good"
    bad = args.fixtures / "bad"
    version = version_of(good)
    if version == "1.0.0" or version_of(bad) == version:
        parser.error("Expected distinct images for the base, the successful update and the failed update")
    output = args.output.resolve()
    output.mkdir(parents=True)
    setup = (args.emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        disk = Path(temporary) / "private.ext4"
        subprocess.run(["cp", "-c", args.image.resolve(), disk], check=True)
        boot(product_vm, disk, output / "01-update", setup, "1.0.0", good)
        boot(product_vm, disk, output / "02-updated", setup, version, bad, "confirmed", version)
        boot(product_vm, disk, output / "03-restored", setup, version, outcome="rollback", attempted=version_of(bad))


if __name__ == "__main__":
    main()
