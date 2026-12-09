"""Runtime catalog contract; run with python3 -m unittest discover -s hu_store."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from app_package import package
from store_catalog import CHANNEL, build, check_online, fingerprint, load, parse, render

FP = "A" * 64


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

    def test_build_is_signed_by_store_key(self):
        self.submit()
        store_key = key(self.temp / "store.pem")
        out = self.temp / "out"
        build(self.temp / "catalog", out, "5", store_key)
        public = self.temp / "store.pub"
        subprocess.run(["openssl", "pkey", "-in", store_key, "-pubout", "-out", public], check=True)
        subprocess.run(["openssl", "dgst", "-sha256", "-verify", public, "-signature",
                        out / "store-catalog.txt.sig", out / "store-catalog.txt"], check=True, capture_output=True)
        self.assertEqual(parse((out / "store-catalog.txt").read_bytes())[0], 5)
        with self.assertRaises(FileExistsError):
            build(self.temp / "catalog", out, "6", store_key)

    def test_online_check_matches_published_channel(self):
        publisher = key(self.temp / "publisher.pem")
        payload = self.temp / "payload/bin"
        payload.mkdir(parents=True)
        (payload / "reader").write_text("#!/bin/sh\n")
        channel = self.temp / "github/storelab/reader" / CHANNEL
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
