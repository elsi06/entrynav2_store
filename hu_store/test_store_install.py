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
        self.assertEqual(self.previous(), "1.0.0")
        self.assertEqual(self.run_tool("delete", "reader", REPO), 0)
        self.assertFalse(self.app.exists())
        self.assertEqual((self.data / "settings").read_text(), "kept")
        self.assertEqual(self.run_tool("purge", "reader", REPO), 0)
        self.assertFalse(self.data.exists())
        self.assertEqual(self.run_tool("purge", "reader", REPO), 0)

    def previous(self):
        link = self.app / "previous"
        return str(link.readlink()) if link.is_symlink() else None

    def slots(self):
        return sorted(p.name for p in self.app.iterdir() if p.name[0].isdigit())

    def test_update_keeps_exactly_one_previous_slot(self):
        self.assertEqual(self.run_tool("install", "reader", REPO, "1.0.0", self.payload("1.0.0")), 0)
        self.assertIsNone(self.previous())
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.1.0", self.payload("1.1.0")), 0)
        self.assertEqual(self.previous(), "1.0.0")
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.2.0", self.payload("1.2.0")), 0)
        self.assertEqual(self.previous(), "1.1.0")
        self.assertEqual(self.slots(), ["1.1.0", "1.2.0"])
        self.assertEqual((self.app / "previous/bin/reader").read_text(), "#!/bin/sh\necho 1.1.0\n")
        # A refused update leaves both slots alone.
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.2.0", self.payload("1.2.0")), 2)
        self.assertEqual(self.slots(), ["1.1.0", "1.2.0"])

    def test_rollback_swaps_once_and_delete_removes_both_slots(self):
        self.assertEqual(self.run_tool("rollback", "reader", REPO), 4)
        self.assertFalse(self.app.exists())
        self.assertEqual(self.run_tool("install", "reader", REPO, "1.0.0", self.payload("1.0.0")), 0)
        self.assertEqual(self.run_tool("rollback", "reader", REPO), 4)
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.1.0", self.payload("1.1.0")), 0)
        (self.data / "settings").write_text("kept")
        self.assertEqual(self.run_tool("rollback", "reader", "someone/else"), 3)
        self.assertEqual(self.run_tool("rollback", "reader", REPO), 0)
        self.assertEqual(str((self.app / "active").readlink()), "1.0.0")
        self.assertEqual((self.app / "active/share/maps/de/tiles.bin").read_text(), "1.0.0")
        self.assertIsNone(self.previous())
        self.assertEqual(self.slots(), ["1.0.0"])
        self.assertEqual((self.data / "settings").read_text(), "kept")
        self.assertEqual(self.run_tool("rollback", "reader", REPO), 4)
        self.assertEqual(str((self.app / "active").readlink()), "1.0.0")
        # The withdrawn version can be installed again as an update.
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.1.0", self.payload("1.1.0")), 0)
        self.assertEqual(self.previous(), "1.0.0")
        self.assertEqual(self.run_tool("delete", "reader", REPO), 0)
        self.assertFalse(self.app.exists())
        self.assertEqual(list(self.app.parent.iterdir()), [])

    def test_rollback_restores_the_plugin_link(self):
        plugin = self.fs / "opt/hmi/data/ro/Plugins/reader"
        with_plugin = self.payload("1.0.0")
        (with_plugin / "plugin").mkdir()
        (with_plugin / "plugin/reader.so").write_text("plugin")
        self.assertEqual(self.run_tool("install", "reader", REPO, "1.0.0", with_plugin), 0)
        self.assertEqual((plugin / "reader.so").read_text(), "plugin")
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.1.0", self.payload("1.1.0")), 0)
        self.assertFalse(plugin.is_symlink())
        self.assertEqual(self.run_tool("rollback", "reader", REPO), 0)
        self.assertEqual((plugin / "reader.so").read_text(), "plugin")

    def test_stale_previous_link_is_not_a_rollback_target(self):
        self.assertEqual(self.run_tool("install", "reader", REPO, "1.0.0", self.payload("1.0.0")), 0)
        (self.app / "previous").symlink_to("1.0.0")
        self.assertEqual(self.run_tool("rollback", "reader", REPO), 4)
        self.assertEqual(self.run_tool("update", "reader", REPO, "1.1.0", self.payload("1.1.0")), 0)
        self.assertEqual(self.previous(), "1.0.0")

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
