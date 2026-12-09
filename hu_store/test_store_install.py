"""Shared installer lifecycle on the host; run with python3 -m unittest discover -s hu_store."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO = "storelab/reader"


@unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
class InstallerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.fs = self.temp / "fs"
        for directory in ("opt/hmi/data/ro/Plugins", "var/local/data", "run"):
            (self.fs / directory).mkdir(parents=True)
        self.tool = self.temp / "store-install"
        subprocess.run(["cc", "-O2", f'-DSTORE_FS_ROOT="{self.fs}"', HERE / "store_install.c", "-o", self.tool],
                       check=True)
        self.app = self.fs / "opt/entry-store-apps/reader"
        self.data = self.fs / "var/local/data/entry-store-apps/reader"

    def payload(self, version, share=("maps/de/tiles.bin",)):
        root = Path(tempfile.mkdtemp(dir=self.temp))
        (root / "bin").mkdir()
        (root / "bin/reader").write_text(f"#!/bin/sh\necho {version}\n")
        for path in share:
            (root / "share" / path).parent.mkdir(parents=True, exist_ok=True)
            (root / "share" / path).write_text(version)
        return root

    def run_tool(self, *args):
        return subprocess.run([self.tool, *map(str, args)], capture_output=True).returncode

    def test_share_tree_and_data_survive_updates_until_purged(self):
        self.assertEqual(self.run_tool("install", "reader", REPO, "1.0.0", self.payload("1.0.0")), 0)
        self.assertEqual((self.app / "active/share/maps/de/tiles.bin").read_text(), "1.0.0")
        self.assertEqual(self.data.stat().st_mode & 0o777, 0o700)
        (self.data / "settings").write_text("kept")
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.1.0", self.payload("1.1.0")), 0)
        self.assertEqual((self.app / "active/share/maps/de/tiles.bin").read_text(), "1.1.0")
        self.assertFalse((self.app / "1.0.0").exists())
        self.assertEqual(self.run_tool("delete", "reader", REPO), 0)
        self.assertFalse(self.app.exists())
        self.assertEqual((self.data / "settings").read_text(), "kept")
        self.assertEqual(self.run_tool("purge", "reader", REPO), 0)
        self.assertFalse(self.data.exists())
        self.assertEqual(self.run_tool("purge", "reader", REPO), 0)

    def test_limits_and_foreign_sources(self):
        self.assertEqual(self.run_tool("install", "reader", REPO, "1.0.0", self.payload("1.0.0", ("a/b/c/d/e",))), 1)
        self.assertFalse((self.app / "1.0.0").exists())
        self.assertEqual(self.run_tool("install", "reader", REPO, "1.0.0", self.payload("1.0.0", ("a/b/c/d",))), 0)
        self.assertEqual(self.run_tool("purge", "reader", "someone/else"), 3)
        self.assertTrue(self.data.exists())
        self.assertEqual(self.run_tool("purge", "android-auto", "Jiraiya43/EntryNav2-Android-Auto"), 3)
        self.data.rmdir()
        self.data.symlink_to(self.temp)
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.1.0", self.payload("1.1.0")), 1)
        self.assertEqual(self.run_tool("status", "reader", REPO), 0)


if __name__ == "__main__":
    unittest.main()
