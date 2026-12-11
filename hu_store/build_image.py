"""Build the Apps menu into a new APFS clone of the EntryEvo emulator disk."""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

import app_catalog
import repository_layout
from store_release import version_number
from store_update_layout import extend

HERE = Path(__file__).resolve().parent
NAME = "MiniExtensions"
GUEST = "/opt/hmi/data/ro/Plugins/" + NAME
STORE = "/opt/entry-store"
HMI = "/opt/hmi/bin/HmiMain3D"
ORIGINAL_HMI = "/opt/hmi/bin/store-original/HmiMain3D"


def store_layout(package, actions, catalog, repository_actions):
    """Combine the offline Wi-Fi settings and Android Auto manager."""
    xml = package / f"{NAME}.xml"
    tree = ET.parse(xml)
    app = tree.find("pluginApp")
    app.attrib.pop("entryButtonFocusID", None)
    app.attrib.update(insertStateID="20", insertAfterFocusID="2270", text="Apps")
    home = app.find('./hmiStates/hmiState[@id="10"]')
    home.set("text", "Apps")
    wifi = app.find('./hmiStates/hmiState[@id="11"]/components')
    wifi.insert(list(wifi).index(wifi.find('button[@model="540"]')),
                ET.Element("button", id="2901", model="811", action="806"))
    ET.SubElement(app.find("actions"), "raAction", id="806")
    ET.SubElement(ET.SubElement(app.find("models"), "textIdModel", id="811", textId="811"), "synonyms")
    home_controls = home.find("components")
    ET.SubElement(home_controls, "button", id="2910", model="912", action="900")
    models = app.find("models")
    # Names and versions are data. Rows with fixed text take a text ID from the menu, which the HMI
    # shows in the iDrive language (store_texts.py); 938 is empty until then. 929 restores.
    for mid in (911, 926, 930):
        ET.SubElement(models, "raDataModel", id=str(mid))
    for mid, tid in ((910, 938), (927, 938), (929, 20006), *((mid, 938) for mid in range(931, 938))):
        ET.SubElement(ET.SubElement(models, "textIdModel", id=str(mid), textId=str(tid)), "synonyms")
    labels = {915: "Android Auto", 916: "Check for updates", 917: "Release notes",
              918: "Install", 919: "Update", 920: "Delete", 924: "Description", 928: "No description available",
              939: "Cancel", 981: "Delete app data"}
    for mid, tid in ((912, 915), (913, 916), (914, 917), (921, 918), (922, 919), (923, 920), (925, 924), (938, 939),
                     (980, 981)):
        ET.SubElement(ET.SubElement(models, "textIdModel", id=str(mid), textId=str(tid)), "synonyms")
    for i, entry in enumerate(e for e in catalog if e["id"] != "android-auto"):
        mid = 4200 + i
        labels[mid] = entry["name"]
        ET.SubElement(ET.SubElement(models, "textIdModel", id=str(mid), textId=str(mid)), "synonyms")
        ET.SubElement(app.find("actions"), "raAction", id=str(4000+i))
        ET.SubElement(home_controls, "button", id=str(4400+i), model=str(mid), action=str(4000+i))
    ET.SubElement(app.find("events"), "focusEvent", id="6900", target="90")
    # Opening the app screen focuses its main action, not the control used last (aa_menu.cpp).
    for event, component in ((6902, 2914), (6903, 2915), (6904, 2916)):
        ET.SubElement(app.find("events"), "focusEvent", id=str(event), target=str(component))
    panel = ET.SubElement(app.find("hmiStates"), "hmiState", id="90", text="App", textModel="926")
    controls = ET.SubElement(panel, "components")
    for i, mid in enumerate((910, 911, 927)):
        ET.SubElement(controls, "label", id=str(2911+i), model=str(mid))
    # 910 and up are model IDs, so the review's Cancel action is 915.
    for action in (*range(900, 910), 915):
        ET.SubElement(app.find("actions"), "raAction", id=str(action))
    # The menu shows only the controls that apply to the app's state (aa_menu.cpp redraw): the
    # main action first, then information, then restoring and removing. Component IDs follow
    # this order. Model 929 restores the version kept for a rollback.
    for i, (mid, action) in enumerate(((921, 901), (922, 902), (913, 905), (914, 904), (925, 906),
                                       (929, 908), (923, 903), (980, 907))):
        ET.SubElement(controls, "button", id=str(2914+i), model=str(mid), action=str(action))
    # Permission review before an install, or before an update that adds permissions. One state per
    # count of listed permissions keeps the buttons right below the list. Model 930 is the title (the
    # app's name), 931 the heading, 932-936 one permission each and 937 the confirming button. State
    # 3100+n shows n rows; event 3110+n opens it and 3120+n moves the focus to its Cancel button, which
    # comes first, so installing takes a deliberate turn even when the HMI remembers the last focused
    # button.
    for rows in range(1, 6):
        ET.SubElement(app.find("events"), "focusEvent", id=str(3110+rows), target=str(3100+rows))
        review = ET.SubElement(app.find("hmiStates"), "hmiState", id=str(3100+rows), text="Permissions",
                               textModel="930")
        review_controls = ET.SubElement(review, "components")
        base = 3130 + 10*rows
        for i, mid in enumerate(range(931, 932 + rows)):
            ET.SubElement(review_controls, "label", id=str(base+i), model=str(mid))
        ET.SubElement(review_controls, "button", id=str(base+7), model="938", action="915")
        ET.SubElement(review_controls, "button", id=str(base+8), model="937", action="909")
        ET.SubElement(app.find("events"), "focusEvent", id=str(3120+rows), target=str(base+7))
    ids = [element.attrib["id"] for element in app.iter() if "id" in element.attrib]
    if len(ids) != len(set(ids)):
        raise ValueError("Overlapping RHMI object IDs")
    tree.write(xml, encoding="utf-8", xml_declaration=True)
    texts = package / f"{NAME}_ALL_Texts.zip"
    with zipfile.ZipFile(texts) as catalog:
        locales = {name: catalog.read(name).decode().splitlines() for name in catalog.namelist()}
    with zipfile.ZipFile(texts, "w") as catalog:
        for locale, lines in locales.items():
            lines = ["3=Apps" if line.startswith("3=") else line for line in lines]
            lines.extend(f"{i}={label}" for i, label in labels.items())
            lines.append("811=Check internet")
            catalog.writestr(locale, "\n".join(lines) + "\n")
    # The include is compiled inside the WLAN plugin's action registration.
    with actions.open("a") as stream:
        stream.write("    addAction(app, 806, action<806>);\n    ::registerAndroidAuto(app);\n")
    extend(package, actions)
    repository_layout.extend(package, repository_actions)
    order_home(xml)


