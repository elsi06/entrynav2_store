"""Build one signed plugin containing the catalog, adapters and runtime installer."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

from app_package import DISPLAY_NAME, validate_source

HERE = Path(__file__).resolve().parent


def load(path):
    if not path:
        return []
    entries = json.loads(path.read_text())
    if not isinstance(entries, list) or len(entries) > 64:
        raise ValueError("Expected a catalog list of up to 64 apps")
    seen = set()
    repositories = {"jiraiya43/entrynav2-android-auto"}
    for entry in entries:
        if set(entry) != {"id", "name", "repository", "public_key"}:
            raise ValueError("Each catalog app needs id, name, repository and public_key")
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


def build(directory, compiler, catalog):
    helpers = directory / "app-tools"
    helpers.mkdir()
    for name, sources in {
        "aa-fetch": [HERE / "store_online.c", "-lresolv"],
        "aa-upstream": [HERE / "aa_upstream.c", HERE / "vendor/cJSON.c", "-lm"],
        "aa-unpack": [HERE / "aa_install.c"],
        "store-install": [HERE / "store_install.c"],
    }.items():
        subprocess.run([*compiler, *sources, "-o", helpers / name], check=True)
    reserved = {"android-auto", "entryaad", "miniextensions"} | {entry["id"] for entry in catalog}
    (helpers / "reserved-ids").write_text("\n".join(sorted(reserved)) + "\n", encoding="ascii")
    repositories = {"jiraiya43/entrynav2-android-auto"} | {entry["repository"].lower() for entry in catalog}
    (helpers / "reserved-repos").write_text("\n".join(sorted(repositories)) + "\n", encoding="ascii")
    for name, source in [("aa-install", "aa_install.sh"), ("store-native", "store_native.sh"),
                         ("store-native-user", "store_native.sh"), ("store-sources", "store_sources.sh"),
                         ("aa-release-key.pem", "aa-release-key.pem")]:
        shutil.copyfile(HERE / source, helpers / name)
    for entry in catalog:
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
    with (directory / "app_entries.inc").open("w") as out:
        for entry in catalog:
            out.write('{"%s","%s","%s"},\n' % (entry["id"],entry["name"],entry["repository"]))
    with (directory / "app_open.inc").open("w") as out:
        for i in range(len(catalog)):
            out.write(f"addAction(app,{4000+i},openApp<{i+1}>);\n")
