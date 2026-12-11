"""Run the real head-unit scripts through a stand-in ssh client on this machine.

The stand-in decodes the transported script like the head unit does, moves the
absolute head-unit paths into a fake unit folder, provides stubs for tools a
desktop lacks (flock, GNU stat, systemctl) and can ask for a password through
SSH_ASKPASS exactly like OpenSSH."""
import json
import os
import shutil
import socket
import stat
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path

from hu_installer import cli, fixtures, keystore, releases, remote, scripts, trust, wifi
from hu_installer import i18n

i18n.use("en")  # messages are checked in English

FAKE_SSH = textwrap.dedent(r'''
    #!PYTHON
    import base64, json, os, re, subprocess, sys
    want = os.environ.get("FAKE_SSH_PASSWORD")
    if want:
        answer = subprocess.run([os.environ["SSH_ASKPASS"], "root@hu's password: "], capture_output=True, text=True)
        if answer.returncode or answer.stdout.rstrip("\n") != want:
            print("Permission denied", file=sys.stderr)
            sys.exit(255)
    command = sys.argv[-1]
    rewrite = json.loads(os.environ.get("FAKE_HU_REWRITE", "{}"))
    env = dict(os.environ, PATH=os.environ["FAKE_HU_STUBS"] + os.pathsep + os.environ["PATH"])
    if not rewrite:
        sys.exit(subprocess.call(["sh", "-c", command], env=env))
    match = re.fullmatch(r'sh -c "\$\(printf %s (\S+) \| openssl base64 -d -A\)" entry-store-installer ?(.*)', command)
    script = base64.b64decode(match.group(1)).decode()
    for old, new in rewrite.items():
        script = script.replace(old, new)
    sys.exit(subprocess.call(["sh", "-c", script, "entry-store-installer"] + match.group(2).split(), env=env))
''').lstrip()

STUBS = {
    "id": "#!/bin/sh\n[ \"$1\" = -u ] && { echo 0; exit 0; }\nexec /usr/bin/id \"$@\"\n",
    "uname": "#!/bin/sh\n[ \"$1\" = -m ] && { echo armv7l; exit 0; }\nexec /usr/bin/uname \"$@\"\n",
    "flock": "#!/bin/sh\nexit 0\n",
    "systemctl": "#!/bin/sh\necho \"systemctl $*\" >> \"$FAKE_HU_ROOT/systemctl.log\"\n",
    "stat": "#!/bin/sh\n[ \"$1\" = -c ] && exec PYTHON -c 'import os,sys; s=os.stat(sys.argv[1]); "
            "print(f\"{s.st_uid}:{s.st_gid}\")' \"$3\"\nexec /usr/bin/stat \"$@\"\n",
}
SCRIPT = Path(__file__).resolve().parents[1] / "hu_store" / "vehicle_install.sh"


class QuietUI(cli.ConsoleUI):
    def __init__(self, secrets=()):
        super().__init__(assume_yes=True)
        self.secrets = list(secrets)
        self.asked = 0
        self.lines = []

    interactive = False

    def say(self, text):
        self.lines.append(text)

    def remote(self, text):
        self.lines.append("HU: " + text)

    def secret(self, prompt, kind=None):
        self.asked += 1
        return self.secrets.pop(0) if self.secrets else None


