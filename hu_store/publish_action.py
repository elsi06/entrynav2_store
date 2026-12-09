"""Run the Store publisher in GitHub Actions, deriving mode and version from the workflow event."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

import publish_channel
import publisher
from store_release import version_number

PLACEHOLDER = "0.0.0"


def plan(env):
    """Return (mode, version, note) for the workflow run described by GitHub's environment."""
    event = env.get("GITHUB_EVENT_NAME", "")
    release = {}
    if env.get("GITHUB_EVENT_PATH") and Path(env["GITHUB_EVENT_PATH"]).is_file():
        release = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")).get("release") or {}
    requested = env.get("STORE_MODE") or "auto"
    if requested not in ("auto", "validate", "publish"):
        raise ValueError(f"Unknown publisher mode: {requested}")
    trusted = event in ("release", "workflow_dispatch")
    note = None
    mode = requested
    if requested == "auto":
        mode = "publish" if trusted else "validate"
        if event == "release" and release.get("prerelease"):
            mode, note = "validate", "Prereleases are validated only. Publish a full release to update the Store."
    if mode == "publish" and not trusted:
        raise ValueError("Publish requires a release or manual dispatch in a trusted workflow.")

    version = env.get("STORE_VERSION", "")
    if not version:
        tag = release.get("tag_name", "") if event == "release" else \
            env.get("GITHUB_REF_NAME", "") if env.get("GITHUB_REF_TYPE") == "tag" else ""
        candidate = tag[1:] if re.fullmatch(r"v[0-9].*", tag) else tag
        try:
            version = version_number(candidate)
        except ValueError:
            if mode == "publish":
                raise ValueError(f"Cannot derive a Store version from tag {tag!r}. Use a tag such as v1.2.0, "
                                 "or pass the version input.") from None
            version = PLACEHOLDER
    return mode, version_number(version), note


def main():
    env = os.environ
    try:
        mode, version, note = plan(env)
    except ValueError as error:
        sys.exit(f"::error::{error}")
    if note:
        print(f"::notice::{note}")
    project = Path(env.get("STORE_PROJECT", ".")).resolve(strict=True)
    repository = env["GITHUB_REPOSITORY"]
    key_text = env.pop("STORE_SIGNING_KEY", "")
    try:
        if mode == "validate":
            publisher.run(project, version, repository)
            print(f"Validated {repository} as Store version {version}")
            return
        token = env.get("GH_TOKEN", "")
        if not key_text.strip():
            raise ValueError("Missing signing-key. Store the publisher key as a repository secret.")
        if not token:
            raise ValueError("Missing repository token")
        work = Path(tempfile.mkdtemp(prefix="entrynav2-release-", dir=env.get("RUNNER_TEMP")))
        try:
            key = work / "publisher.pem"
            key.touch(mode=0o600)
            key.write_text(key_text.strip() + "\n", encoding="ascii")
            publisher.run(project, version, repository, work / "assets", key)
            publish_channel.publish(work / "assets", repository, f"https://github.com/{repository}.git", token)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    except (OSError, ValueError) as error:
        sys.exit(f"::error::{error}")
    except Exception as error:  # noqa: BLE001 - surface tool failures as annotations
        sys.exit(f"::error::Store publisher failed: {error}")


if __name__ == "__main__":
    main()
