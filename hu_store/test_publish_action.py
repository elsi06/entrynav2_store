"""GitHub Action defaults; run with python3 -m unittest discover -s hu_store."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from publish_action import plan

HERE = Path(__file__).resolve().parent


class ActionPlanTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def env(self, event, release=None, **extra):
        path = self.temp / "event.json"
        path.write_text(json.dumps({"release": release} if release is not None else {}))
        return dict(GITHUB_EVENT_NAME=event, GITHUB_EVENT_PATH=str(path), **extra)

    def test_release_tag_supplies_the_version(self):
        self.assertEqual(plan(self.env("release", {"tag_name": "v1.2.0"})), ("publish", "1.2.0", None))
        self.assertEqual(plan(self.env("release", {"tag_name": "3.0.1"})), ("publish", "3.0.1", None))

    def test_manual_run_uses_a_tag_ref_or_the_input(self):
        self.assertEqual(plan(self.env("workflow_dispatch", GITHUB_REF_TYPE="tag", GITHUB_REF_NAME="v2.0.0")),
                         ("publish", "2.0.0", None))
        self.assertEqual(plan(self.env("workflow_dispatch", STORE_VERSION="2.1.0", GITHUB_REF_TYPE="branch")),
                         ("publish", "2.1.0", None))
        with self.assertRaisesRegex(ValueError, "Cannot derive"):
            plan(self.env("workflow_dispatch", GITHUB_REF_TYPE="branch", GITHUB_REF_NAME="main"))

    def test_pull_requests_and_prereleases_only_validate(self):
        self.assertEqual(plan(self.env("pull_request")), ("validate", "0.0.0", None))
        self.assertEqual(plan(self.env("push", GITHUB_REF_TYPE="tag", GITHUB_REF_NAME="v1.0.0")),
                         ("validate", "1.0.0", None))
        mode, version, note = plan(self.env("release", {"tag_name": "v1.3.0-beta.1", "prerelease": True}))
        self.assertEqual((mode, version), ("validate", "0.0.0"))
        self.assertIn("Prerelease", note)

    def test_explicit_modes_keep_their_guards(self):
        with self.assertRaisesRegex(ValueError, "trusted workflow"):
            plan(self.env("pull_request", STORE_MODE="publish", STORE_VERSION="1.0.0"))
        with self.assertRaisesRegex(ValueError, "Unknown"):
            plan(self.env("release", {"tag_name": "v1.0.0"}, STORE_MODE="ship"))
        with self.assertRaises(ValueError):
            plan(self.env("release", {"tag_name": "v1.0.0"}, STORE_VERSION="1.0"))

    def test_pull_request_run_validates_project(self):
        root = self.temp / "repo"
        root.mkdir()
        (root / "reader").write_bytes(b"binary")
        (root / "entrynav2-store.json").write_text(json.dumps(dict(
            schema=1, id="reader", name="Reader", repository="storelab/reader",
            target="entryevo-002.176.001-armhf", files={"bin/reader": "reader"})))
        env = dict(os.environ, **self.env("pull_request"), STORE_PROJECT=str(root),
                   GITHUB_REPOSITORY="StoreLab/Reader", STORE_SIGNING_KEY="")
        result = subprocess.run([sys.executable, "-Es", HERE / "publish_action.py"], env=env,
                                capture_output=True, text=True, cwd=self.temp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Validated StoreLab/Reader", result.stdout)
        env["GITHUB_REPOSITORY"] = "other/reader"
        result = subprocess.run([sys.executable, "-Es", HERE / "publish_action.py"], env=env,
                                capture_output=True, text=True, cwd=self.temp)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error::", result.stderr)


if __name__ == "__main__":
    unittest.main()
