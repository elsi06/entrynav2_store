"""Test Android Auto using public GitHub releases, a simulated home WLAN and iDrive."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from check_self_update import DLT, DOWN, HMI, PRESS, UP, logged, wait_for
from check_wifi import prepare_wifi_test

HERE = Path(__file__).resolve().parent
REPO = "Jiraiya43/EntryNav2-Android-Auto"
OLD = "0.13.0-rc.23"
ROOT = "/opt/entry-store-aa"
META = "/run/entry-store-aa/current"
FILES = ["opt/aa/aa-supervisor", "opt/aa/entry-aad", *[
    "opt/hmi/data/ro/Plugins/EntryAad/" + name for name in (
        "libEntryAad.so", "EntryAad.manifest", "EntryAad.xml",
        "EntryAad_ALL_Texts.zip", "EntryAad_ALL_Images.zip")]]


def prepare_reference(seed, cache):
    """Fetch independent published reference bytes. The store cannot use this path as a source."""
    data = subprocess.check_output(["gh", "api", f"repos/{REPO}/releases/latest"])
    (seed / "reference-release.json").write_bytes(data)
    metadata = json.loads(data)
    tag = metadata["tag_name"]
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError(f"Expected a stable release tag, received {tag!r}")
    stable = tag[1:]
    for version in (OLD, stable):
        package = f"entrynav2-android-auto-{version}"
        name = f"{package}-armhf.tar"
        path = cache / name
        if not path.exists():
            subprocess.run(["gh", "release", "download", f"v{version}", "--repo", REPO,
                            "--dir", cache, "--pattern", name], check=True)
        if version == OLD:
            expected_hash = "2eaad77d56890262788395de49bd1827df47810409c3a3cf695f4b3e5cca30f3"
        else:
            sidecar = path.with_suffix(".tar.sha256")
            if not sidecar.exists():
                subprocess.run(["gh", "release", "download", tag, "--repo", REPO,
                                "--dir", cache, "--pattern", sidecar.name], check=True)
            digest, published_name = sidecar.read_text().split()
            if published_name.lstrip("*") != name or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError(f"Invalid checksum file for {version}")
            expected_hash = digest
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
            raise ValueError(f"Invalid independent reference archive for {version}")
        with tarfile.open(path, "r:") as archive:
            reference = seed / ("previous" if version == OLD else "reference")
            for member_name in FILES:
                member = archive.getmember(f"{package}/{member_name}")
                if not member.isfile():
                    raise ValueError(f"Expected a regular file in {name}: {member_name}")
                destination = reference / ("bin" if member_name.startswith("opt/aa/") else "plugin") / Path(member_name).name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.extractfile(member).read())
                destination.chmod(member.mode & 0o777)
            if version == stable:
                archive_bytes = path.read_bytes()
                # Preserve all tar headers. Only the signature payload is damaged.
                damaged = bytearray(archive_bytes)
                damaged[archive.getmember(f"{package}/UPDATE.sig").offset_data] ^= 1
                (seed / "invalid-signature.tar").write_bytes(damaged)
                (seed / "incorrect-hash.tar").write_bytes(archive_bytes + b"damaged")
                valid_hash = hashlib.sha256(archive_bytes).hexdigest()
                damaged_hash = hashlib.sha256(damaged).hexdigest()
    body = metadata.get("body") or ""
    (seed / "reference-notes").write_bytes((stable + "\n" + body.replace("\r", "")).encode("utf-8"))
    return stable, body, valid_hash, damaged_hash


def installed(version, reference):
    result = f'test "$($BB readlink {ROOT}/active)" = {version}\n'
    for path in FILES:
        group = "bin" if path.startswith("opt/aa/") else "plugin"
        result += f"$BB cmp /{path} /export/{reference}/{group}/{Path(path).name}\n"
    return result


def operation(action, code=0, count=1):
    marker = shlex.quote(f"EntryStore Android Auto operation={action} result={code}")
    return PRESS + wait_for(f'test "$($BB grep -aFc {marker} {HMI})" -ge {count}', 170)


def controls(emulator, stable, notes, valid_hash, damaged_hash):
    wifi = (HERE / "wifi-test.cmds").read_text().replace("sleep 500", "sleep 3600")
    online = (HERE / "wifi-github.cmds").read_text().removesuffix('"$w" off\n')
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    hmi = (emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    # Recreate a pre-upgrade store-managed release, on the test clone only.
    seed_old = (f"test ! -e {ROOT} && test ! -e /opt/aa && test ! -e /opt/hmi/data/ro/Plugins/EntryAad\n"
                f"$BB mkdir -p {ROOT} && $BB cp -a /export/previous {ROOT}/{OLD}\n"
                f"$BB ln -s {OLD} {ROOT}/active && $BB ln -s {ROOT}/active/bin /opt/aa && "
                f"$BB ln -s {ROOT}/active/plugin /opt/hmi/data/ro/Plugins/EntryAad\n")
    script = (f"date -u -s '{today}'\n" + wifi + online + hmi + seed_old + installed(OLD, "previous") +
              "lab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n" + DOWN * 3 +
              logged(DLT, "Preview for entryPoint of app 'MiniExtensions'") + PRESS +
              logged(DLT, "recording state 10 for app") + "#sleep 2\n" + DOWN + PRESS +
              logged(HMI, "EntryStore Android Auto action=0") + "#sleep 3\n" + operation("check") +
              f'test "$($BB cat {META}/VERSION)" = {stable}\n')
    script += f'test "$($BB cat {META}/SHA256)" = {valid_hash}\n'
    if len(notes.encode()) < 8187:
        script += f"$BB cmp /export/reference-notes {META}/NOTES\n"
    if notes:
        # Compare a plain-text portion of the independent release body. Publication
        # formatting may differ after Markdown is rendered into the iDrive reader.
        phrase = re.search(r"(?:[A-Za-z]+ ){2}[A-Za-z]+", notes)
        if not phrase:
            raise ValueError("Expected a plain text sample in the public release notes")
        script += f"$BB grep -Fiq {shlex.quote(phrase[0])} {META}/NOTES\n"
    # Newer release: Restart head unit, Update, Check for updates, Release notes, Description, Delete.
    script += (UP * 8 + DOWN * 3 + PRESS + logged(HMI, f"EntryStore notes version={stable} available={int(bool(notes))}") +
               "#sleep 3\n#screenshot\nlab_hardkey_press BACK\n#sleep 4\n" +
               "set -- /run/entry-store-aa-tools.*/aa-install; test -x \"$1\" && verifier=$1\n" +
               f'"$verifier" update {stable} /export/incorrect-hash.tar {valid_hash}; test $? -eq 1\n' +
               installed(OLD, "previous") +
               f'"$verifier" update {stable} /export/invalid-signature.tar {damaged_hash}; test $? -eq 1\n' +
               installed(OLD, "previous") +
               # Newer release: Restart head unit, Update, Check for updates, Release notes, Description, Delete.
               UP * 8 + DOWN + operation("update") + installed(stable, "reference") + "#sleep 2\n#screenshot\n" +
               # The menu hides Update once current; the adapter still refuses a repeated update.
               'set -- /run/entry-store-aa-tools.*/aa-upstream; test -x "$1" && upstream=$1\n' +
               f'"$upstream" update {stable}; test $? -eq 2\n' + installed(stable, "reference"))
    removed = (f"test ! -e {ROOT} && test ! -L /opt/aa && test ! -L /opt/hmi/data/ro/Plugins/EntryAad\n")
    # Current with a kept slot: Restart, Check, Release notes, Description, Restore version, Delete.
    script += (UP * 8 + DOWN * 5 + operation("delete") + removed +
               # Removed, still offered: Install, Check, Release notes, Description.
               UP * 8 + operation("install") + installed(stable, "reference") +
               # Fresh install: Restart, Check, Release notes, Description, Delete.
               UP * 8 + DOWN * 4 + operation("delete", count=2) + removed +
               '#screenshot\n"$w" off\n')
    return script


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reference-cache", type=Path, help="cache of official tar files used for independent comparisons")
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path[:0] = [str(emulator), str(emulator / "android_auto"), str(emulator / "android_auto/tests")]
    import product_vm

    output = args.output.resolve()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=output) as directory:
        temp = Path(directory)
        seed = prepare_wifi_test(temp, emulator)
        cache = args.reference_cache or (temp / "reference-cache")
        cache.mkdir(exist_ok=True, parents=True)
        script = output / "controls.cmds"
        script.write_text(controls(emulator, *prepare_reference(seed, cache)))
        options = SimpleNamespace(commands=script, probe=False, width=1280, height=480, display="none")
        disk = temp / "test.ext4"
        subprocess.run(["cp", "-c", args.image.resolve(), disk], check=True)
        run_commands = product_vm.run_commands

        def connected(command, *params):
            command = list(command)
            nic = command.index("-nic") + 1
            if command[nic] != "none":
                raise ValueError("Expected an isolated baseline")
            command[nic] = "user,model=virtio-net-pci"
            return run_commands(command, *params)

        with patch.object(product_vm, "run_commands", connected):
            product_vm.run(options, run_dir=output, seed_dir=seed, persistent_image=disk)

    log = (output / "shell-run.log").read_text(errors="replace")
    statuses = dict(re.findall(r"^__LAB_DONE_(\d+)__ status=(\d+)$", log, re.M))
    failures = [line for i, line in enumerate(script.read_text().splitlines(), 1)
                if line and not line.startswith("#") and statuses.get(str(i)) != "0"]
    if failures:
        raise RuntimeError(f"Guest checks failed in {output}: {failures}")
    print("PASS: live release discovery, notes, verified update, repeat update, delete and fresh installation")


if __name__ == "__main__":
    main()
