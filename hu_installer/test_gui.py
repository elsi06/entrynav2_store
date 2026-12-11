"""The window builds, lists versions and turns its form into installer arguments."""
import os
import sys
import unittest

try:
    import tkinter as tk
    HAVE_TK = sys.platform != "linux" or bool(os.environ.get("DISPLAY"))
except ImportError:  # no Tk in this Python
    HAVE_TK = False


@unittest.skipUnless(HAVE_TK, "needs Tk and a display")
class GuiTest(unittest.TestCase):
    def setUp(self):
        from hu_installer import gui, i18n
        i18n.use("en")
        self.gui = gui
        self.saved = gui.App.load_versions
        gui.App.load_versions = lambda app: app.show_versions(
            [("0.2.5 – newest (recommended)", gui.NEWEST), ("0.2.4 – older, manual", "0.2.4")])
        self.root = tk.Tk()
        self.app = gui.App(self.root)
        self.root.update()

    def tearDown(self):
        self.gui.App.load_versions = self.saved
        self.root.destroy()

    def test_default_install_takes_newest_and_restarts_cleanly(self):
        args = self.app.arguments("install")
        self.assertEqual((args.command, args.version, args.reboot, args.wifi_ssid), ("install", None, "ssh", None))

    def test_form_to_arguments(self):
        self.app.version.set("0.2.4 – older, manual")
        self.app.ssid.set("Home")
        self.app.wifi_password.set("password1")
        self.app.auto_connect.set(False)
        self.app.reboot.set("enet")
        self.app.host.set("169.254.1.0")
        self.app.remember.set(True)
        args = self.app.arguments("install")
        self.assertEqual((args.version, args.wifi_ssid, args.wifi_password, args.no_auto_connect, args.reboot,
                          args.host, args.remember_password), ("0.2.4", "Home", "password1", True, "enet",
                                                               "169.254.1.0", True))
        self.assertEqual(self.app.arguments("reboot").method, "enet")

    def test_wifi_name_without_password_is_refused(self):
        self.app.ssid.set("Home")
        with self.assertRaises(ValueError):
            self.app.arguments("install")

    def test_german_window(self):
        from hu_installer import i18n
        self.root.destroy()
        i18n.use("de")
        try:
            self.root = tk.Tk()
            self.app = self.gui.App(self.root)
            self.root.update()
            self.assertEqual([str(button.cget("text")) for button in self.app.buttons[:2]], ["Installieren", "Nur prüfen"])
        finally:
            i18n.use("en")

    def test_log_and_busy_state(self):
        self.app.events.put(("log", "hello"))
        self.app.set_busy(True)
        self.app.pump()
        self.assertIn("hello", self.app.log.get("1.0", "end"))
        self.assertTrue(self.app.buttons[0].instate(["disabled"]))
        self.app.set_busy(False)


if __name__ == "__main__":
    unittest.main()
