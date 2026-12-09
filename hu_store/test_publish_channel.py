"""Regression tests for last-compatible-package publication against a bare Git remote."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from publish_channel import BRANCH, publish
from publisher import run


class PublishChannelTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.repo = "Studio/Example"
        self.remote = str(self.work / "remote.git")
        subprocess.run(["git", "init", "--quiet", "--bare", self.remote], check=True)
        self.key = self.work / "key"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", self.key], check=True, stderr=subprocess.DEVNULL)
        (self.work / "app").write_bytes(b"version one")
        (self.work / "entrynav2-store.json").write_text(json.dumps(dict(
            schema=1, id="example", name="Example", target="entryevo-002.176.001-armhf",
            repository=self.repo, files={"bin/example": "app"})))

    def tip(self):
        return subprocess.check_output(["git", "--git-dir", self.remote, "rev-parse", BRANCH])

    def build(self, folder, version):
        output = self.work / folder
        run(self.work, version, self.repo, output, self.key)
        return output

    def test_last_compatible_release(self):
        first = self.build("first", "1.0.0")
        publish(first, self.repo, self.remote)
        first_tip = self.tip()
        publish(first, self.repo, self.remote)
        self.assertEqual(first_tip, self.tip())
        (self.work / "app").unlink()
        with self.assertRaises(ValueError):
            self.build("incomplete", "1.1.0")
        self.assertEqual(self.tip(), first_tip)
        (self.work / "app").write_bytes(b"version two")
        conflict = self.build("conflict", "1.0.0")
        with self.assertRaisesRegex(ValueError, "different bytes"):
            publish(conflict, self.repo, self.remote)
        self.assertEqual(self.tip(), first_tip)
        second = self.build("second", "1.1.0")
        publish(second, self.repo, self.remote)
        second_tip = self.tip()
        self.assertNotEqual(second_tip, first_tip)
        with self.assertRaisesRegex(ValueError, "newer version"):
            publish(first, self.repo, self.remote)
        self.assertEqual(self.tip(), second_tip)

    def test_concurrent_publishers(self):
        publish(self.build("first", "1.0.0"), self.repo, self.remote)
        lower = self.build("lower", "1.1.0")
        higher = self.build("higher", "1.2.0")
        before_push = threading.Barrier(2, timeout=10)
        original = subprocess.run

        def synchronize(command, **options):
            if command[:2] == ["git", "push"]:
                before_push.wait()
            return original(command, **options)

        with patch("publish_channel.subprocess.run", synchronize), ThreadPoolExecutor(max_workers=2) as jobs:
            results = [jobs.submit(publish, path, self.repo, self.remote) for path in (lower, higher)]
            failures = [job.exception() for job in results if job.exception()]
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], subprocess.CalledProcessError)
        publish(higher, self.repo, self.remote)
        tip = self.tip()
        with self.assertRaisesRegex(ValueError, "newer version"):
            publish(lower, self.repo, self.remote)
        self.assertEqual(self.tip(), tip)


if __name__ == "__main__":
    unittest.main()