@unittest.skipIf(sys.platform == "win32" or not shutil.which("openssl"), "needs a POSIX shell and openssl")
class RemoteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory()
        folder = Path(cls.shared.name)
        cls.key, cls.public = fixtures.signing_key(folder)
        cls.release = fixtures.make_release(folder, "0.2.5", cls.key)
        cls.kit_path = fixtures.make_base_kit(folder, cls.public, SCRIPT)
        fixtures.sign(cls.key, cls.kit_path)

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.unit = fixtures.make_unit(self.root / "unit")
        stubs = self.root / "stubs"
        stubs.mkdir()
        for name, body in STUBS.items():
            (stubs / name).write_text(body.replace("PYTHON", sys.executable))
            (stubs / name).chmod(0o755)
        self.ssh = self.root / "ssh"
        self.ssh.write_text(FAKE_SSH.replace("PYTHON", sys.executable))
        self.ssh.chmod(0o755)
        u = str(self.unit)
        self.saved_env = dict(os.environ)
        os.environ.update(FAKE_HU_STUBS=str(stubs), FAKE_HU_ROOT=str(self.root), ENTRY_STORE_TEST_ROOT=u,
                          FAKE_HU_REWRITE=json.dumps({"/var/local/data": u + "/var/local/data",
                                                      "/run/mini-extensions": u + "/run/mini-extensions",
                                                      "/opt/": u + "/opt/", "/etc/": u + "/etc/",
                                                      "/proc/mounts": u + "/proc/mounts"}))
        self.target = remote.Target(host="hu", known_hosts=self.root / "known_hosts", alias="test",
                                    ssh=str(self.ssh), multiplex=False)
        self.saved = (trust.STORE_KEY_PEM, cli.app_dir, keystore.available)
        trust.STORE_KEY_PEM = self.public
        (self.root / "app").mkdir()
        cli.app_dir = lambda: self.root / "app"
        keystore.available = lambda: False

    def tearDown(self):
        trust.STORE_KEY_PEM, cli.app_dir, keystore.available = self.saved
        os.environ.clear()
        os.environ.update(self.saved_env)
        self.tmp.cleanup()

    def selection(self):
        kit = releases.inspect_base_kit(self.kit_path, Path(str(self.kit_path) + ".sig").read_bytes())
        return cli.Selection("0.2.5", self.release, False, kit)

    def install(self, mode="install", profile=None, flags=()):
        selection = self.selection()
        lines = []
        result = remote.run(self.target, scripts.install_script(),
                            [mode, "none", selection.kit.sha256, *flags],
                            stdin=cli.outer_archive(selection, profile), echo=lines.append)
        return result, lines

    def test_status_through_unmodified_wrapper(self):
        os.environ["FAKE_HU_REWRITE"] = "{}"
        result = remote.run(self.target, scripts.status_script(backup=True))
        self.assertEqual(result.returncode, 0)
        self.assertEqual((result.get("uid"), result.get("arch")), ("0", "armv7l"))
        self.assertIn("listing", result.blocks)

    def test_install_and_wifi_profile(self):
        profile = wifi.profile_payload("Home Net", "correct horse", auto=True)
        result, lines = self.install(profile=profile)
        self.assertEqual(result.get("done"), "ok", "\n".join(lines))
        self.assertEqual(result.get("kit_result"), "fresh")
        self.assertEqual(result.get("kit_plan"), "current")  # the check after installing
        self.assertEqual(result.get("active_version"), "0.2.5")
        self.assertEqual(result.get("plugin_link"), str(self.unit / "opt/entry-store/current"))
        self.assertEqual(result.get("updater_conf"), "present")
        self.assertEqual(result.get("current_link"), str(self.unit / "var/local/data/entry-store/updater/current"))
        hex_name = wifi.ssid_hex("Home Net")
        saved = self.unit / "var/local/data/mini-extensions" / hex_name
        self.assertEqual(saved.read_text().strip(), wifi.derive_psk("Home Net", "correct horse"))
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertTrue((self.unit / "var/local/data/mini-extensions/auto" / hex_name).exists())
        self.assertNotIn("correct horse", "\n".join(result.lines))
        self.assertEqual(result.get("wifi_profiles"), hex_name + ",")

    def test_check_changes_nothing(self):
        result, _ = self.install(mode="check", profile=wifi.profile_payload("Home", "password1", False))
        self.assertEqual(result.get("done"), "ok")
        self.assertEqual(result.get("kit_plan"), "fresh")
        self.assertFalse((self.unit / "opt/entry-store").exists())
        self.assertFalse((self.unit / "var/local/data/mini-extensions").exists())

    def test_corrupt_transfer_and_failing_check(self):
        selection = self.selection()
        result = remote.run(self.target, scripts.install_script(), ["install", "none", "0" * 64],
                            stdin=cli.outer_archive(selection, None))
        self.assertIn("checksum", result.get("error"))
        (self.unit / "etc/version").write_text("202111011321\n")
        result, lines = self.install()
        self.assertEqual(result.get("step_failed"), "check")
        self.assertIn("not among the builds", "\n".join(lines))
        self.assertFalse((self.unit / "opt/entry-store").exists())

    def test_password_is_asked_once_and_retried_after_a_typo(self):
        os.environ["FAKE_SSH_PASSWORD"] = "right"
        ui = QuietUI(["wrong", "right"])
        args = cli.complete(cli.parser().parse_args(["status", "--host", "hu", "--ssh", str(self.ssh)]))
        session = cli.Session(args, ui)
        session.vehicle.hu = "hu"
        try:
            self.assertEqual(session.run(scripts.status_script()).get("uid"), "0")
            self.assertEqual(session.run(scripts.status_script()).get("uid"), "0")
        finally:
            session.close()
        self.assertEqual(ui.asked, 2)
        self.assertIn("Login refused. Check the root password.", ui.lines)

    def test_cli_install_flow(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(8)

        def serve():
            while True:
                try:
                    connection, _ = server.accept()
                except OSError:
                    return
                connection.sendall(b"SSH-2.0-OpenSSH_6.2\r\n")
                connection.close()
        threading.Thread(target=serve, daemon=True).start()
        try:
            code = cli.main(["install", "--release-dir", str(self.release), "--base-kit", str(self.kit_path),
                             "--host", "127.0.0.1", "--port", str(server.getsockname()[1]),
                             "--source", "127.0.0.1", "--gateway", "127.0.0.1", "--ssh", str(self.ssh),
                             "--yes", "--reboot", "no"])
        finally:
            server.close()
        self.assertEqual(code, 0)
        self.assertEqual((self.unit / "opt/entry-store/current/VERSION").read_text(), "0.2.5\n")
        report = json.loads(next((self.root / "app" / "reports").glob("*-install.json")).read_text())
        self.assertTrue(report["ok"])
        self.assertEqual(report["plan"]["action"], "fresh")
        self.assertTrue(list((self.root / "app" / "backups").glob("*-listing.txt")))


if __name__ == "__main__":
    unittest.main()
