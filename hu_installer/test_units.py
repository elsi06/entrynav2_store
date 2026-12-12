"""Signatures, release lists, planning, Wi-Fi keys, parsers and askpass."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from hu_installer import askpass, fixtures, netif, planning, releases, remote, trust, wifi
from hu_installer import i18n

i18n.use("en")  # messages are checked in English

ROOT = Path(__file__).resolve().parents[1]
HAS_OPENSSL = shutil.which("openssl") is not None


class TrustTest(unittest.TestCase):
    def test_embedded_key_matches_repository_key(self):
        self.assertEqual(trust.STORE_KEY_PEM.strip(), (ROOT / "hu_store/store-release-key.pem").read_text().strip())
        modulus, exponent = trust.load_public_key(trust.STORE_KEY_PEM)
        self.assertEqual((modulus.bit_length(), exponent), (3072, 65537))

    @unittest.skipUnless(HAS_OPENSSL, "needs openssl")
    def test_verify_against_openssl(self):
        with tempfile.TemporaryDirectory() as folder:
            key, public = fixtures.signing_key(Path(folder))
            data = Path(folder) / "data"
            data.write_bytes(b"payload")
            signature = fixtures.sign(key, data).read_bytes()
            self.assertTrue(trust.verify(b"payload", signature, public))
            self.assertFalse(trust.verify(b"payload!", signature, public))
            self.assertFalse(trust.verify(b"payload", signature, trust.STORE_KEY_PEM))


def api_entry(tag, names, published="2026-12-10T00:00:00Z", draft=False, prerelease=True):
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "published_at": published,
            "assets": [{"name": n, "browser_download_url": f"https://example.test/{tag}/{n}"} for n in names]}


FULL = list(releases.SLOT_FILES) + ["MANIFEST", "MANIFEST.sig"]


class ReleaseListTest(unittest.TestCase):
    def test_newest_first_and_incomplete_skipped(self):
        entries = [api_entry("v0.2.4-beta.1", FULL), api_entry("v0.2.5-beta.1", FULL + [releases.BASE_KIT,
                                                                                       releases.BASE_KIT + ".sig"]),
                   api_entry("v0.2.6-beta.1", FULL[:-1]), api_entry("v0.3.0", FULL, draft=True),
                   api_entry("v0.2.10-beta.1", FULL), api_entry("v0.2.10-beta.2", FULL, "2026-12-11T00:00:00Z"),
                   api_entry("android-auto", FULL)]
        found = releases.list_releases(lambda url, limit: json.dumps(entries).encode())
        self.assertEqual([r.tag for r in found], ["v0.2.10-beta.2", "v0.2.5-beta.1", "v0.2.4-beta.1"])
        self.assertTrue(found[1].has_base_kit)

    @unittest.skipUnless(HAS_OPENSSL, "needs openssl")
    def test_download_verifies_and_caches(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            key, public = fixtures.signing_key(folder)
            source = fixtures.make_release(folder, "0.2.5", key)
            release = releases.Release("v0.2.5-beta.1", "0.2.5", True,
                                       {n: f"https://x/{n}" for n in FULL})
            calls = []

            def fetcher(url, limit):
                calls.append(url)
                return (source / url.rsplit("/", 1)[1]).read_bytes()
            saved = trust.STORE_KEY_PEM
            trust.STORE_KEY_PEM = public
            try:
                path = releases.download_release(release, folder / "cache", fetcher)
                self.assertEqual(releases.verify_release_dir(path), "0.2.5")
                count = len(calls)
                releases.download_release(release, folder / "cache", fetcher)
                self.assertEqual(len(calls), count)  # served from the verified cache
                (path / "NOTICE").write_bytes(b"changed")
                with self.assertRaises(releases.ReleaseError):
                    releases.verify_release_dir(path)
                self.assertEqual(releases.cached_releases(folder / "cache"), [])
            finally:
                trust.STORE_KEY_PEM = saved


class PlanningTest(unittest.TestCase):
    kit = releases.BaseKit(Path("kit"), "0" * 64, ["202402191339"], "0.2.0", b"")
    base = {"uid": "0", "arch": "armv7l", "firmware": "202402191339", "store": "absent"}

    def plan(self, version="0.2.5", **status):
        return planning.preview({**self.base, **status}, version, self.kit)

    def test_cases(self):
        self.assertEqual(self.plan().action, "fresh")
        self.assertEqual(self.plan(store="present", current_link="slots/A", slot_a_version="0.2.0").action,
                         "integrate")
        updater = dict(store="present", current_link=planning.BRIDGE, active_version="0.2.4")
        self.assertEqual(self.plan(**updater).action, "update")
        self.assertEqual(self.plan("0.2.4", **updater).action, "current")
        self.assertEqual(self.plan(updater_pending="A B", **updater).action, "staged")
        self.assertEqual(self.plan(updater_trial="A B", **updater).action, "blocked")
        self.assertEqual(self.plan("0.2.3", **updater).action, "blocked")
        allowed = planning.preview({**self.base, **updater}, "0.2.3", self.kit, allow_older=True)
        self.assertEqual((allowed.action, allowed.downgrade), ("update", True))
        self.assertEqual(self.plan("0.1.0").action, "blocked")
        self.assertEqual(self.plan(firmware="202111011321").action, "blocked")
        self.assertEqual(self.plan(uid="1000").action, "blocked")
        newer_kit = releases.BaseKit(Path("kit"), "0" * 64, ["202402191339"], "0.2.0", b"", generation=2)
        refresh = planning.preview({**self.base, **updater}, "0.2.4", newer_kit)
        self.assertEqual((refresh.action, refresh.bootstrap, refresh.changes), ("current", True, True))
        self.assertIn("generation 1 to 2", refresh.text)
        same = planning.preview({**self.base, **updater, "bootstrap_generation": "2"}, "0.2.4", newer_kit)
        self.assertEqual((same.bootstrap, same.changes), (False, False))
        relaxed = planning.preview({**self.base, "firmware": "202111011321"}, "0.2.5", self.kit, any_firmware=True)
        self.assertEqual((relaxed.action, len(relaxed.warnings)), ("fresh", 1))


class WifiTest(unittest.TestCase):
    def test_ieee_80211i_vector(self):
        self.assertEqual(wifi.derive_psk("IEEE", "password"),
                         "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e")

    def test_payload_and_validation(self):
        self.assertEqual(wifi.profile_payload("Home", "a" * 64, True), b"486f6d65 " + b"a" * 64 + b" auto\n")
        for ssid, password in (("", "password"), ("x" * 33, "password"), ("Home", "short"), ("Home", "pässword1")):
            with self.assertRaises(ValueError):
                wifi.profile_payload(ssid, password, True)


class ParserTest(unittest.TestCase):
    def test_ifconfig_macos(self):
        text = ("en0: flags=8863<UP> mtu 1500\n\tinet 192.168.1.5 netmask 0xffffff00\n"
                "en7: flags=8863<UP> mtu 1500\n\tinet 169.254.33.9 netmask 0xffff0000 broadcast 169.254.255.255\n")
        self.assertEqual(netif.parse_ifconfig(text), [("en7", "169.254.33.9")])

    def test_ip_addr_linux(self):
        text = ("2: wlan0    inet 192.168.1.5/24 brd 192.168.1.255 scope global wlan0\n"
                "3: enx001122    inet 169.254.7.8/16 brd 169.254.255.255 scope link enx001122\n")
        self.assertEqual(netif.parse_ip_addr(text), [("enx001122", "169.254.7.8")])

    def test_neighbours_all_platforms(self):
        text = ("? (169.254.1.0) at 0:1a:37:1:2:3 on en7 ifscope [ethernet]\n"
                "? (169.254.255.255) at ff:ff:ff:ff:ff:ff on en7 [ethernet]\n"
                "  169.254.76.130        00-1a-37-aa-bb-cc     dynamic\n"
                "  169.254.9.9           ff-ff-ff-ff-ff-ff     static\n"
                "169.254.5.5 dev eth1 lladdr 00:1a:37:00:00:01 REACHABLE\n"
                "169.254.6.6 dev eth1 FAILED\n")
        self.assertEqual(netif.parse_neighbours(text), ["169.254.1.0", "169.254.76.130", "169.254.5.5"])

    def test_output_protocol(self):
        values, blocks, plain = remote.parse_output(
            ["hello", "@@a=1", "@@listing_begin", "x", "@@b=2", "@@listing_end", "@@c=x=y"])
        self.assertEqual(values, {"a": "1", "c": "x=y"})
        self.assertEqual(blocks, {"listing": ["x", "@@b=2"]})
        self.assertEqual(plain, ["hello"])

    def test_remote_arguments_are_tokens(self):
        self.assertIn("entry-store-installer install none", remote.remote_command("true", ["install", "none"]))
        with self.assertRaises(ValueError):
            remote.remote_command("true", ["a;reboot"])


class AskpassTest(unittest.TestCase):
    def test_helper_answers_from_this_process(self):
        prompts = []

        def answer(prompt):
            prompts.append(prompt)
            return "s3cret päss€" if "password" in prompt else None
        server = askpass.Server(answer)
        try:
            env = server.environment()
            env["PYTHONPATH"] = str(ROOT)
            helper = server.helper()
            command = [helper] if sys.platform != "win32" else ["cmd", "/c", helper]
            result = subprocess.run(command + ["root@hu's password:"], env=env, capture_output=True)
            self.assertEqual((result.returncode, result.stdout), (0, "s3cret päss€\n".encode("utf-8")))
            refused = subprocess.run(command + ["Continue (yes/no)?"], env=env, capture_output=True, text=True)
            self.assertEqual(refused.returncode, 1)
            env[askpass.ENV_TOKEN] = "forged"
            forged = subprocess.run(command + ["password:"], env=env, capture_output=True, text=True)
            self.assertEqual(forged.returncode, 1)
        finally:
            server.close()
        self.assertEqual(prompts, ["root@hu's password:", "Continue (yes/no)?"])


if __name__ == "__main__":
    unittest.main()
