"""Runtime catalog contract; run with python3 -m unittest discover -s hu_store."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from app_package import package
from store_catalog import CATALOGS, CHANNEL, build, check_online, fingerprint, load, parse, render

FP = "A" * 64
HERE = Path(__file__).resolve().parent


def device_catalog_check():
    """The awk program store_sources.sh runs on a signature-checked catalog file."""
    script = (HERE / "store_sources.sh").read_text()
    return re.search(r'awk -v want="\$\{2:-\}" \'(.*?)\' "\$1"', script, re.S)[1]


def key(path):
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                    "-out", path], check=True, stderr=subprocess.DEVNULL)
    return path


class CatalogTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.apps = self.temp / "catalog/apps"
        self.apps.mkdir(parents=True)

    def submit(self, **fields):
        entry = dict(id="reader", name="Reader", repository="storelab/reader", fingerprint=FP)
        entry.update(fields)
        (self.apps / f"{entry['id']}.json").write_text(json.dumps(entry))
        return entry

    def test_entries_are_sorted_by_name_and_round_trip(self):
        self.submit(id="zebra", name="Atlas", repository="a/zebra")
        self.submit()
        (self.apps / ".gitkeep").write_text("")
        data = render(load(self.temp / "catalog"), 2026120801)
        self.assertEqual(data.decode(), "entrynav2-store-catalog 1\nserial 2026120801\n"
                         f"app zebra {FP} a/zebra Atlas\napp reader {FP} storelab/reader Reader\n")
        serial, entries = parse(data)
        self.assertEqual((serial, [e["id"] for e in entries]), (2026120801, ["zebra", "reader"]))
        self.assertEqual(parse(render([], 7)), (7, []))

    def test_format_two_has_its_own_header_and_canonical_form(self):
        entries = [dict(id="reader", name="Reader", repository="storelab/reader", fingerprint=FP)]
        v1, v2 = render(entries, 3), render(entries, 3, 2)
        self.assertEqual(v2, v1.replace(b"entrynav2-store-catalog 1\n", b"entrynav2-store-catalog 2\n"))
        self.assertEqual(parse(v2), parse(v1))
        self.assertEqual(parse(v2, 2), (3, entries))
        # A file served under one format's name never passes as the other.
        for data, version in ((v1, 2), (v2, 1)):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "Unsupported"):
                parse(data, version)
        for bad in (v2.replace(b"catalog 2", b"catalog 3"), v2.replace(b"catalog 2", b"catalog 02"),
                    v1 + b"withdraw reader 1.0.0\n", v2 + b"x-note hello\n", v2.replace(b"serial 3", b"serial 03")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad)

    def test_format_two_lists_withdrawn_versions_in_canonical_order(self):
        entries = [dict(id="reader", name="Reader", repository="storelab/reader", fingerprint=FP,
                        withdrawn=["1.10.0", "1.2.0"]),
                   dict(id="clock", name="Zclock", repository="storelab/clock", fingerprint=FP, withdrawn=["2.0.0"])]
        v1, v2 = render(entries, 3), render(entries, 3, 2)
        self.assertNotIn(b"withdraw", v1)
        self.assertTrue(v2.endswith(b"\nwithdraw clock 2.0.0\nwithdraw reader 1.2.0\nwithdraw reader 1.10.0\n"))
        serial, parsed = parse(v2, 2)
        self.assertEqual({e["id"]: e.get("withdrawn") for e in parsed},
                         {"reader": ["1.2.0", "1.10.0"], "clock": ["2.0.0"]})
        apps = v2[:v2.index(b"withdraw")]
        for bad in (apps + b"withdraw reader 1.10.0\nwithdraw reader 1.2.0\n",   # version order
                    apps + b"withdraw reader 1.2.0\nwithdraw clock 2.0.0\n",     # id order
                    apps + b"withdraw reader 1.2.0\nwithdraw reader 1.2.0\n",    # duplicate
                    apps + b"withdraw other 1.0.0\n",                             # not listed
                    apps + b"withdraw reader 1.2\n",                              # not a version
                    apps.replace(b"app reader", b"withdraw clock 2.0.0\napp reader")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad, 2)

    @unittest.skipUnless(shutil.which("awk"), "needs awk")
    def test_device_parser_matches_withdraw_rules(self):
        entries = [dict(id="reader", name="Reader", repository="storelab/reader", fingerprint=FP,
                        withdrawn=["1.2.0", "1.10.0"]),
                   dict(id="clock", name="Zclock", repository="storelab/clock", fingerprint=FP, withdrawn=["2.0.0"])]

        def accepted(data, want=""):
            result = subprocess.run(["awk", "-v", f"want={want}", device_catalog_check()], input=data,
                                    capture_output=True)
            return result.returncode == 0 and result.stdout == data

        v1, v2 = render(entries, 3), render(entries, 3, 2)
        self.assertTrue(accepted(v1, "1") and accepted(v2, "2") and accepted(v2))
        apps = v2[:v2.index(b"withdraw")]
        for bad in (v1 + b"withdraw reader 1.2.0\n",
                    apps + b"withdraw reader 1.10.0\nwithdraw reader 1.2.0\n",
                    apps + b"withdraw reader 1.2.0\nwithdraw clock 2.0.0\n",
                    apps + b"withdraw reader 1.2.0\nwithdraw reader 1.2.0\n",
                    apps + b"withdraw other 1.0.0\n", apps + b"withdraw reader 1.2\n",
                    apps + b"withdraw reader 01.2.0\n", apps + b"withdraw reader 1.2.0 x\n",
                    apps + b"withdraw reader 1.2.0\n" + apps.split(b"\n", 2)[2]):
            with self.subTest(bad=bad):
                self.assertFalse(accepted(bad))
                with self.assertRaises(ValueError):
                    parse(bad)

    def test_submission_withdrawn_versions_are_checked(self):
        for withdrawn in (["1.0"], ["1.0.0", "1.0.0"], "1.0.0", [1], ["01.0.0"]):
            with self.subTest(withdrawn=withdrawn):
                for stale in self.apps.iterdir():
                    stale.unlink()
                self.submit(withdrawn=withdrawn)
                with self.assertRaises(ValueError):
                    load(self.temp / "catalog")
        for stale in self.apps.iterdir():
            stale.unlink()
        self.submit(withdrawn=["1.1.0"])
        self.assertEqual(load(self.temp / "catalog")[0]["withdrawn"], ["1.1.0"])

    def test_submissions_are_rejected(self):
        cases = [dict(id="android-auto"), dict(repository="Jiraiya43/EntryNav2-Android-Auto"),
                 dict(fingerprint=FP.lower()), dict(name="Reader "), dict(name="Reader!")]
        for fields in cases:
            with self.subTest(fields=fields):
                for stale in self.apps.iterdir():
                    stale.unlink()
                self.submit(**fields)
                with self.assertRaises(ValueError):
                    load(self.temp / "catalog")
        for stale in self.apps.iterdir():
            stale.unlink()
        self.submit()
        self.submit(id="other", repository="StoreLab/Reader")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            load(self.temp / "catalog")
        (self.apps / "other.json").write_text(json.dumps(dict(id="else", name="E", repository="e/e", fingerprint=FP)))
        with self.assertRaisesRegex(ValueError, "must be named"):
            load(self.temp / "catalog")
        (self.apps / "other.json").write_text('{"id":"other","id":"other"}')
        with self.assertRaisesRegex(ValueError, "Duplicate JSON"):
            load(self.temp / "catalog")

    def test_parser_requires_canonical_bytes(self):
        good = render([dict(id="reader", name="Reader", repository="storelab/reader", fingerprint=FP)], 3)
        for bad in (good.replace(b"app reader ", b"app  reader "), good.replace(b"\n", b"\r\n"),
                    good.replace(b"serial 3", b"serial 03"), good[:-1], good + good.splitlines(True)[2],
                    good.replace(b"Reader\n", b"Reader\x00\n")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad)
        with self.assertRaises(ValueError):
            render([], 0)

    def test_build_signs_both_formats_with_store_key(self):
        entry = self.submit()
        store_key = key(self.temp / "store.pem")
        out = self.temp / "out"
        build(self.temp / "catalog", out, "5", store_key)
        self.assertEqual(sorted(f.name for f in out.iterdir()),
                         ["store-catalog-2.txt", "store-catalog-2.txt.sig", "store-catalog.txt", "store-catalog.txt.sig"])
        public = self.temp / "store.pub"
        subprocess.run(["openssl", "pkey", "-in", store_key, "-pubout", "-out", public], check=True)
        for version, name in CATALOGS.items():
            with self.subTest(name=name):
                subprocess.run(["openssl", "dgst", "-sha256", "-verify", public, "-signature",
                                out / (name + ".sig"), out / name], check=True, capture_output=True)
                self.assertEqual(parse((out / name).read_bytes(), version), (5, [entry]))
        # Stores that only read format 1 get the same bytes as before format 2 existed.
        self.assertEqual((out / "store-catalog.txt").read_bytes(),
                         f"entrynav2-store-catalog 1\nserial 5\napp reader {FP} storelab/reader Reader\n".encode())
        with self.assertRaises(FileExistsError):
            build(self.temp / "catalog", out, "6", store_key)

    def test_online_check_matches_published_channel(self):
        publisher = key(self.temp / "publisher.pem")
        payload = self.temp / "payload/bin"
        payload.mkdir(parents=True)
        (payload / "reader").write_text("#!/bin/sh\n")
        channel = self.temp / "github/StoreLab/Reader" / CHANNEL
        channel.parent.mkdir(parents=True)
        package("reader", "storelab/reader", "1.0.0", payload.parent, channel, publisher, name="Reader")
        pinned = fingerprint(channel / "store-source-key.pem")
        base = (self.temp / "github").as_uri()
        entry = dict(id="reader", name="Reader", repository="StoreLab/Reader", fingerprint=pinned)
        check_online(entry, base)
        for fields, message in ((dict(fingerprint=FP), "does not match"), (dict(name="Other"), "differ"),
                                (dict(repository="storelab/missing"), "cannot read")):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                check_online(dict(entry, **fields), base)


if __name__ == "__main__":
    unittest.main()
