"""Load the Store-signed app catalog in iDrive, add an app through its pinned key and install it.

Also covers format 3: the delegated catalog key, key rotation by generation, expiry and revoked keys."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import shutil
import tempfile
from types import SimpleNamespace

from app_package import package
from check_user_source import APP, DOWN, EXECUTABLE, PRESS, REPO, SOURCE, TITLE, UP, hmi, open_repositories, operation, verify
from check_wifi import prepare_wifi_test
from store_catalog import CATALOGS, CHANNEL, DELEGATION, DELEGATION_KEY, build, delegate, fingerprint

HERE = Path(__file__).resolve().parent
CATALOG_REPO = "storelab/catalog/main"
FEED = f"/export/{CATALOG_REPO}"
TOOL = 't=$(echo /run/entry-store-aa-tools.*); "$t/store-sources"'
NATIVE = 't=$(echo /run/entry-store-aa-tools.*); "$t/store-native-user"'
OFFER = f"/run/entry-store-app-offers/{APP}"
DATA = f"/var/local/data/entry-store-apps/{APP}"
TILES = f"/opt/entry-store-apps/{APP}/active/share/maps/de/tiles.bin"
SAVED = "/var/local/data/entry-store/catalog/store-catalog.txt"
SERIAL = "/var/local/data/entry-store/catalog-serial"
SERIAL_2 = "/var/local/data/entry-store/catalog-2-serial"
SERIAL_3 = "/var/local/data/entry-store/catalog-3-serial"
GENERATION = "/var/local/data/entry-store/catalog-key-generation"
DELEGATION_FILES = (DELEGATION, DELEGATION + ".sig", DELEGATION_KEY)


def key(path):
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                    "-out", path], check=True, stderr=subprocess.DEVNULL)
    return path


def serve(directory, target):
    """Store each asset as the raw HTTP response that openssl s_server -HTTP replays."""
    target.mkdir(parents=True)
    for asset in directory.iterdir():
        data = asset.read_bytes()
        (target / asset.name).write_bytes(f"HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)


def publish_app(work, seed, publisher, version, requires, target):
    """A schema 2 package with nested share/ assets and a minimum Store version."""
    payload = work / f"payload-{version}"
    (payload / "bin").mkdir(parents=True)
    (payload / "bin/reader").write_text(f"#!/bin/sh\necho {version}\n")
    (payload / "share/maps/de").mkdir(parents=True)
    (payload / "share/maps/de/tiles.bin").write_text(f"tiles {version}\n")
    assets = work / f"assets-{version}"
    package(APP, REPO, version, payload, assets, publisher, name=TITLE, requires=requires)
    (seed / "expected-key.pem").write_bytes((assets / "store-source-key.pem").read_bytes())
    serve(assets, seed / target)


def legacy(out):
    """Keep only format 1 and 2, as a catalog branch published before format 3 serves them."""
    for name in (CATALOGS[3], *DELEGATION_FILES):
        for path in (out / name, out / (name + ".sig")):
            path.unlink(missing_ok=True)
    return out


def catalogs(work, seed, store_key, pinned, other):
    submissions = work / "submissions"
    (submissions / "apps").mkdir(parents=True)
    store_pub = work / "store.pub"
    # The Store release key delegates catalog key 1, then rotates to catalog key 2.
    keys = {generation: key(work / f"catalog-key-{generation}.pem") for generation in (1, 2)}
    for generation, catalog_key in keys.items():
        delegate(store_key, catalog_key, generation, work / f"delegation-{generation}")

    def publish(name, serial, generation=1, legacy_key=None, **kwargs):
        build(submissions, work / name, serial, keys[generation], work / f"delegation-{generation}", legacy_key,
              root_public=store_pub, **kwargs)
        return work / name

    # The second entry pins the reader's key, but its repository signs with another one.
    reader = dict(id=APP, name="Sample reader", repository=REPO, fingerprint=pinned)
    for entry in (reader, dict(id="bad-key", name="Bad key app", repository="c/d", fingerprint=pinned)):
        (submissions / "apps" / f"{entry['id']}.json").write_text(json.dumps(entry))
    for serial, signer, name in (("5", store_key, "current"), ("4", store_key, "older"),
                                 ("6", key(work / "intruder.pem"), "forged")):
        serve(legacy(publish(name, serial, legacy_key=signer)), seed / "catalogs" / name)
    # A later catalog withdraws the installed 1.0.0.
    (submissions / "apps" / f"{APP}.json").write_text(json.dumps(dict(reader, withdrawn=["1.0.0"])))
    serve(legacy(publish("withdrawn", "7", legacy_key=store_key)), seed / "catalogs" / "withdrawn")
    # Format 3 with catalog key 1, then key 2 with a higher generation. Catalog key 1 no longer
    # counts afterwards, even for a newer serial.
    serve(publish("v3", "8"), seed / "catalogs" / "v3")
    serve(publish("v3-gen2", "9", 2), seed / "catalogs" / "v3-gen2")
    serve(publish("v3-gen1", "10", 1), seed / "catalogs" / "v3-gen1")
    # Signed with catalog key 1 but served with the delegation of key 2.
    forged = publish("v3-forged", "10", 1)
    for name in DELEGATION_FILES:
        shutil.copyfile(work / "delegation-2" / name, forged / name)
    serve(forged, seed / "catalogs" / "v3-forged")
    # Expired long ago on any head unit clock.
    serve(publish("v3-expired", "11", 2, now=1_000_000_000, valid_days=1), seed / "catalogs" / "v3-expired")
    # Both publisher keys leaked. Their apps leave the catalog and the keys are revoked.
    for entry in (submissions / "apps").iterdir():
        entry.unlink()
    (submissions / "revoked.txt").write_text(f"{pinned}\n{other}\n")
    serve(publish("v3-revoked", "12", 2), seed / "catalogs" / "v3-revoked")
    # The feed starts like a branch published before format 2, then gains the format 2 file.
    serve(work / "current", seed / CATALOG_REPO)
    for suffix in ("", ".sig"):
        (seed / CATALOG_REPO / (CATALOGS[2] + suffix)).unlink()
    for version, name in CATALOGS.items():
        source = work / ("v3" if version == 3 else "current") / name
        (seed / f"expected-catalog-{version}.txt").write_bytes(source.read_bytes())


def other_publisher(work, seed):
    payload = work / "bad-payload/bin"
    payload.mkdir(parents=True)
    (payload / "tool").write_text("#!/bin/sh\n")
    package("bad-key", "c/d", "1.0.0", payload.parent, work / "bad-assets", key(work / "other.pem"), name="Bad key app")
    serve(work / "bad-assets", seed / "c/d" / CHANNEL)
    return fingerprint(work / "bad-assets" / "store-source-key.pem")


def controls():
    refresh = f'{TOOL} catalog-refresh; r=$?; '
    # An empty catalog shows only Refresh catalog, which keeps the focus while the rows appear above it.
    # Rows are sorted by name: Bad key app, then Sample reader.
    return (hmi("repository operation=catalog-refresh result=0") + "#screenshot\n" +
            f'test "$(cat {SERIAL})" = 5 && test ! -e {SERIAL_2} && $BB cmp {SAVED} /export/expected-catalog-1.txt\n' +
            f"$BB cp /export/catalogs/current/{CATALOGS[2]}* {FEED}/ && {refresh}test $r = 0\n" +
            f'test "$(cat {SERIAL_2})" = 5 && $BB cmp {SAVED} /export/expected-catalog-2.txt\n' +
            UP * 6 + PRESS + hmi("catalog add=bad-key") + hmi("repository operation=catalog-add result=9") +
            "test ! -e /var/local/data/entry-store/sources/bad-key\n#screenshot\n" +
            DOWN + PRESS + hmi(f"catalog add={APP}") + hmi("repository operation=catalog-add result=0") +
            hmi("Sample reader action=0") +
            f'test "$(cat {SOURCE}/REPO)" = {REPO} && $BB cmp {SOURCE}/KEY.pem /export/expected-key.pem && '
            f'test "$(cat {SOURCE}/CHANNEL)" = {CHANNEL}\n' +
            # Not installed: Check for updates has the focus. Offered: Install comes first.
            PRESS + operation("check") + UP * 5 + PRESS + operation("install") +
            f'test "$({EXECUTABLE})" = 1.0.0 && test "$(cat {TILES})" = "tiles 1.0.0"\n' +
            f"$BB ls -ld {DATA} | $BB grep -q '^drwx------' && echo kept > {DATA}/settings\n#screenshot\n" +
            # Installed: Check for updates, Release notes, Description, Delete, Delete app data.
            UP * 6 + DOWN * 4 + PRESS + operation("purge") + f"test ! -e {DATA} && test -x {EXECUTABLE}\n" +
            f"$BB cp /export/future/* /export/{REPO}/{CHANNEL}/\n" +
            UP * 6 + PRESS + operation("check", 10) + f'test "$({EXECUTABLE})" = 1.0.0\n#screenshot\n' +
            refresh + "test $r = 0\n" +
            f"$BB cp /export/catalogs/older/* {FEED}/ && {refresh}test $r = 8\n" +
            f"$BB cp /export/catalogs/forged/* {FEED}/ && {refresh}test $r = 5\n" +
            # Once format 2 was accepted, a missing format 2 file does not fall back to format 1.
            f"$BB rm {FEED}/{CATALOGS[2]}* && $BB cp /export/catalogs/current/{CATALOGS[1]}* {FEED}/ && "
            f"{refresh}test $r = 4\n" +
            f'test "$(cat {SERIAL})" = 5 && test "$(cat {SERIAL_2})" = 5 && '
            f"$BB cmp {SAVED} /export/expected-catalog-2.txt\n" +
            f"{TOOL} catalog-add {APP}; test $? = 7\n" +
            # Check for updates reads the newer catalog by itself. It neither offers nor installs 1.0.0.
            f"$BB cp /export/catalogs/withdrawn/* {FEED}/ && $BB cp /export/app-1.0.0/* /export/{REPO}/{CHANNEL}/\n" +
            UP * 6 + PRESS + operation("check", 11) + f'test "$(cat {SERIAL_2})" = 7 && test ! -e {OFFER}/VERSION\n#screenshot\n' +
            f"{NATIVE} install {APP} {REPO} 1.0.0; test $? = 11\n" + f'test "$({EXECUTABLE})" = 1.0.0\n' +
            # Nothing newer is available, so the app screen points to the kept previous version.
            f"$BB cp /export/app-0.9.0/* /export/{REPO}/{CHANNEL}/\n" +
            UP * 6 + PRESS + operation("check", 12) + "#screenshot\n" +
            format_three())


def format_three():
    refresh = f'{TOOL} catalog-refresh; r=$?; '
    feed = lambda name: f"$BB cp /export/catalogs/{name}/* {FEED}/ && "
    return (
        # Format 3 is preferred once served, with the catalog key that the release key delegates.
        feed("v3") + f"{refresh}test $r = 0\n" +
        f'test "$(cat {SERIAL_3})" = 8 && test "$(cat {GENERATION})" = 1 && '
        f"$BB cmp {SAVED} /export/expected-catalog-3.txt\n" +
        # Without the format 3 file there is no fallback to format 2.
        f"$BB rm {FEED}/{CATALOGS[3]} && {refresh}test $r = 4 && $BB cmp {SAVED} /export/expected-catalog-3.txt\n" +
        # A higher key generation rotates the catalog key. The older key is refused afterwards.
        feed("v3-gen2") + f'{refresh}test $r = 0 && test "$(cat {GENERATION})" = 2\n' +
        feed("v3-gen1") + f'{refresh}test $r = 8 && test "$(cat {SERIAL_3})" = 9\n' +
        feed("v3-forged") + f'{refresh}test $r = 5 && test "$(cat {SERIAL_3})" = 9\n' +
        # Past its expiry the catalog vouches for no update of a listed app and no new key.
        feed("v3-expired") +
        UP * 6 + PRESS + operation("check", 14) + f'test "$(cat {SERIAL_3})" = 11 && test ! -e {OFFER}/VERSION\n#screenshot\n' +
        f"{TOOL} catalog-add bad-key; test $? = 11\n" +
        # A revoked publisher key blocks checks and installs, for listed and unlisted apps alike,
        # and a repository signed with a revoked key cannot be added by hand.
        feed("v3-revoked") +
        UP * 6 + PRESS + operation("check", 13) + f'test "$(cat {SERIAL_3})" = 12 && test ! -e {OFFER}/VERSION\n#screenshot\n' +
        f"{NATIVE} install {APP} {REPO} 1.0.0; test $? = 13\n" +
        f"{TOOL} discover c/d; test $? = 10 && test ! -e /run/entry-store-source-preview\n" +
        # Removal stays possible.
        f"{NATIVE} delete {APP} {REPO}; test $? = 0 && test ! -e {EXECUTABLE}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path[:0] = [str(emulator), str(emulator / "android_auto"), str(emulator / "android_auto/tests")]
    import product_vm
    output = args.output.resolve()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        work = Path(temp)
        store_key = key(work / "store.pem")
        subprocess.run(["openssl", "pkey", "-in", store_key, "-pubout", "-out", work / "store.pub"], check=True)
        image = work / "image.ext4"
        subprocess.run([sys.executable, HERE / "build_image.py", image, "--emulator", emulator,
                        "--store-public-key", work / "store.pub",
                        "--catalog-url", f"https://raw.githubusercontent.com/{CATALOG_REPO}"], check=True)
        seed = prepare_wifi_test(work, emulator, hosts=("raw.githubusercontent.com",))
        publisher = key(work / "publisher.pem")
        publish_app(work, seed, publisher, "1.0.0", "0.1.0", f"{REPO}/{CHANNEL}")
        serve(work / "assets-1.0.0", seed / "app-1.0.0")
        publish_app(work, seed, publisher, "1.1.0", "9.0.0", "future")
        publish_app(work, seed, publisher, "0.9.0", "0.1.0", "app-0.9.0")
        other = other_publisher(work, seed)
        catalogs(work, seed, store_key, fingerprint(seed / "expected-key.pem"), other)
        script = output / "controls.cmds"
        script.write_text(open_repositories(emulator, 2, "catalog opened") + controls())
        product_vm.run(SimpleNamespace(commands=script, probe=False, width=1280, height=480, display="none"),
                       run_dir=output, seed_dir=seed, persistent_image=image)
        verify(output, script)
    print("PASS: signed catalog refresh, format 1 fallback and format 2 preference, pinned-key enrollment, mismatch rejection, share/ install, app data purge, "
          "Store version requirement, rollback and forgery checks, withdrawn releases, format 3 with delegated key, "
          "key rotation, expiry and revoked publisher keys")


if __name__ == "__main__":
    main()
