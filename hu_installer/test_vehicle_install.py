"""hu_store/vehicle_install.sh against a fake head-unit root (ENTRY_STORE_TEST_ROOT)."""
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from hu_installer import fixtures
from hu_installer import i18n

i18n.use("en")  # messages are checked in English

SCRIPT = Path(__file__).resolve().parents[1] / "hu_store" / "vehicle_install.sh"
BRIDGE_TAIL = "var/local/data/entry-store/updater/current"


@unittest.skipIf(sys.platform == "win32" or not shutil.which("openssl"), "needs a POSIX shell and openssl")
class VehicleInstallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory()
        folder = Path(cls.shared.name)
        cls.key, cls.public = fixtures.signing_key(folder)
        cls.releases = {v: fixtures.make_release(folder, v, cls.key) for v in ("0.2.0", "0.2.4", "0.2.5", "0.1.9")}
        cls.kit = cls.unpack(fixtures.make_base_kit(folder, cls.public, SCRIPT), folder / "kit")
        # An earlier base kit with the first bootstrap generation.
        cls.old_kit = cls.unpack(fixtures.make_base_kit(folder, cls.public, SCRIPT, generation=1, name="old.tgz"),
                                 folder / "old-kit")
        cls.stubs = folder / "stubs"
        cls.stubs.mkdir()
        (cls.stubs / "flock").write_text("#!/bin/sh\nexit 0\n")
        (cls.stubs / "flock").chmod(0o755)

    @staticmethod
    def unpack(archive, folder):
        folder.mkdir()
        with tarfile.open(archive) as handle:
            handle.extractall(folder)
        return folder

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = fixtures.make_unit(Path(self.tmp.name) / "unit")

    def tearDown(self):
        self.tmp.cleanup()

    def run_kit(self, op, version, *flags, ok=True, kit=None):
        env = dict(os.environ, ENTRY_STORE_TEST_ROOT=str(self.root),
                   PATH=str(self.stubs) + os.pathsep + os.environ["PATH"])
        result = subprocess.run(["sh", str((kit or self.kit) / "entrynav2-store-base/install.sh"), op,
                                 str(self.releases[version]), *flags], env=env, capture_output=True, text=True)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, ok, output)
        return output

    def path(self, relative):
        return self.root / relative

    def bridge(self):
        return str(self.root / BRIDGE_TAIL)

    def test_fresh_install_layout_and_idempotence(self):
        self.assertIn("@@kit_plan=fresh", self.run_kit("check", "0.2.5"))
        self.assertFalse(self.path("opt/entry-store").exists())
        self.assertIn("@@kit_result=fresh", self.run_kit("install", "0.2.5"))
        store = self.path("opt/entry-store")
        self.assertEqual(os.readlink(store / "current"), self.bridge())
        self.assertEqual(os.readlink(self.path("var/local/data/entry-store/updater/current")), "slots/A")
        self.assertEqual(os.readlink(self.path("var/local/data/entry-store/updater/slots")), str(store / "slots"))
        self.assertEqual(os.readlink(self.path("opt/hmi/data/ro/Plugins/MiniExtensions")), str(store / "current"))
        self.assertEqual(os.readlink(self.path("opt/mini-extensions")), str(store / "wifi"))
        self.assertEqual((store / "current/VERSION").read_text(), "0.2.5\n")
        self.assertTrue(self.path("etc/systemd/system/HmiMain3D.service.d/50-entry-store.conf").is_file())
        modes = {p.name: stat.S_IMODE(p.stat().st_mode) for p in (store, store / "slots/A",
                 store / "slots/A/libMiniExtensions.so", store / "slots/A/VERSION", store / "store-update.sh",
                 store / "release.pem", store / "wifi/wifi.sh", store / "wifi/store-ca.pem")}
        self.assertEqual(modes, {"entry-store": 0o755, "A": 0o755, "libMiniExtensions.so": 0o755, "VERSION": 0o644,
                                 "store-update.sh": 0o755, "release.pem": 0o644, "wifi.sh": 0o755,
                                 "store-ca.pem": 0o644})
        self.assertIn("@@kit_plan=current", self.run_kit("check", "0.2.5"))
        self.assertIn("@@kit_result=current", self.run_kit("install", "0.2.5"))

    def make_initial(self, version="0.2.0"):
        store = self.path("opt/entry-store")
        (store / "slots").mkdir(parents=True)
        shutil.copytree(self.releases[version], store / "slots/A")
        (store / "wifi").mkdir()
        os.symlink("slots/A", store / "current")
        self.path("opt/hmi/data/ro/Plugins").mkdir()
        os.symlink(str(store / "current"), self.path("opt/hmi/data/ro/Plugins/MiniExtensions"))
        os.symlink(str(store / "wifi"), self.path("opt/mini-extensions"))
        return store

    def test_initial_installation_gets_updater_and_stages_newest(self):
        store = self.make_initial()
        self.assertIn("@@kit_plan=integrate", self.run_kit("check", "0.2.5"))
        self.run_kit("install", "0.2.5")
        self.assertEqual(os.readlink(store / "current"), self.bridge())
        self.assertEqual((store / "slots/A/VERSION").read_text(), "0.2.0\n")
        self.assertEqual((store / "slots/B/VERSION").read_text(), "0.2.5\n")
        self.assertEqual(self.path("var/local/data/entry-store/updater/pending").read_text(), "A B\n")
        self.assertTrue((store / "store-switch").read_text().startswith("#!/bin/sh"))
        self.assertIn("@@kit_plan=staged", self.run_kit("check", "0.2.5"))

    def test_update_downgrade_and_trial(self):
        self.run_kit("install", "0.2.4")
        self.assertIn("@@kit_plan=update", self.run_kit("check", "0.2.5"))
        self.assertIn("select 0.2.0 explicitly", self.run_kit("check", "0.2.0", ok=False))
        self.assertIn("@@kit_plan=update", self.run_kit("check", "0.2.0", "allow-older"))
        self.assertIn("older than 0.2.0", self.run_kit("check", "0.1.9", "allow-older", ok=False))
        self.run_kit("install", "0.2.5")
        self.assertEqual(self.path("var/local/data/entry-store/updater/pending").read_text(), "A B\n")
        self.assertIn("already staged", self.run_kit("check", "0.2.0", "allow-older", ok=False))
        self.path("var/local/data/entry-store/updater/pending").rename(
            self.path("var/local/data/entry-store/updater/trial"))
        self.assertIn("on trial", self.run_kit("check", "0.2.5", ok=False))

    def test_refusals(self):
        (self.root / "etc/version").write_text("202111011321\n")
        self.assertIn("not among the builds", self.run_kit("check", "0.2.5", ok=False))
        self.assertIn("untested", self.run_kit("check", "0.2.5", "any-firmware"))
        (self.root / "etc/version").write_text("202402191339\n")
        manifest = self.releases["0.2.5"] / "NOTICE"
        original = manifest.read_bytes()
        manifest.write_bytes(original + b"x")
        try:
            self.assertIn("damaged: NOTICE", self.run_kit("check", "0.2.5", ok=False))
        finally:
            manifest.write_bytes(original)
        self.path("opt/hmi/data/ro/Plugins").mkdir()
        os.symlink("/elsewhere", self.path("opt/hmi/data/ro/Plugins/MiniExtensions"))
        self.assertIn("plugin path in use", self.run_kit("check", "0.2.5", ok=False))

    def test_older_bootstrap_is_refreshed_and_key_kept(self):
        self.run_kit("install", "0.2.4", kit=self.old_kit)
        store = self.path("opt/entry-store")
        (store / "bootstrap-generation").unlink()  # installed before generations were recorded
        (store / "release-url").write_text("https://installed\n")
        output = self.run_kit("check", "0.2.4")
        self.assertIn("@@kit_plan=current", output)
        self.assertIn("@@kit_refresh=1", output)
        self.assertIn("update the updater from generation 1 to 2", output)
        self.assertEqual((store / "wifi/wifi.sh").read_text(), "wifi.sh 1\n")  # check changes nothing
        output = self.run_kit("install", "0.2.5")
        self.assertIn("Updater brought to generation 2", output)
        self.assertIn("staged in slot B", output)
        new = self.kit / "entrynav2-store-base"
        for name in ("store-update.sh", "store-fetch", "store-switch", "bootstrap-generation"):
            self.assertEqual((store / name).read_bytes(), (new / "bootstrap" / name).read_bytes(), name)
        for name in ("wifi.sh", "store-ca.pem", "store-online"):
            self.assertEqual((store / "wifi" / name).read_bytes(), (new / "wifi" / name).read_bytes(), name)
        self.assertEqual((store / "release-url").read_text(), "https://installed\n")
        self.assertEqual(stat.S_IMODE((store / "store-update.sh").stat().st_mode), 0o755)
        self.assertIn("@@kit_refresh=0", self.run_kit("check", "0.2.5"))
        self.assertIn("@@kit_refresh=0", self.run_kit("check", "0.2.5", kit=self.old_kit))  # never backwards

    def test_bootstrap_for_another_key_is_kept(self):
        self.run_kit("install", "0.2.4", kit=self.old_kit)
        store = self.path("opt/entry-store")
        (store / "release.pem").write_text("another key\n")
        output = self.run_kit("install", "0.2.5")
        self.assertIn("trusts another Store key", output)
        self.assertEqual((store / "bootstrap-generation").read_text(), "1\n")


