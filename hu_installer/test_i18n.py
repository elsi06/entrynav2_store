"""Every message has a German text with the same placeholders, and the language follows the computer."""
import ast
import os
import string
import unittest
from pathlib import Path
from unittest import mock

from hu_installer import cli, i18n

HERE = Path(__file__).resolve().parent
# Texts passed to tr() through a variable.
INDIRECT = [cli.SSH_HINT, *cli.STORE_NAMES.values(), "in the system keyring", *cli.RESULTS.values(),
            "The network name must be 1 to 32 bytes long",
            "The Wi-Fi password must be 8 to 63 printable ASCII characters",
            "Clean restart (recommended)", "Hard reset over ENET", "Do not restart",
            "Install", "Check only", "Status", "Restart now", "Verify", "Support file",
            "discover", "install", "check", "status", "reboot", "verify", "logs"]


def fields(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def literal_texts():
    found = []
    for path in sorted(HERE.glob("*.py")):
        if path.name.startswith("test_") or path.name == "i18n.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr"
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                found.append((path.name, node.args[0].value))
    return found


class TranslationTest(unittest.TestCase):
    def tearDown(self):
        i18n.use("en")

    def test_every_text_has_german_with_the_same_placeholders(self):
        texts = [text for _, text in literal_texts()] + INDIRECT
        self.assertGreater(len(texts), 100)
        missing = sorted({text for text in texts if text not in i18n.GERMAN})
        self.assertEqual(missing, [])
        for text in texts:
            self.assertEqual(fields(text), fields(i18n.GERMAN[text]), text)

    def test_no_unused_german_text(self):
        used = {text for _, text in literal_texts()} | set(INDIRECT)
        self.assertEqual(sorted(set(i18n.GERMAN) - used), [])

    def test_lookup(self):
        i18n.use("de")
        self.assertEqual(i18n.tr("Install now?"), "Jetzt installieren?")
        self.assertEqual(i18n.tr("OK: iDrive runs Store {version}.", version="0.3.0"), "OK: iDrive läuft mit Store 0.3.0.")
        self.assertEqual(i18n.tr("not in the catalog"), "not in the catalog")
        i18n.use("en")
        self.assertEqual(i18n.tr("Install now?"), "Install now?")

    def test_detects_the_language(self):
        for environment, expected in (({"ENTRY_STORE_LANG": "de"}, "de"), ({"ENTRY_STORE_LANG": "en", "LANG": "de_DE"}, "en"),
                                      ({"LANG": "de_AT.UTF-8"}, "de"), ({"LC_ALL": "en_US.UTF-8", "LANG": "de_DE"}, "en")):
            with mock.patch.dict(os.environ, environment, clear=True):
                self.assertEqual(i18n.detect(), expected, environment)

    def test_german_plan(self):
        from hu_installer import planning, releases
        i18n.use("de")
        kit = releases.BaseKit(Path("kit"), "0" * 64, ["202402191339"], "0.2.0", b"", generation=2)
        status = {"uid": "0", "arch": "armv7l", "firmware": "202402191339", "store": "present",
                  "current_link": planning.BRIDGE, "active_version": "0.2.3"}
        plan = planning.preview(status, "0.3.0", kit)
        self.assertEqual(plan.text, "Store 0.3.0 neben 0.2.3 bereitlegen; startet beim nächsten iDrive-Start im "
                                    "Probelauf; Updater von Generation 1 auf 2 aktualisieren")


if __name__ == "__main__":
    unittest.main()
