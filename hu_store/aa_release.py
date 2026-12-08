"""Prepare the two pinned signed Android Auto releases for the offline emulator test."""
import hashlib
from pathlib import Path
import subprocess
import tarfile

RELEASES = {
    "0.13.0-rc.23": "2eaad77d56890262788395de49bd1827df47810409c3a3cf695f4b3e5cca30f3",
    "1.0.0": "789ff7b1cfdafc2ad8d1a0705bb5d33717774b706aba948ec1bb147a948559fa",
}
# German summaries of the publisher's notes for the exact pinned releases.
# https://github.com/Jiraiya43/EntryNav2-Android-Auto/releases/tag/v0.13.0-rc.23
# https://github.com/Jiraiya43/EntryNav2-Android-Auto/releases/tag/v1.0.0
NOTES = {
    "0.13.0-rc.23": (
        "Im Stand bleibt die Position auf der Karte stabil. Für die Fahrt erhält Android Auto "
        "auch die Geschwindigkeit vom Fahrzeug.\n"
        "Während die BMW-Navigation führt, öffnet die Kartentaste die BMW-Karte. "
        "Danach erhält Android Auto die Navigation zurück.\n"
    ),
    "1.0.0": (
        "Ein kurzer Druck auf die Sprachtaste am Lenkrad öffnet den Assistenten des Telefons, "
        "wenn Android Auto angezeigt wird.\n"
        "Mit der optionalen Android-Auto-Tonausgabe läuft die Stimme des Assistenten über "
        "den Sprachkanal des Fahrzeugs. Musik wird für die Wiedergabe mit 44,1 kHz gefiltert.\n"
    ),
}
PLUGIN = "opt/hmi/data/ro/Plugins/EntryAad/"
FILES = {
    "opt/aa/aa-supervisor": 0o755, "opt/aa/entry-aad": 0o755,
    PLUGIN + "libEntryAad.so": 0o755, PLUGIN + "EntryAad.manifest": 0o644,
    PLUGIN + "EntryAad.xml": 0o644, PLUGIN + "EntryAad_ALL_Texts.zip": 0o644,
    PLUGIN + "EntryAad_ALL_Images.zip": 0o644,
}


def stage(source, cache, header):
    rows = []
    notes_rows = []
    for version, expected in RELEASES.items():
        top = f"entrynav2-android-auto-{version}"
        archive = source / f"{top}-armhf.tar"
        if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Unexpected archive for {version}")
        target = cache / version
        target.mkdir(parents=True)
        with tarfile.open(archive) as tar:
            def read(name):
                member = tar.getmember(f"{top}/{name}")
                if not member.isfile():
                    raise ValueError(name)
                return tar.extractfile(member).read()
            manifest = read("UPDATE")
            sig = target / "UPDATE.sig"
            sig.write_bytes(read("UPDATE.sig"))
            subprocess.run(["openssl", "dgst", "-sha256", "-verify", Path(__file__).with_name("aa-release-key.pem"),
                            "-signature", sig], input=manifest, check=True)
            (target / "UPDATE").write_bytes(manifest)
            lines = manifest.decode("ascii").splitlines()
            if lines[:2] != ["entrynav2-android-auto update 1", f"version {version}"]:
                raise ValueError("Wrong release in signed manifest")
            seen = set()
            for line in lines[2:]:
                kind, mode, length, digest, name = line.split()
                if name in seen or kind != "file" or FILES.get(name) != int(mode, 8):
                    raise ValueError(f"Unexpected manifest record: {line}")
                data = read(name)
                if len(data) != int(length) or hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError(name)
                leaf = Path(name).name
                group = "bin" if name.startswith("opt/aa/") else "plugin"
                (target / leaf).write_bytes(data)
                rows.append(f'{{"{version}", "{group}", "{leaf}", 0{mode}, "{digest}"}},')
                seen.add(name)
            if seen != set(FILES):
                raise ValueError("Incomplete release")
        notes = NOTES[version].encode("utf-8")
        (target / "RELEASE_NOTES").write_bytes(notes)
        notes_rows.append(f'{{"{version}", "{hashlib.sha256(notes).hexdigest()}"}},')
    header.with_name("aa_notes.inc").write_text("\n".join(notes_rows) + "\n")
    header.write_text("\n".join(rows) + "\n")
