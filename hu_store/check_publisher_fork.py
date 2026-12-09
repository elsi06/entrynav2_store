"""Test an Android Auto fork's publisher manifest before and after moving its outputs."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace

from check import FILES, ROOT, installed, operation
from check_self_update import DLT, DOWN, HMI, PRESS, UP, logged
from check_user_source import verify
from check_wifi import prepare_wifi_test

HERE = Path(__file__).resolve().parent
REPO = "elsi06/EntryNav2-Android-Auto"
CHANNEL = "entrynav2-store-v1"
# The Store v1 package version is numeric. The first fixture contains the genuine rc.23 binaries.
RELEASES = (("0.13.0-rc.23", "0.13.0"), ("1.0.0", "1.0.0"))


def publish_args(command, root, version):
    return [sys.executable, HERE / "publisher.py", command, "--root", root,
            "--repository", REPO, "--version", version]


def fixture_response(directory, assets):
    directory.mkdir(parents=True, exist_ok=True)
    for file in assets.iterdir():
        data = file.read_bytes()
        header = f"HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n".encode("ascii")
        (directory / file.name).write_bytes(header + data)


def stage_and_record(root, archive, upstream, reference, staged):
    subprocess.run([sys.executable, root / "tools/stage_store_release.py", archive,
                    "--root", root, "--output", staged, "--version", upstream], check=True)
    # Independently compare the installed paths with the original archive on the guest.
    with tarfile.open(archive) as original:
        for path in FILES:
            group = "bin" if path.startswith("opt/aa/") else "plugin"
            target = reference / group / Path(path).name
            target.parent.mkdir(exist_ok=True, parents=True)
            member = original.getmember(f"entrynav2-android-auto-{upstream}/{path}")
            if not member.isfile() or not 0 < member.size <= 8 * 1024 * 1024:
                raise ValueError(f"Unexpected file in signed release: {path}")
            with original.extractfile(member) as source:
                target.write_bytes(source.read())


def move_outputs(previous_stage, fork_manifest, version):
    # A source-tree reorganization in the fork must not change the installed HMI plugin path.
    root = fork_manifest.parent
    (root / "modules").mkdir(exist_ok=True)
    subprocess.run(["git", "-C", root, "mv", "hmiapp", "modules/idrive"], check=True)
    manifest = json.loads(fork_manifest.read_text())
    for destination, original in manifest["files"].items():
        moved = Path("reorganized") / "arm-build" / destination
        (previous_stage / moved).parent.mkdir(exist_ok=True, parents=True)
        (previous_stage / original).rename(previous_stage / moved)
        manifest["files"][destination] = moved.as_posix()

    # This check must fail while the manifest still names the previous locations.
    invalid = subprocess.run(publish_args("validate", previous_stage, version), capture_output=True, text=True)
    if invalid.returncode == 0:
        raise RuntimeError("Publisher accepted paths that no longer exist")
    fork_manifest.write_text(json.dumps(manifest, indent=2) + "\n")
    return invalid.stderr


def releases(root, cache, key, seed, work, evidence):
    manifest = root / "entrynav2-store.json"
    feed = seed / REPO / CHANNEL
    previous_stage = None
    for upstream, version in RELEASES:
        archive = cache / f"entrynav2-android-auto-{upstream}-armhf.tar"
        if previous_stage:
            error = move_outputs(previous_stage, manifest, version)
            (evidence / "stale-mapping.log").write_text(error)
            renames = subprocess.check_output(["git", "-C", root, "diff", "--cached", "--name-status"], text=True)
            (evidence / "fork-layout.diffstat").write_text(renames)
        staged = work / f"staged-{version}"
        stage_and_record(root, archive, upstream, seed / version, staged)
        shutil.copyfile(staged / manifest.name, evidence / f"mapping-{version}.json")
        subprocess.run(publish_args("validate", staged, version), check=True)
        assets = work / f"assets-{version}"
        subprocess.run([*publish_args("build", staged, version), "--signing-key", key, "--output", assets], check=True)
        shutil.copyfile(assets / "store-package.manifest", evidence / f"signed-manifest-{version}.txt")
        fixture_response(seed / "next-publication" if previous_stage else feed, assets)
        previous_stage = staged
    old = seed / RELEASES[0][1] / "bin/entry-aad"
    new = seed / RELEASES[1][1] / "bin/entry-aad"
    if hashlib.sha256(old.read_bytes()).digest() == hashlib.sha256(new.read_bytes()).digest():
        raise ValueError("The test must install two different ARM daemon builds")


def controls(emulator):
    network = (HERE / "wifi-test.cmds").read_text().split('"$w" off')[0]
    setup = (emulator / "android_auto/hmi.cmds").read_text().split("#screenshot")[0]
    removed = f"test ! -e {ROOT} && test ! -L /opt/aa && test ! -L /opt/hmi/data/ro/Plugins/EntryAad\n"
    first, second = (version for _, version in RELEASES)
    base = f"/export/{REPO}/{CHANNEL}"
    return (f"date -u -s '{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}'\n" + network + setup +
            removed + "lab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n" + DOWN * 3 +
            logged(DLT, "Preview for entryPoint of app 'MiniExtensions'") + PRESS + logged(DLT, "recording state 10 for app") +
            DOWN + PRESS + logged(HMI, "EntryStore Android Auto action=0") + operation("check") +
            DOWN * 2 + operation("install") + installed(first, first) + "#screenshot\n" +
            # A release with a stale mapping leaves the old Store publication reachable.
            UP * 2 + operation("check", code=2) + installed(first, first) +
            f"$BB cp /export/next-publication/* {base}/\n" + operation("check", count=2) +
            DOWN * 3 + operation("update") + installed(second, second) + "#screenshot\n" +
            '"$w" off && test ! -e /sys/class/net/minihome\n' + DOWN + operation("delete") + removed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for logs, screenshots and mapping evidence")
    parser.add_argument("--fork", type=Path, required=True, help="Android Auto fork checkout with committed publisher manifest")
    parser.add_argument("--archives", type=Path, required=True, help="Directory with signed 0.13.0-rc.23 and 1.0.0 upstream tar files")
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path[:0] = [str(emulator), str(emulator / "android_auto"), str(emulator / "android_auto/tests")]
    import product_vm
    out = args.output.resolve()
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        root = work / "fork"
        subprocess.run(["git", "clone", "--quiet", "--local", args.fork.resolve(), root], check=True)
        commit = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
        (out / "fork-commit.txt").write_text(commit + "\n")
        key = work / "publisher.key"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        pubkey = work / "publisher.pem"
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", pubkey], check=True)
        config = work / "catalog.json"
        config.write_text(json.dumps([dict(id="android-auto", name="Android Auto", repository=REPO,
                                           public_key=pubkey.name, channel=CHANNEL)]))
        disk = work / "store.ext4"
        subprocess.run([sys.executable, HERE / "build_image.py", disk, "--emulator", emulator,
                        "--app-catalog", config], check=True)
        seed = prepare_wifi_test(work, emulator, hosts=("raw.githubusercontent.com",))
        releases(root, args.archives.resolve(), key, seed, work, out)
        script = out / "controls.cmds"
        script.write_text(controls(emulator))
        product_vm.run(SimpleNamespace(commands=script, probe=False, width=1280, height=480,
                                       display="none"), run_dir=out, seed_dir=seed, persistent_image=disk)
        verify(out, script)
    print("PASS: publisher rejected stale paths, original and reorganized fork packages installed and updated through iDrive, offline removal")


if __name__ == "__main__":
    main()
