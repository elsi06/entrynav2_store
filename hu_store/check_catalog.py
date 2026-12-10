"""Load the Store-signed app catalog in iDrive, add an app through its pinned key and install it."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from app_package import package
from check_user_source import APP, DOWN, EXECUTABLE, PRESS, REPO, SOURCE, TITLE, UP, hmi, open_repositories, operation, verify
from check_wifi import prepare_wifi_test
from store_catalog import CATALOGS, CHANNEL, build, fingerprint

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


def catalogs(work, seed, store_key, pinned):
    submissions = work / "submissions"
    (submissions / "apps").mkdir(parents=True)
    # The second entry pins the reader's key, but its repository signs with another one.
    reader = dict(id=APP, name="Sample reader", repository=REPO, fingerprint=pinned)
    for entry in (reader, dict(id="bad-key", name="Bad key app", repository="c/d", fingerprint=pinned)):
        (submissions / "apps" / f"{entry['id']}.json").write_text(json.dumps(entry))
    for serial, signer, name in (("5", store_key, "current"), ("4", store_key, "older"),
                                 ("6", key(work / "intruder.pem"), "forged")):
        build(submissions, work / name, serial, signer)
        serve(work / name, seed / "catalogs" / name)
    # A later catalog withdraws the installed 1.0.0.
    (submissions / "apps" / f"{APP}.json").write_text(json.dumps(dict(reader, withdrawn=["1.0.0"])))
    build(submissions, work / "withdrawn", "7", store_key)
    serve(work / "withdrawn", seed / "catalogs" / "withdrawn")
    # The feed starts like a branch published before format 2, then gains the format 2 file.
    serve(work / "current", seed / CATALOG_REPO)
    for suffix in ("", ".sig"):
        (seed / CATALOG_REPO / (CATALOGS[2] + suffix)).unlink()
    for version, name in CATALOGS.items():
        (seed / f"expected-catalog-{version}.txt").write_bytes((work / "current" / name).read_bytes())


def other_publisher(work, seed):
    payload = work / "bad-payload/bin"
    payload.mkdir(parents=True)
    (payload / "tool").write_text("#!/bin/sh\n")
    package("bad-key", "c/d", "1.0.0", payload.parent, work / "bad-assets", key(work / "other.pem"), name="Bad key app")
    serve(work / "bad-assets", seed / "c/d" / CHANNEL)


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
            UP * 6 + PRESS + operation("check", 12) + "#screenshot\n")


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
        catalogs(work, seed, store_key, fingerprint(seed / "expected-key.pem"))
        other_publisher(work, seed)
        script = output / "controls.cmds"
        script.write_text(open_repositories(emulator, 2, "catalog opened") + controls())
        product_vm.run(SimpleNamespace(commands=script, probe=False, width=1280, height=480, display="none"),
                       run_dir=output, seed_dir=seed, persistent_image=image)
        verify(output, script)
    print("PASS: signed catalog refresh, format 1 fallback and format 2 preference, pinned-key enrollment, mismatch rejection, share/ install, app data purge, "
          "Store version requirement, rollback and forgery checks, withdrawn releases")


if __name__ == "__main__":
    main()
