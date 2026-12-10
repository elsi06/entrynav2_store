"""Drive the Store and Android Auto restart prompts with the emulator's rotary controller."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from check_self_update import DOWN, PRESS, UP, logged, open_apps, settings, wait_for


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--android-auto", action="store_true", help="test the installed app’s head unit restart")
    parser.add_argument("--version", default="0.2.4")
    parser.add_argument("--emulator", type=Path, default=Path(__file__).resolve().parents[2] / "EntryEvo-Emulator")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path.insert(0, str(emulator))
    import product_vm

    output = args.output.resolve()
    output.mkdir()
    setup = (emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    entries = "grep -ac 'recording state 3750 for app' /run/dlt-receive.log"
    prompt = (f"before=$({entries}) || :\n" + PRESS +
              wait_for(f'test "$({entries})" -gt "$before"') + "#sleep 3\n")
    # A slow HMI drops a control's events while the previous action still runs: answer a prompt,
    # then wait until the HMI finished that action before the next press.
    done = "grep -ac 'CRemoteAppAction::onActionDone' /run/dlt-receive.log"
    answer = (f"actions=$({done}) || :\n" + PRESS +
              wait_for(f'test "$({done})" -gt "$actions"') + "#sleep 2\n")
    pending = "/opt/entry-store/pending"
    commands = output / "commands"
    bind = "mount --bind /export/record-systemctl /bin/systemctl\n"
    if args.android_auto:
        # The app screen opens on Check for updates; the restart control is the first row.
        top = UP * 5
        actions = (open_apps() + DOWN + PRESS + logged("/run/hmi.log", "EntryStore Android Auto action=0") +
                   "#sleep 3\n#screenshot\n" + top + prompt + "#screenshot\n" + answer +
                   "test ! -e /run/restart-command\n" + top + prompt + DOWN + answer +
                   # The whole head unit restarts: an HMI-only restart can leave Android Auto's display black.
                   wait_for('test "$(cat /run/restart-command)" = "--no-block reboot"'))
        commands.write_text(bind + "mkdir -p /opt/entry-store-aa/1.0.0 && "
                            "ln -s 1.0.0 /opt/entry-store-aa/active\n" + setup + actions)
    else:
        commands.write_text(bind + "echo 99.0.0 > /run/entry-store-available\n" + setup +
            settings(args.version) + prompt + "#screenshot\n" +
            answer + "! grep -q 'EntryStore update requested' /run/hmi.log\n" +
            prompt + DOWN + answer + logged("/run/hmi.log", "EntryStore update requested") +
            logged("/run/hmi.log", "EntryStore update result=1") +
            f"echo 'A B' > {pending}\n" + prompt + "#screenshot\n" +
            answer + "test ! -e /run/restart-command\n" +
            prompt + f"rm {pending}\n" + DOWN + answer + "test ! -e /run/restart-command\n" +
            f"echo 'A B' > {pending}\n" + prompt + DOWN + PRESS +
            wait_for('test "$(cat /run/restart-command)" = "--no-block reboot"')
        )
    with tempfile.TemporaryDirectory(dir=output) as temp:
        base = Path(temp)
        seed = base / "seed"
        seed.mkdir()
        helper = seed / "record-systemctl"
        helper.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> /run/restart-command\n')
        helper.chmod(0o755)
        disk = base / "guest.ext4"
        subprocess.run(["cp", "-c", args.image.resolve(), disk], check=True)
        product_vm.run(SimpleNamespace(commands=commands, probe=False, width=1280, height=480, display="none"),
                       run_dir=output, seed_dir=seed, persistent_image=disk)
    log = (output / "shell-run.log").read_text(errors="replace")
    codes = dict(re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$", log, re.M))
    failed = [i for i, line in enumerate(commands.read_text().splitlines(), 1)
              if line and not line.startswith("#") and codes.get(str(i)) != "0"]
    if failed:
        raise RuntimeError(f"Failed commands {failed}. See {output/'shell-run.log'}")
    if args.android_auto:
        print("PASS Android Auto restart cancellation and confirmed head unit restart")
        return
    print("PASS explicit update and restart consent, cancellation and stale pending record")


if __name__ == "__main__":
    main()
