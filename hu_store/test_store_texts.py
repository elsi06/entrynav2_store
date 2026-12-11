"""Check the iDrive text translations and the runtime message IDs the menus use."""
from pathlib import Path
import re
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/mini_extensions"))
import store_texts  # noqa: E402

# Messages of tools/mini_extensions/wifi.sh up to Store 0.2.4.
OLD_WIFI_HELPER = """
message 'Heim-WLAN deaktiviert' message 'WLAN-Suche fehlgeschlagen' message 'Suche abgeschlossen'
message 'Internetzugriff gespeichert' message 'Internetzugriff konnte nicht gesetzt werden'
message 'GitHub über Heim-WLAN erreichbar' message 'GitHub über Heim-WLAN nicht erreichbar'
message 'Automatisch verbinden: ein' message 'Automatisch verbinden: aus' message 'WLAN gelöscht'
message 'WLAN-Schlüssel erforderlich' message 'Anmeldung fehlgeschlagen. Schlüssel oder Empfang prüfen.'
message 'WLAN verbunden, DHCP fehlgeschlagen' message 'Keine DHCP-Adresse' message 'Verbunden'
"""
SOURCES = [ROOT / "hu_store/aa_menu.cpp", ROOT / "hu_store/repository_menu.cpp",
           ROOT / "tools/mini_extensions/menu.cpp"]


class StoreTextsTest(unittest.TestCase):
    def setUp(self):
        self.rows, self.languages = store_texts.load()

    def test_every_row_is_translated_into_german(self):
        self.assertIn("de", self.languages)
        self.assertEqual([row["en"] for row in self.rows if not row["de"]], [])
        store_texts.translations(self.rows, self.languages)

    def test_texts_fit_one_row(self):
        # iDrive rows do not wrap; about 38 characters fit (emulator screenshots, 0.2.5).
        long = [text for row in self.rows for text in (row["en"], *(row[lang] for lang in self.languages))
                if len(text) > 36]
        self.assertEqual(long, [])

    def test_menus_use_declared_runtime_texts(self):
        keys = {row["key"].upper() for row in self.rows if row["key"]}
        for source in SOURCES:
            used = set(re.findall(r"\bT_([A-Z0-9_]+)\b", source.read_text(encoding="utf-8")))
            self.assertEqual(used - keys, set(), source.name)

    def test_wifi_helper_messages_are_runtime_keys(self):
        keys = {row["key"] for row in self.rows if row["key"]}
        script = (ROOT / "tools/mini_extensions/wifi.sh").read_text(encoding="utf-8")
        used = set(re.findall(r"\bmessage @([a-z0-9_]+)", script))
        self.assertTrue(used)
        self.assertEqual(used - keys, set())
        self.assertNotRegex(script, r"\bmessage '")

    def test_menu_knows_every_message_of_older_helpers(self):
        # Store updates keep /opt/mini-extensions/wifi.sh from the first installation.
        menu = (ROOT / "tools/mini_extensions/menu.cpp").read_text(encoding="utf-8")
        old = set(re.findall(r"message '([^']+)'", OLD_WIFI_HELPER))
        known = set(re.findall(r'\{"([^"]+)", T_WIFI_[A-Z_]+\}', menu))
        self.assertEqual(old - known, set())

    def test_localize_translates_each_locale(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "texts.zip"
            with zipfile.ZipFile(archive, "w") as catalog:
                for locale in ("de", "en-UK", "fr-FR"):
                    catalog.writestr(f"{locale}.txt", f"100000={locale}\n101=Home Wi-Fi\n4200=Sample reader\n40=\n")
            store_texts.localize(archive)
            with zipfile.ZipFile(archive) as catalog:
                german = catalog.read("de.txt").decode().splitlines()
                english = catalog.read("en-UK.txt").decode().splitlines()
                french = catalog.read("fr-FR.txt").decode().splitlines()
        self.assertIn("101=Heim-WLAN", german)
        self.assertIn("4200=Sample reader", german)
        self.assertIn("40=", german)
        self.assertIn("20000=Nicht installiert", german)
        self.assertIn("101=Home Wi-Fi", english)
        self.assertIn("20000=Not installed", english)
        self.assertIn("20000=Not installed", french)

    def test_header_declares_ids_and_keys(self):
        header = store_texts.header()
        self.assertIn("T_APP_NOT_INSTALLED = 20000,", header)
        self.assertIn('{"wifi_connected", 20232},', header)

    def test_rejects_conflicting_translations(self):
        with tempfile.TemporaryDirectory() as directory:
            table = Path(directory) / "texts.tsv"
            table.write_text("id\tkey\ten\tde\n\t\tCancel\tAbbrechen\n20000\tstop\tCancel\tStopp\n", encoding="utf-8")
            rows, languages = store_texts.load(table)
            with self.assertRaises(ValueError):
                store_texts.translations(rows, languages)


if __name__ == "__main__":
    unittest.main()
