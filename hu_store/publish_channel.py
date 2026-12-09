"""Advance a repository's Store channel to a signed, strictly newer package."""
import argparse
import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from app_package import MANIFEST, TARGET, validate_source
from store_release import version_number

BRANCH = "entrynav2-store-v1"
REF = f"refs/heads/{BRANCH}"
KEY = "store-source-key.pem"


def identity(data):
    header = data.decode("ascii").splitlines()[:5]
    if len(header) != 5 or header[0] != "entrynav2-store-package 1" or header[3] != f"target {TARGET}":
        raise ValueError("Unsupported package on channel")
    values = []
    for tag, line in (("app", header[1]), ("source", header[2]), ("version", header[4])):
        if not line.startswith(tag + " "):
            raise ValueError(f"Missing {tag} in package")
        values.append(line[len(tag) + 1:])
    app, source, version = values
    validate_source(app, source)
    return app, source, tuple(map(int, version_number(version).split(".")))


def publish(assets, repository, remote, token=None):
    app, source, version = identity((assets / MANIFEST).read_bytes())
    if source.casefold() != repository.casefold():
        raise ValueError("Package repository does not match channel")
    environment = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if token:
        credential = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        environment.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                           GIT_CONFIG_VALUE_0=f"Authorization: Basic {credential}")

    with tempfile.TemporaryDirectory(prefix="entrynav2-channel-") as tmp:
        checkout = Path(tmp)

        def git(*args, check=True):
            return subprocess.run(["git", *args], cwd=checkout, env=environment,
                                  stdout=subprocess.PIPE, check=check)

        git("init", "--quiet", "--initial-branch", BRANCH)
        git("config", "user.name", "EntryNav2 Store publisher")
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        ls = git("ls-remote", "--exit-code", remote, REF, check=False)
        if ls.returncode not in (0, 2):
            ls.check_returncode()
        previous = None
        if ls.returncode == 0:
            git("fetch", "--quiet", "--depth=1", remote, REF)
            previous = git("rev-parse", "FETCH_HEAD").stdout.decode().strip()
            old_app, old_source, old_version = identity(git("show", f"{previous}:{MANIFEST}").stdout)
            if old_app != app or old_source != source or git("show", f"{previous}:{KEY}").stdout != (assets / KEY).read_bytes():
                raise ValueError("App, repository and publisher key must match the existing channel")
            if version < old_version:
                raise ValueError("Channel already has a newer version")
        # Start with an empty index so removed package files do not persist in a release.
        for asset in sorted(assets.iterdir()):
            if asset.is_symlink() or not asset.is_file() or asset.name.startswith("."):
                raise ValueError(f"Unexpected release asset: {asset.name}")
            shutil.copyfile(asset, checkout / asset.name)
            git("add", "--", asset.name)
        tree = git("write-tree").stdout.decode().strip()
        if previous and old_version == version:
            if tree != git("rev-parse", f"{previous}^{{tree}}").stdout.decode().strip():
                raise ValueError("A published version cannot be replaced with different bytes")
            print("This exact package is already published")
            return
        parent = ["-p", previous] if previous else []
        commit = git("commit-tree", tree, *parent, "-m", f"Publish {app} {'.'.join(map(str, version))}").stdout.decode().strip()
        # Competing publishers must start again against the winning tip.
        git("push", remote, f"{commit}:{REF}")
        print(f"Published {app} to {BRANCH} at {commit}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path)
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()
    publish(args.assets, args.repository, f"https://github.com/{args.repository}.git", os.environ.get("GH_TOKEN"))
