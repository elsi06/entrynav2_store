"""Build one signed plugin containing the catalog, adapters and runtime installer."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

from app_package import DISPLAY_NAME, validate_source
from store_release import readable_text

HERE = Path(__file__).resolve().parent


def load(path):
    if not path:
        return []
    entries = json.loads(path.read_text())
    if not isinstance(entries, list) or len(entries) > 64:
        raise ValueError("Expected a catalog list of up to 64 apps")
    seen = set()
    repositories = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {"description", "channel"} != {"id", "name", "repository", "public_key"}:
            raise ValueError("Each catalog app needs id, name, repository and public_key")
        if entry.get("channel", "latest") not in ("latest", "entrynav2-store-v1"):
            raise ValueError("Unknown catalog release channel")
        if entry["id"] == "android-auto" and entry.get("channel") != "entrynav2-store-v1":
            raise ValueError("Native Android Auto requires the Store publication channel")
        if entry["id"] != "android-auto" and entry["repository"].lower() == "jiraiya43/entrynav2-android-auto":
            raise ValueError("Android Auto repository is reserved")
        if "description" in entry:
            if not isinstance(entry["description"], str):
                raise ValueError("Catalog description must be text")
            entry["description"] = readable_text(entry["description"].encode("utf-8"), "Catalog description")
        validate_source(entry["id"], entry["repository"])
        if entry["id"] in seen or not re.fullmatch(DISPLAY_NAME, entry["name"]):
            raise ValueError("Duplicate ID or invalid display name")
        repository = entry["repository"].lower()
        if repository in repositories:
            raise ValueError("Each catalog app must have its own repository")
        repositories.add(repository)
        seen.add(entry["id"])
        entry["public_key"] = path.parent / entry["public_key"]
    return entries


CATALOG_URL = "https://raw.githubusercontent.com/elsi06/entrynav2_store/store-catalog"


def catalog_url(value):
    if not re.fullmatch(r"https://raw\.githubusercontent\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
        raise ValueError("Expected https://raw.githubusercontent.com/<owner>/<repository>/<branch>")
    return value


BOOTSTRAP = ("store-fetch", "store-switch", "store-update.sh", "lease.sh", "wifi.sh", "access.sh",
             "store-network.sh", "store-online")


def build(directory, compiler, catalog, url=CATALOG_URL, bootstrap=None):
    helpers = directory / "app-tools"
    helpers.mkdir()
    if bootstrap:
        # The bootstrap outside the slots, refreshed by store-bootstrap.sh once this plugin passed its trial.
        for name in BOOTSTRAP:
            shutil.copyfile(bootstrap / name, helpers / f"boot-{name}")
        shutil.copyfile(HERE / "bootstrap-generation", helpers / "boot-generation")
        shutil.copyfile(HERE / "store-bootstrap.sh", helpers / "store-bootstrap.sh")
    # Shipped inside the signed plugin, so a Store update can move the runtime catalog.
    (helpers / "catalog-url").write_text(catalog_url(url) + "\n", encoding="ascii")
    aa = next((entry for entry in catalog if entry["id"] == "android-auto"), None)
    aa_flags = [f'-DAA_NATIVE_SOURCE="{aa["repository"]}"'] if aa else []
    for name, sources in {
        "aa-fetch": [HERE / "store_online.c", "-lresolv"],
        "aa-upstream": [HERE / "aa_upstream.c", HERE / "vendor/cJSON.c", "-lm"],
        "aa-unpack": [HERE / "aa_install.c"],
        "store-install": [*aa_flags, "-DSTORE_AA_WRITE_WINDOW", HERE / "store_install.c",
                          HERE / "aa_write_window.c"],
        "store-description-text": [HERE / "description_text.c"],
    }.items():
        subprocess.run([*compiler, *sources, "-o", helpers / name], check=True)
    for name in ("wifi.sh", "lease.sh"):
        shutil.copyfile(HERE.parent / "tools/mini_extensions" / name, helpers / name)
    shutil.copyfile(HERE / "store-network.sh", helpers / "store-network.sh")
    shutil.copyfile(HERE / "access.sh", helpers / "access.sh")
    reserved = {"android-auto", "entryaad", "miniextensions"} | {entry["id"] for entry in catalog}
    (helpers / "reserved-ids").write_text("\n".join(sorted(reserved)) + "\n", encoding="ascii")
    repositories = {"jiraiya43/entrynav2-android-auto"} | {entry["repository"].lower() for entry in catalog}
    (helpers / "reserved-repos").write_text("\n".join(sorted(repositories)) + "\n", encoding="ascii")
    for name, source in [("aa-install", "aa_install.sh"), ("store-native", "store_native.sh"),
                         ("store-native-user", "store_native.sh"), ("store-sources", "store_sources.sh"),
                         ("catalog-lib.sh", "catalog_lib.sh"),
                         ("aa-release-key.pem", "aa-release-key.pem")]:
        shutil.copyfile(HERE / source, helpers / name)
    (helpers / "description-android-auto.txt").write_text(
        "Use Android Auto on the iDrive display to access navigation, music, and other compatible "
        "apps from your Android phone.", encoding="utf-8")
    for entry in catalog:
        if entry.get("channel") == "entrynav2-store-v1":
            (helpers / f"channel-{entry['id']}").write_text("entrynav2-store-v1\n", encoding="ascii")
        if "description" in entry:
            (helpers / f"description-{entry['id']}.txt").write_bytes(entry["description"])
        subprocess.run(["openssl", "rsa", "-pubin", "-in", entry["public_key"], "-pubout",
                        "-out", helpers / f"native-key-{entry['id']}.pem"], check=True)

    # Beta 1 verifies a fixed list of Store assets. Embed runtime tools in its
    # signed plugin so a normal Store update also delivers the new installer.
    table = []
    digest = hashlib.sha256()
    with (directory / "app_payload.inc").open("w") as out:
        for i, f in enumerate(sorted(helpers.iterdir())):
            data = f.read_bytes()
            digest.update(f.name.encode() + b"\0" + hashlib.sha256(data).digest())
            out.write(f"static const unsigned char blob{i}[] = {{\n")
            for offset in range(0, len(data), 32):
                out.write(",".join(map(str, data[offset:offset + 32])) + ",\n")
            out.write("};\n")
            table.append(f'{{"{f.name}",blob{i},sizeof(blob{i}),0{400 if f.suffix == ".pem" else 700}}}')
        out.write("static const Blob blobs[] = {" + ",".join(table) + "};\n")
        out.write(f'static const char destination[] = "/run/entry-store-aa-tools.{digest.hexdigest()}";\n')
    ordinary = [entry for entry in catalog if entry["id"] != "android-auto"]
    with (directory / "app_entries.inc").open("w") as out:
        source = aa["repository"] if aa else "Jiraiya43/EntryNav2-Android-Auto"
        out.write('{"android-auto","Android Auto","%s",%s},\n' % (source, "false" if aa else "true"))
        for entry in ordinary:
            out.write('{"%s","%s","%s",false},\n' % (entry["id"],entry["name"],entry["repository"]))
    with (directory / "app_open.inc").open("w") as out:
        for i in range(len(ordinary)):
            out.write(f"addAction(app,{4000+i},openApp<{i+1}>);\n")
