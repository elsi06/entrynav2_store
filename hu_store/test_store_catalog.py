"""Runtime catalog contract; run with python3 -m unittest discover -s hu_store."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from app_package import package
from store_catalog import (CATALOGS, CHANNEL, DELEGATION, audit, build, check_delegation, check_online, delegate,
                           fingerprint, load, load_revoked, parse, parse_delegation, permission_hints, render,
                           render_delegation)

FP = "A" * 64
HERE = Path(__file__).resolve().parent


def device_catalog_check():
    """The awk program catalog_lib.sh runs on a signature-checked catalog file."""
    script = (HERE / "catalog_lib.sh").read_text()
    return re.search(r"awk -v want=\"\$\{2:-\}\" '(.*?)'", script, re.S)[1]


def public(private, path):
    subprocess.run(["openssl", "pkey", "-in", private, "-pubout", "-out", path], check=True)
    return path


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

    def keys(self):
        """Store release key pair, a delegated catalog key and its delegation of generation 1."""
        root = key(self.temp / "root.pem")
        catalog_key = key(self.temp / "catalog-key.pem")
        delegate(root, catalog_key, 1, self.temp / "delegation")
        return root, public(root, self.temp / "root.pub"), catalog_key

    def test_build_signs_format_three_with_catalog_key_and_legacy_formats_with_root(self):
        entry = self.submit()
        root, root_pub, catalog_key = self.keys()
        out = self.temp / "out"
        expires = build(self.temp / "catalog", out, "5", catalog_key, self.temp / "delegation", root,
                        valid_days=30, root_public=root_pub, now=1_800_000_000)
        self.assertEqual(expires, 1_800_000_000 + 30 * 86400)
        self.assertEqual(sorted(f.name for f in out.iterdir()),
                         ["catalog-key.pem", "catalog-key.txt", "catalog-key.txt.sig",
                          "store-catalog-2.txt", "store-catalog-2.txt.sig", "store-catalog-3.txt",
                          "store-catalog-3.txt.sig", "store-catalog.txt", "store-catalog.txt.sig"])
        catalog_pub = public(catalog_key, self.temp / "catalog.pub")
        for version, name in CATALOGS.items():
            with self.subTest(name=name):
                signer = catalog_pub if version == 3 else root_pub
                subprocess.run(["openssl", "dgst", "-sha256", "-verify", signer, "-signature",
                                out / (name + ".sig"), out / name], check=True, capture_output=True)
                self.assertEqual(parse((out / name).read_bytes(), version), (5, [entry]))
        # Stores that only read format 1 get the same bytes as before format 2 existed.
        self.assertEqual((out / "store-catalog.txt").read_bytes(),
                         f"entrynav2-store-catalog 1\nserial 5\napp reader {FP} storelab/reader Reader\n".encode())
        self.assertEqual(check_delegation(out, root_pub), (1, fingerprint(catalog_pub)))
        with self.assertRaises(FileExistsError):
            build(self.temp / "catalog", out, "6", catalog_key, self.temp / "delegation", root_public=root_pub)
        # Without the release key, only format 3 is written and the release key stays offline.
        build(self.temp / "catalog", self.temp / "only3", "6", catalog_key, self.temp / "delegation",
              root_public=root_pub)
        self.assertNotIn("store-catalog.txt", [f.name for f in (self.temp / "only3").iterdir()])

    def test_build_refuses_a_key_the_delegation_does_not_name(self):
        self.submit()
        root, root_pub, catalog_key = self.keys()
        other = key(self.temp / "other.pem")
        with self.assertRaisesRegex(ValueError, "not the key delegated"):
            build(self.temp / "catalog", self.temp / "out", "5", other, self.temp / "delegation", root_public=root_pub)
        stranger = public(key(self.temp / "stranger.pem"), self.temp / "stranger.pub")
        with self.assertRaisesRegex(ValueError, "not signed by the Store release key"):
            build(self.temp / "catalog", self.temp / "out", "5", catalog_key, self.temp / "delegation",
                  root_public=stranger)
        for days in (0, 400):
            with self.subTest(days=days), self.assertRaises(ValueError):
                build(self.temp / "catalog", self.temp / "out", "5", catalog_key, self.temp / "delegation",
                      valid_days=days, root_public=root_pub)

    def test_delegation_is_canonical(self):
        data = render_delegation(12, FP)
        self.assertEqual(data, f"entrynav2-store-catalog-key 1\ngeneration 12\nkey {FP}\n".encode())
        self.assertEqual(len(data), 111 + len("12"))
        self.assertEqual(parse_delegation(data), (12, FP))
        for bad in (data.replace(b"12", b"012"), data.replace(b"\n", b"\r\n"), data + b"x\n", data[:-1],
                    data.replace(FP.encode(), FP.lower().encode()), data.replace(b"key 1", b"key 2")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_delegation(bad)
        for generation in (0, "01", 10 ** 10):
            with self.subTest(generation=generation), self.assertRaises(ValueError):
                render_delegation(generation, FP)

    def test_format_three_carries_expiry_and_revocations(self):
        entries = [dict(id="reader", name="Reader", repository="storelab/reader", fingerprint=FP,
                        withdrawn=["1.0.0"])]
        revoked = ["C" * 64, "B" * 64]
        data = render(entries, 3, 3, 1_800_000_000, revoked)
        self.assertEqual(data.decode(), "entrynav2-store-catalog 3\nserial 3\nexpires 1800000000\n"
                         f"app reader {FP} storelab/reader Reader\nwithdraw reader 1.0.0\n"
                         f"revoke {'B' * 64}\nrevoke {'C' * 64}\n")
        self.assertEqual(parse(data, 3, full=True),
                         dict(format=3, serial=3, expires=1_800_000_000, entries=entries, revoked=sorted(revoked)))
        self.assertEqual(parse(render([], 4, 3, 1)), (4, []))
        with self.assertRaises(ValueError):
            render(entries, 3, 3)                         # format 3 needs expires
        with self.assertRaises(ValueError):
            render(entries, 3, 2, revoked=revoked)        # only format 3 revokes
        with self.assertRaises(ValueError):
            render(entries, 3, 3, 1, [FP])                # a pinned key cannot be revoked
        head, apps = data.split(b"app ", 1)
        for bad in (data.replace(b"expires 1800000000\n", b""),
                    data.replace(b"expires 1800000000", b"expires 01800000000"),
                    data.replace(b"\nrevoke " + b"B" * 64 + b"\nrevoke " + b"C" * 64,
                                 b"\nrevoke " + b"C" * 64 + b"\nrevoke " + b"B" * 64),
                    data + b"revoke " + b"C" * 64 + b"\n",
                    data + b"revoke " + FP.encode() + b"\n",
                    data.replace(b"withdraw reader 1.0.0\nrevoke " + b"B" * 64,
                                 b"revoke " + b"B" * 64 + b"\nwithdraw reader 1.0.0"),
                    data.replace(b"catalog 3", b"catalog 2"),
                    render(entries, 3, 2) + b"revoke " + b"B" * 64 + b"\n"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad)

    @unittest.skipUnless(shutil.which("awk"), "needs awk")
    def test_device_parser_matches_format_three(self):
        entries = [dict(id="reader", name="Reader", repository="storelab/reader", fingerprint=FP,
                        withdrawn=["1.0.0"])]
        good = render(entries, 3, 3, 1_800_000_000, ["B" * 64, "C" * 64])

        def accepted(data, want):
            result = subprocess.run(["awk", "-v", f"want={want}", device_catalog_check()], input=data,
                                    capture_output=True)
            return result.returncode == 0 and result.stdout == data

        self.assertTrue(accepted(good, "3"))
        self.assertTrue(accepted(render([], 1, 3, 1), "3"))
        # Format 3 is only accepted when asked for by name, since only the catalog key signs it.
        self.assertFalse(accepted(good, ""))
        self.assertFalse(accepted(good, "2"))
        for bad in (good.replace(b"expires 1800000000\n", b""),
                    good.replace(b"expires 1800000000", b"expires x"),
                    good.replace(b"expires 1800000000", b"expires 123456789012"),
                    good.replace(b"revoke " + b"B" * 64 + b"\nrevoke " + b"C" * 64,
                                 b"revoke " + b"C" * 64 + b"\nrevoke " + b"B" * 64),
                    good + b"revoke " + b"C" * 64 + b"\n",
                    good + b"revoke " + FP.encode() + b"\n",
                    good + b"revoke " + b"c" * 64 + b"\n",
                    good + b"revoke " + b"D" * 63 + b"\n",
                    good + b"withdraw reader 2.0.0\n",
                    good + b"app other " + FP.encode() + b" a/b Other\n",
                    render(entries, 3, 2) + b"revoke " + b"B" * 64 + b"\n"):
            with self.subTest(bad=bad):
                self.assertFalse(accepted(bad, "3") or accepted(bad, "2"))
                with self.assertRaises(ValueError):
                    parse(bad)

    def device(self, body, root_pub, state):
        """Run catalog_lib.sh on this host, with busybox replaced by the host tools."""
        bb = self.temp / "bb"
        bb.write_text('#!/bin/sh\nexec "$@"\n')
        bb.chmod(0o755)
        (self.temp / "tmp").mkdir(exist_ok=True)
        script = (f'bb={bb}; ssl=openssl; . {HERE / "catalog_lib.sh"}\n'
                  f'catalog_root={root_pub}; catalog_state={state}; saved_catalog={state}/catalog; '
                  f'catalog_tmp={self.temp / "tmp"}\n{body}\n')
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True).stdout.split()

    @unittest.skipUnless(shutil.which("awk"), "needs awk")
    def test_device_library_checks_saved_catalog(self):
        self.submit()
        (self.temp / "catalog/revoked.txt").write_text("# leaked 2026-12\n" + "B" * 64 + "\n")
        root, root_pub, catalog_key = self.keys()
        state = self.temp / "state"
        saved = state / "catalog"
        probe = ('if saved_catalog_valid; then echo valid $format $serial; '
                 f'catalog_revokes {"B" * 64} && echo revoked; catalog_revokes {FP} && echo pinned-revoked; '
                 'catalog_expired && echo expired; else echo invalid; fi')

        def publish(name, now, days=90, legacy=False, delegation="delegation", signer=catalog_key):
            build(self.temp / "catalog", self.temp / name, "5", signer, self.temp / delegation,
                  root if legacy else None, days, root_pub, now)
            return self.temp / name

        def save(out, version=3):
            shutil.rmtree(saved, ignore_errors=True)
            saved.mkdir(parents=True)
            for suffix in ("", ".sig"):
                shutil.copyfile(out / (CATALOGS[version] + suffix), saved / ("store-catalog.txt" + suffix))
            if version == 3:
                for name in ("catalog-key.pem", "catalog-key.txt", "catalog-key.txt.sig"):
                    shutil.copyfile(out / name, saved / name)

        import time
        fresh = publish("fresh", time.time(), legacy=True)
        save(fresh)
        self.assertEqual(self.device(probe, root_pub, state), ["valid", "3", "5", "revoked"])
        self.assertEqual(self.device(f"key_fingerprint {saved / 'catalog-key.pem'}", root_pub, state),
                         [fingerprint(saved / "catalog-key.pem")])
        save(publish("old", time.time() - 10 * 86400, days=1))
        self.assertEqual(self.device(probe, root_pub, state), ["valid", "3", "5", "revoked", "expired"])
        # A delegation of a lower generation than this head unit accepted does not count.
        save(fresh)
        state.joinpath("catalog-key-generation").write_text("2\n")
        self.assertEqual(self.device(probe, root_pub, state), ["invalid"])
        state.joinpath("catalog-key-generation").unlink()
        # Format 3 signed with the release key instead of the delegated key.
        shutil.copyfile(fresh / "store-catalog.txt.sig", saved / "store-catalog.txt.sig")
        self.assertEqual(self.device(probe, root_pub, state), ["invalid"])
        # A delegation the release key did not sign.
        save(fresh)
        delegate(key(self.temp / "rogue-root.pem"), catalog_key, 9, self.temp / "rogue")
        for name in ("catalog-key.txt", "catalog-key.txt.sig"):
            shutil.copyfile(self.temp / "rogue" / name, saved / name)
        self.assertEqual(self.device(probe, root_pub, state), ["invalid"])
        # A catalog key the delegation does not name.
        save(fresh)
        shutil.copyfile(public(key(self.temp / "k2.pem"), self.temp / "k2.pub"), saved / "catalog-key.pem")
        self.assertEqual(self.device(probe, root_pub, state), ["invalid"])
        # Format 2 counts only until format 3 was accepted.
        save(fresh, 2)
        self.assertEqual(self.device(probe, root_pub, state), ["valid", "2", "5"])
        state.joinpath("catalog-3-serial").write_text("5\n")
        self.assertEqual(self.device(probe, root_pub, state), ["invalid"])

    def test_revoked_keys_are_checked(self):
        self.submit()
        revoked = self.temp / "catalog/revoked.txt"
        revoked.write_text(f"# comment\n\n{'C' * 64}  # leaked\n{'B' * 64}\n")
        self.assertEqual(load_revoked(self.temp / "catalog"), ["B" * 64, "C" * 64])
        for text in ("b" * 64, "B" * 63, f"{'B' * 64}\n{'B' * 64}", FP):
            with self.subTest(text=text):
                revoked.write_text(text + "\n")
                with self.assertRaises(ValueError):
                    load(self.temp / "catalog")

    def test_permission_hints_point_at_undeclared_use(self):
        manifest = b"entrynav2-store-package 1\napp reader\npermissions network\n"
        files = {"bin/reader": b"#!/bin/sh\nwpa_cli scan\ncurl https://example.org\n",
                 "share/readme.txt": b"Data under /var/local/data/entry-store-apps/reader/ only\n",
                 "bin/bus": b"\x7fELF..\x00/dev/can0\x00ioctl\x00"}
        self.assertEqual(permission_hints(manifest, files),
                         [("bin/bus", "vehicle-bus", ["/dev/can", "can0"]), ("bin/reader", "wifi", ["wpa_cli"])])

    def test_audit_reads_the_published_payload(self):
        publisher = key(self.temp / "publisher.pem")
        payload = self.temp / "payload/bin"
        payload.mkdir(parents=True)
        (payload / "reader").write_text("#!/bin/sh\nwpa_cli status\n")
        channel = self.temp / "github/storelab/reader" / CHANNEL
        channel.parent.mkdir(parents=True)
        package("reader", "storelab/reader", "1.0.0", payload.parent, channel, publisher, name="Reader")
        entry = dict(id="reader", name="Reader", repository="storelab/reader",
                     fingerprint=fingerprint(channel / "store-source-key.pem"))
        base = (self.temp / "github").as_uri()
        self.assertEqual(audit(entry, base), [("bin/reader", "wifi", ["wpa_cli"])])
        (channel / "bin--reader").write_text("#!/bin/sh\nrm -rf /\n")
        with self.assertRaisesRegex(ValueError, "differs from the signed manifest"):
            audit(entry, base)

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