@unittest.skipIf(sys.platform == "win32", "head-unit shell script; needs symlinks and a POSIX shell")
class BootstrapRefreshTest(unittest.TestCase):
    """hu_store/store-bootstrap.sh, run from a Store plugin's helper directory."""
    SCRIPT = SCRIPT.with_name("store-bootstrap.sh")
    NAMES = ("store-fetch", "store-switch", "store-update.sh", "lease.sh", "wifi.sh", "access.sh",
             "store-network.sh", "store-online")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        self.root = fixtures.make_unit(folder / "unit")
        store = self.root / "opt/entry-store"
        state = self.root / "var/local/data/entry-store/updater"
        (store / "wifi").mkdir(parents=True)
        (store / "slots/A").mkdir(parents=True)
        state.mkdir(parents=True)
        os.symlink(store / "slots", state / "slots")
        os.symlink("slots/A", state / "current")
        os.symlink(state / "current", store / "current")
        for name in ("store-fetch", "store-switch", "store-update.sh"):
            (store / name).write_text("old\n")
        (store / "wifi/store-ca.pem").write_text("ca\n")
        (store / "release.pem").write_text("key\n")
        self.store, self.state = store, state
        self.payload = folder / "payload"
        self.payload.mkdir(mode=0o700)
        for name in self.NAMES:
            (self.payload / f"boot-{name}").write_text(f"new {name}\n")
            (self.payload / f"boot-{name}").chmod(0o700)
        (self.payload / "boot-generation").write_text("2\n")
        shutil.copy(self.SCRIPT, self.payload / "store-bootstrap.sh")
        stubs = folder / "stubs"
        stubs.mkdir()
        (stubs / "flock").write_text("#!/bin/sh\nexit 0\n")
        (stubs / "flock").chmod(0o755)
        self.env = dict(os.environ, ENTRY_STORE_TEST_ROOT=str(self.root),
                        PATH=str(stubs) + os.pathsep + os.environ["PATH"])

    def tearDown(self):
        self.tmp.cleanup()

    def refresh(self, ok=True):
        result = subprocess.run(["sh", str(self.payload / "store-bootstrap.sh")], env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)

    def unchanged(self):
        return (self.store / "store-update.sh").read_text() == "old\n"

    def test_refresh_after_trial(self):
        (self.state / "trial").write_text("A B\n")
        self.refresh()
        self.assertTrue(self.unchanged())
        (self.state / "trial").unlink()
        self.refresh()
        self.assertFalse(self.unchanged())
        for name in ("store-fetch", "store-switch", "store-update.sh"):
            self.assertEqual((self.store / name).read_text(), f"new {name}\n")
            self.assertEqual(stat.S_IMODE((self.store / name).stat().st_mode), 0o755)
        self.assertEqual((self.store / "wifi/wifi.sh").read_text(), "new wifi.sh\n")
        self.assertEqual((self.store / "wifi/store-ca.pem").read_text(), "ca\n")
        self.assertEqual((self.store / "release.pem").read_text(), "key\n")
        self.assertEqual((self.store / "bootstrap-generation").read_text(), "2\n")
        self.assertEqual((self.root / "run/entry-store-boot.log").read_text(), "bootstrap 2\n")
        self.assertEqual([p.name for p in self.store.iterdir() if p.name.startswith(".")], [])

    def test_only_forward_and_only_with_signed_updates(self):
        (self.store / "bootstrap-generation").write_text("2\n")
        self.refresh()
        self.assertTrue(self.unchanged())
        (self.store / "bootstrap-generation").unlink()
        (self.store / "current").unlink()
        os.symlink("slots/A", self.store / "current")  # initial installation without the updater
        self.refresh()
        self.assertTrue(self.unchanged())

    def test_incomplete_payload_changes_nothing(self):
        (self.payload / "boot-store-switch").write_text("")
        self.refresh(ok=False)
        self.assertTrue(self.unchanged())
        self.assertFalse((self.store / "bootstrap-generation").exists())
        (self.payload / "boot-generation").unlink()  # an older plugin without a bootstrap
        self.refresh()
        self.assertTrue(self.unchanged())


if __name__ == "__main__":
    unittest.main()