def order_home(xml):
    """Sort the Apps menu: Wi-Fi, installed and catalog apps, ways to find more apps, then settings."""
    tree = ET.parse(xml)
    home = tree.find('./pluginApp/hmiStates/hmiState[@id="10"]/components')
    buttons = list(home)
    def take(model):
        found = [button for button in buttons if button.get("model") == model]
        assert len(found) == 1, model
        buttons.remove(found[0])
        return found[0]
    store_settings, catalog, repositories = take("940"), take("12010"), take("12000")
    for child in list(home):
        home.remove(child)
    for child in (*buttons, catalog, repositories, store_settings):
        home.append(child)
    tree.write(xml, encoding="utf-8", xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    parser.add_argument("--base", type=Path)
    parser.add_argument("--android-auto-cache", type=Path, help=argparse.SUPPRESS)  # Accepted by older build scripts.
    parser.add_argument("--app-catalog", type=Path, help="JSON list of native app IDs, names, repositories and public key paths")
    parser.add_argument("--catalog-url", default=app_catalog.CATALOG_URL, type=app_catalog.catalog_url,
                        help="raw GitHub branch serving the Store-signed runtime app catalog")
    parser.add_argument("--store-public-key", type=Path, default=HERE / "store-release-key.pem",
                        help="public RSA release key in PEM format (defaults to the bundled publisher key)")
    parser.add_argument("--store-version", default="0.3.0", type=version_number)
    parser.add_argument("--store-release-url", default="https://raw.githubusercontent.com/elsi06/entrynav2_store/beta-channel",
                        help="GitHub beta-channel or latest release asset base URL, or file:///export/... for emulator tests")
    parser.add_argument("--export-store-plugin", type=Path, help="new directory for signing the built plugin")
    parser.add_argument("--ca-bundle", type=Path, default=Path("/etc/ssl/cert.pem"),
                        help="PEM trust anchors for the store HTTPS check")
    args = parser.parse_args()
    lab_feed = bool(re.fullmatch(r"file:///export/[a-zA-Z0-9_-]+", args.store_release_url))
    repo_path = r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+"
    release_feed = re.fullmatch(rf"https://github\.com/{repo_path}/releases/latest/download", args.store_release_url)
    beta_feed = re.fullmatch(rf"https://raw\.githubusercontent\.com/{repo_path}/beta-channel", args.store_release_url)
    if not (lab_feed or release_feed or beta_feed):
        parser.error("Expected a GitHub beta-channel, latest release URL or emulator fixture under file:///export/")
    if args.export_store_plugin and args.export_store_plugin.exists():
        parser.error("Choose a new plugin export directory")
    emulator = args.emulator.resolve()
    sys.path.insert(0, str(emulator))
    import product_vm
    image = args.output.resolve()
    base = args.base or emulator / "build/hu-product.ext4"
    if image.exists():
        parser.error(f"Choose a new image path, {image} already exists")
    image.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=image.parent) as directory:
        tmp = Path(directory)
        sys.path.insert(0, str(HERE.parent))
        from tools.mini_extensions import build as wifi_builder
        kit = tmp / "kit"
        sys.path.insert(0, str(emulator / "android_auto"))
        from build import arm_compiler
        catalog = app_catalog.load(args.app_catalog)
        # The stable bootstrap, built once for the image and for the plugin, which carries it
        # so a Store update can bring older installations up to date.
        boot = tmp / "bootstrap"
        boot.mkdir()
        fetch_flags = ["-DSTORE_LAB_FILES=1"] if lab_feed else []
        subprocess.run([*arm_compiler(), *fetch_flags, HERE / "store_online.c", "-lresolv",
                        "-o", boot / "store-fetch"], check=True)
        subprocess.run([*arm_compiler(), HERE / "store_switch.c", "-o", boot / "store-switch"], check=True)
        subprocess.run([*arm_compiler(), HERE / "store_online.c", "-lresolv", "-o", boot / "store-online"], check=True)
        shutil.copyfile(HERE / "store-update.sh", boot / "store-update.sh")
        for name in ("wifi.sh", "lease.sh"):
            shutil.copyfile(HERE.parent / "tools/mini_extensions" / name, boot / name)
        for name in ("store-network.sh", "access.sh"):
            shutil.copyfile(HERE / name, boot / name)
        app_catalog.build(tmp, arm_compiler(), catalog, args.catalog_url, bootstrap=boot)
        sources = ["-DSTORE_EMBEDDED_WIFI", "-include", str(HERE / "aa_menu.hpp"), "-include", str(HERE / "store_update_menu.hpp"),
                   "-I", tmp, HERE / "aa_menu.cpp", HERE / "repository_menu.cpp", HERE / "store_update_menu.cpp", HERE / "release_notes.cpp", HERE / "app_payload.cpp"]
        wifi_builder.build(emulator, kit, extend_layout=lambda pkg, actions: store_layout(pkg, actions, catalog, tmp / "repository_actions.inc"), extra_sources=sources)
        with (kit / NAME / "NOTICE").open("a") as notice:
            notice.write("\ncJSON v1.7.19\n" + (HERE / "vendor/LICENSE-cJSON").read_text())
        # Existing vehicle updaters accept a fixed set of signed slot files.
        with (kit / NAME / "NOTICE").open("ab") as notice:
            for name in ("LICENSE", "DISCLAIMER.md"):
                notice.write(f"\nEntryNav2 Store — {name}\n\n".encode("utf-8"))
                notice.write((HERE.parent / name).read_bytes())
        helpers = kit / "mini-extensions"
        ca = args.ca_bundle.read_bytes()
        if b"-----BEGIN CERTIFICATE-----" not in ca or b"PRIVATE KEY" in ca:
            raise ValueError("Expected a public CA certificate bundle")
        (helpers / "store-ca.pem").write_bytes(ca)
        for name in ("store-network.sh", "access.sh", "store-online"):
            shutil.copy(boot / name, helpers / name)  # keeps the executable mode for debugfs
        for name in ("wifi.sh", "lease.sh"):
            if (helpers / name).read_bytes() != (boot / name).read_bytes():
                raise RuntimeError(f"Plugin build changed {name}; the bootstrap copy would differ")
        store = tmp / "entry-store"
        slot = store / "slots/A"
        slot.parent.mkdir(parents=True)
        (kit / NAME).rename(slot)
        (slot / "VERSION").write_text(args.store_version + "\n", encoding="ascii")
        for name in ("store-update.sh", "store-fetch", "store-switch"):
            shutil.copy(boot / name, store / name)
        shutil.copyfile(HERE / "bootstrap-generation", store / "bootstrap-generation")
        subprocess.run(["openssl", "rsa", "-pubin", "-in", args.store_public_key,
                        "-pubout", "-out", store / "release.pem"], check=True)
        (store / "release-url").write_text(args.store_release_url + "\n", encoding="ascii")
        hmi_wrapper = tmp / "hmi-wrapper"
        hmi_wrapper.write_text('#!/bin/sh\nexec /opt/entry-store/store-update.sh boot "$@"\n')
        destinations = {STORE: store, "/opt/mini-extensions": helpers}
        # The ARM64 QEMU kernel can run the existing simulated station userspace.
        # Prefer the OEM pair on a full image. This fallback is emulator-only.
        sys.path.insert(0, str(emulator / "android_auto/tests"))
        from wlan_station import stage
        peer_seed = tmp / "station"
        peer_seed.mkdir()
        cache = tmp / "station-packages"
        cache.mkdir()
        for src in (emulator / "build/android-auto/station-packages").glob("*"):
            if src.is_file():
                (cache / src.name).symlink_to(src)
        stage(tmp, peer_seed)
        peer = peer_seed / "peer"
        wrappers = helpers / "emulator-bin"
        wrappers.mkdir()
        for name in ("wpa_cli", "wpa_supplicant"):
            script = wrappers / name
            script.write_text('#!/bin/sh\np=/opt/mini-extensions/peer\nexec "$p/lib/ld-musl-aarch64.so.1" '
                              f'--library-path "$p/lib:$p/usr/lib" "$p/sbin/{name}" "$@"\n')
            script.chmod(0o755)
        shutil.copytree(peer, helpers / "peer")
        clone = tmp / "emulator.ext4"
        subprocess.run(["cp", "-c", base, clone], check=True)
        # A QEMU disk can retain a pending ext4 journal even after a clean lab shutdown.
        # Replay it on the private clone before editing, or boot may undo the new directory.
        result = subprocess.run([product_vm.E2 / "e2fsck", "-p", clone], capture_output=True, text=True)
        if result.returncode not in (0, 1):
            raise RuntimeError(result.stdout + result.stderr)
        debugfs = product_vm.E2 / "debugfs"
        quote = product_vm.quote
        commands = []
        parent = "/opt/hmi/data/ro/Plugins"
        probe = subprocess.run([debugfs, "-R", f"stat {parent}", clone], capture_output=True, text=True, check=True)
        if "File not found" in probe.stderr:
            commands.append(f"mkdir {parent}")
        hmi_stat = subprocess.check_output([debugfs, "-R", f"stat {HMI}", clone], text=True)
        links = int(re.search(r"^Links: (\d+)", hmi_stat, re.M)[1])
        inode = re.search(r"^Inode: (\d+)", hmi_stat)[1]
        # debugfs ln leaves the inode link count unchanged. Preserve the original
        # inode and its mode, ownership and xattrs while moving its directory entry.
        commands.extend(["mkdir /opt/hmi/bin/store-original", f"ln {HMI} {ORIGINAL_HMI}", f"set_inode_field {HMI} links_count {links + 1}",
                         f"rm {HMI}", f"write {quote(str(hmi_wrapper))} {HMI}", f"set_inode_field {HMI} mode 0100755"])
        files = {HMI: hmi_wrapper}
        for directory, source in destinations.items():
            commands.append(f"mkdir {directory}")
            for src in sorted(source.rglob("*")):
                target = f"{directory}/{src.relative_to(source)}"
                if src.is_dir():
                    commands.append(f"mkdir {target}")
                    continue
                files[target] = src
                commands.append(f"write {quote(str(src))} {target}")
                if src.suffix == ".sh" or src.name in ("store-fetch", "store-switch"):
                    commands.append(f"set_inode_field {target} mode 0100755")
        commands.extend([f"symlink {STORE}/current slots/A", f"symlink {GUEST} {STORE}/current"])
        # debugfs can report a failed command with a successful process exit.
        result = subprocess.run([debugfs, "-w", "-f", "-", clone], input="\n".join(commands) + "\n",
                                text=True, capture_output=True, check=True)
        errors = [line for line in result.stderr.splitlines() if not line.startswith("debugfs ")]
        if errors:
            raise RuntimeError("\n".join(errors))
        for target, src in files.items():
            got = subprocess.check_output([debugfs, "-R", f"cat {target}", clone],
                                          stderr=subprocess.DEVNULL)
            if got != src.read_bytes():
                raise RuntimeError(f"Incomplete disk image: {src.name}")
        saved = subprocess.check_output([debugfs, "-R", f"stat {ORIGINAL_HMI}", clone], text=True)
        if not saved.startswith(f"Inode: {inode} ") or not re.search(rf"^Links: {links} ", saved, re.M):
            raise RuntimeError("HMI executable was not preserved")
        if args.export_store_plugin:
            shutil.copytree(slot, args.export_store_plugin)
        image.hardlink_to(clone)
    print(image)


if __name__ == "__main__":
    main()
