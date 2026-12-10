"""Drive the staged-update restart prompt with the emulator's rotary controller."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from check_self_update import DOWN, PRESS, logged, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--version", default="0.2.3")
    parser.add_argument("--emulator", type=Path, default=Path(__file__).resolve().parents[2] / "EntryEvo-Emulator")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path.insert(0, str(emulator))
    import product_vm

    output = args.output.resolve()
    output.mkdir()
    setup = (emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    prompt = PRESS + logged("/run/dlt-receive.log", "recording state 3750 for app")
    pending = "/opt/entry-store/pending"
    commands = output / "commands"
    commands.write_text(
        "mount --bind /export/record-systemctl /bin/systemctl\n" + setup +
        settings(args.version) + prompt + "#screenshot\n" +
        PRESS + "! grep -q 'EntryStore update requested' /run/hmi.log\n" +
        prompt + DOWN + PRESS + logged("/run/hmi.log", "EntryStore update requested") +
        logged("/run/hmi.log", "EntryStore update result=1") +
        f"echo 'A B' > {pending}\n" + prompt + "#screenshot\n" +
        PRESS + "test ! -e /run/restart-command\n" +
        prompt + f"rm {pending}\n" + DOWN + PRESS + "test ! -e /run/restart-command\n" +
        f"echo 'A B' > {pending}\n" + prompt + DOWN + PRESS +
        'test "$(cat /run/restart-command)" = "--no-block reboot"\n'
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
    print("PASS explicit update and restart consent, cancellation and stale pending record")


if __name__ == "__main__":
    main()
