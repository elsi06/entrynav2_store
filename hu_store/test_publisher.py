"""Publisher contract regressions; run with python3 -m unittest discover -s hu_store."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from app_package import AA_FILES
from publisher import load_manifest, run

HERE = Path(__file__).resolve().parent


def device_manifest_check():
    """The awk program store_native.sh runs on a verified package manifest."""
    script = (HERE / "store_native.sh").read_text()
    return re.search(r'awk -v id="\$id" -v repo="\$repo" \'(.*?)\' "\$manifest" \|\| exit 5', script, re.S)[1]


class PublisherTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.root = self.temp / "repo"
        self.root.mkdir()
        (self.root / "reader").write_bytes(b"publisher output")
        self.fields = dict(schema=1, id="reader", repository="storelab/reader", name="Reader",
                           target="entryevo-002.176.001-armhf", files={"bin/reader": "reader"})
        self.path = self.root / "entrynav2-store.json"
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.fields))

    def test_build_survives_source_move_with_identical_signed_assets(self):
        key = self.temp / "test.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        run(self.root, "1.0.0", "StoreLab/reader")
        first = self.temp / "first"
        run(self.root, "1.0.0", output=first, signing_key=key)
        (self.root / "reader").rename(self.root / "renamed")
        with self.assertRaisesRegex(ValueError, "Missing regular"):
            run(self.root, "1.0.0")
        self.fields["files"]["bin/reader"] = "renamed"
        self.write()
        second = self.temp / "second"
        run(self.root, "1.0.0", output=second, signing_key=key)
        def contents(path):
            return {f.name: f.read_bytes() for f in path.iterdir()}
        self.assertEqual(contents(first), contents(second))
        subprocess.run(["openssl", "dgst", "-sha256", "-verify", second / "store-source-key.pem",
                        "-signature", second / "store-package.manifest.sig", second / "store-package.manifest"],
                       check=True, stdout=subprocess.DEVNULL)

    def test_rejects_invalid_source_and_destination_paths(self):
        (self.root / "linked").symlink_to(self.temp, target_is_directory=True)
        for dest, src in (("bin/x", "../reader"), ("bin/x", "/tmp/data"), ("bin/x", ".git/config"),
                          ("bin/x", "linked/repo/reader"), ("bin/../x", "reader"), ("system/x", "reader")):
            with self.subTest(dest=dest, src=src):
                self.fields["files"] = {dest: src}
                self.write()
                with self.assertRaises(ValueError):
                    run(self.root, "1.0.0")
        self.fields["files"] = {"bin/Reader": "reader", "bin/reader": "reader"}
        self.write()
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            run(self.root, "1.0.0")

    def test_identity_and_schema(self):
        with self.assertRaisesRegex(ValueError, "must match"):
            load_manifest(self.root, "someone/reader")
        self.path.write_text('{"schema":1,"schema":1}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            load_manifest(self.root)
        for invalid in (True, 0, 4, "2"):
            self.fields["schema"] = invalid
            self.write()
            with self.assertRaisesRegex(ValueError, "schema"):
                load_manifest(self.root)

    def test_schema_two_nests_share_assets_and_declares_store_version(self):
        (self.root / "map").write_bytes(b"tiles")
        self.fields["files"] = {"bin/reader": "reader", "share/maps/de/tiles.bin": "map"}
        self.fields["min_store_version"] = "0.3.0"
        self.write()
        with self.assertRaisesRegex(ValueError, "unknown"):
            load_manifest(self.root)
        del self.fields["min_store_version"]
        self.write()
        with self.assertRaisesRegex(ValueError, "schema 2"):
            run(self.root, "1.0.0")
        self.fields.update(schema=2, min_store_version="0.3.0")
        self.write()
        key = self.temp / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        run(self.root, "1.0.0", output=self.temp / "out", signing_key=key)
        manifest = (self.temp / "out/store-package.manifest").read_text().splitlines()
        self.assertEqual(manifest[5], "requires 0.3.0")
        self.assertTrue(manifest[7].startswith("file 0644 5 ") and manifest[7].endswith(" share/maps/de/tiles.bin"))
        self.assertEqual((self.temp / "out/share--maps--de--tiles.bin").read_bytes(), b"tiles")
        for files in ({"share/a/b/c/d/e": "map"}, {"share/a--b/c": "map", "share/a/b--c": "reader"},
                      {"share/a": "map", "share/a/b": "reader"}, {"bin/x/y": "map"}, {"share/../x": "map"}):
            with self.subTest(files=files):
                self.fields["files"] = files
                self.write()
                with self.assertRaises(ValueError):
                    run(self.root, "1.0.0", output=self.temp / "bad", signing_key=key)
        self.fields["min_store_version"] = "0.3"
        self.write()
        with self.assertRaises(ValueError):
            load_manifest(self.root)

    def test_schema_three_keeps_unknown_fields_fatal(self):
        (self.root / "map").write_bytes(b"tiles")
        self.fields.update(schema=3, min_store_version="0.3.0",
                           files={"bin/reader": "reader", "share/maps/tiles.bin": "map"})
        self.write()
        self.assertEqual(load_manifest(self.root)["schema"], 3)
        key = self.temp / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        run(self.root, "1.0.0", output=self.temp / "out", signing_key=key)
        self.assertEqual((self.temp / "out/store-package.manifest").read_text().splitlines()[5], "requires 0.3.0")
        for field in ("x-homepage", "capabilities"):
            with self.subTest(field=field):
                self.fields[field] = []
                self.write()
                with self.assertRaisesRegex(ValueError, "unknown"):
                    load_manifest(self.root)
                del self.fields[field]

    @unittest.skipUnless(shutil.which("awk"), "needs awk")
    def test_device_parser_skips_signed_x_lines_only(self):
        key = self.temp / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        self.fields["release_notes"] = "notes.txt"
        (self.root / "notes.txt").write_text("Fixed things.\n")
        self.write()
        run(self.root, "1.0.0", output=self.temp / "out", signing_key=key)
        original = (self.temp / "out/store-package.manifest").read_text()

        def accepted(text):
            manifest = self.temp / "candidate.manifest"
            manifest.write_text(text)
            return subprocess.run(["awk", "-v", "id=reader", "-v", "repo=storelab/reader", device_manifest_check(),
                                   manifest]).returncode == 0

        self.assertTrue(accepted(original))
        lines = original.splitlines(True)
        self.assertTrue(accepted(original + "x-homepage https://example.com/reader\n"))
        self.assertTrue(accepted("".join(lines[:5] + ["requires 0.1.0\n", "x-b 1 2 3\n"] + lines[5:])))
        # Older Stores look for requires on line 6 only, so nothing may push it further down.
        for bad in (original + "unknown network\n", original + "X-upper 1\n",
                    "".join(lines[:4] + ["x-early\n"] + lines[4:]),
                    "".join(lines[:5] + ["x-a\n", "requires 0.1.0\n"] + lines[5:]),
                    original.replace("file ", "x-file ")):
            with self.subTest(bad=bad):
                self.assertFalse(accepted(bad))

    def test_schema_three_declares_permissions_and_raises_requires(self):
        key = self.temp / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        self.fields.update(schema=2, permissions=["network"])
        self.write()
        with self.assertRaisesRegex(ValueError, "unknown"):
            load_manifest(self.root)
        for permissions in (["camera"], ["wifi", "wifi"], "network", [1], {"network": True}):
            with self.subTest(permissions=permissions):
                self.fields.update(schema=3, permissions=permissions)
                self.write()
                with self.assertRaises(ValueError):
                    load_manifest(self.root)
        self.fields.update(schema=3, permissions=["wifi", "network"])
        self.write()
        run(self.root, "1.0.0", output=self.temp / "out", signing_key=key)
        manifest = (self.temp / "out/store-package.manifest").read_text().splitlines()
        self.assertEqual(manifest[5:7], ["requires 0.2.0", "permissions network,wifi"])
        # A higher min_store_version wins; none at all and no permissions writes neither line.
        self.fields["min_store_version"] = "0.4.1"
        self.write()
        run(self.root, "1.0.0", output=self.temp / "higher", signing_key=key)
        self.assertEqual((self.temp / "higher/store-package.manifest").read_text().splitlines()[5], "requires 0.4.1")
        del self.fields["min_store_version"]
        self.fields["permissions"] = []
        self.write()
        run(self.root, "1.0.0", output=self.temp / "none", signing_key=key)
        self.assertTrue((self.temp / "none/store-package.manifest").read_text().splitlines()[5].startswith("file "))

    @unittest.skipUnless(shutil.which("awk"), "needs awk")
    def test_device_parser_accepts_canonical_permissions_only(self):
        key = self.temp / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key], check=True, stderr=subprocess.DEVNULL)
        self.fields.update(schema=3, permissions=["background", "network", "system-files", "vehicle-bus", "wifi"])
        self.write()
        run(self.root, "1.0.0", output=self.temp / "out", signing_key=key)
        original = (self.temp / "out/store-package.manifest").read_text()

        def accepted(text):
            manifest = self.temp / "candidate.manifest"
            manifest.write_text(text)
            return subprocess.run(["awk", "-v", "id=reader", "-v", "repo=storelab/reader", device_manifest_check(),
                                   manifest]).returncode == 0

        self.assertTrue(accepted(original))
        line = "permissions background,network,system-files,vehicle-bus,wifi"
        for bad in ("permissions network,background", "permissions wifi,wifi", "permissions camera",
                    "permissions network,", "permissions", "permissions network wifi"):
            with self.subTest(bad=bad):
                self.assertFalse(accepted(original.replace(line, bad)))
        self.assertFalse(accepted(original + "permissions network\n"))
        # The header stays fixed: permissions cannot replace one of the first five lines.
        lines = original.splitlines(True)
        self.assertFalse(accepted("".join(lines[:4] + ["permissions network\n"] + lines[5:])))

    def test_android_auto_curated_identity_and_required_files(self):
        self.fields["id"] = "android-auto"
        self.write()
        with self.assertRaisesRegex(ValueError, "curated"):
            run(self.root, "1.0.0")
        self.fields["repository"] = "elsi06/EntryNav2-Android-Auto"
        self.write()
        with self.assertRaisesRegex(ValueError, "two binaries"):
            run(self.root, "1.0.0")
        self.fields["files"] = {dest: "reader" for dest in AA_FILES}
        self.write()
        run(self.root, "1.0.0")

    def test_signing_key_cannot_be_included_as_release_notes(self):
        key = self.root / "secret.pem"
        key.write_text("secret")
        self.fields["release_notes"] = "secret.pem"
        self.write()
        with self.assertRaisesRegex(ValueError, "signing key"):
            run(self.root, "1.0.0", output=self.temp / "out", signing_key=key)


if __name__ == "__main__":
    unittest.main()
