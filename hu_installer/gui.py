"""Graphical installer (Tk, part of Python on Windows, macOS and most Linux systems)."""
from __future__ import annotations

import queue
import sys
import threading
import webbrowser

from . import __version__, cli, keystore, releases
from .i18n import tr

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
    from tkinter.scrolledtext import ScrolledText
except ImportError:  # pragma: no cover - depends on the Python build
    tk = None

PAD = {"padx": 8, "pady": 4}
NEWEST = "newest"


class GuiUI:
    """The methods Session uses for output and questions, answered by dialogs."""

    interactive = True
    assume_yes = False

    def __init__(self, app: "App"):
        self.app = app

    def say(self, text: str) -> None:
        self.app.events.put(("log", text))

    def remote(self, text: str) -> None:
        self.app.events.put(("log", "  │ " + text))

    def _call(self, function):
        holder: dict = {}
        done = threading.Event()
        self.app.events.put(("call", function, holder, done))
        done.wait()
        return holder.get("value")

    def confirm(self, question: str, word: str | None = None) -> bool:
        if word:
            warning = tr("Installing can make iDrive unusable. Park the car, keep the ignition on and a battery charger "
                         "connected. You use this software at your own risk.")
            text = f"{question}\n\n{warning}\n\n{cli.DISCLAIMER}"
            return bool(self._call(lambda: messagebox.askokcancel(tr("Install"), text, icon="warning",
                                                                  default="cancel", parent=self.app.root)))
        return bool(self._call(lambda: messagebox.askyesno("EntryNav2 Store", question, parent=self.app.root)))

    def secret(self, prompt: str, kind: str | None = None) -> str | None:
        value = self._call(lambda: simpledialog.askstring("EntryNav2 Store", prompt, show="•", parent=self.app.root))
        if value and kind == "root":
            self.app.root_password = value  # kept in memory for this window only
        return value

    def ask(self, prompt: str) -> str | None:
        return self._call(lambda: simpledialog.askstring("EntryNav2 Store", prompt, parent=self.app.root))

    def pause(self, prompt: str) -> bool:
        return bool(self._call(lambda: messagebox.askokcancel(
            "EntryNav2 Store", prompt + "\n\n" + tr("Click OK when done, or Cancel to stop waiting."),
            parent=self.app.root)))


class App:
    def __init__(self, root: "tk.Tk"):
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.root_password: str | None = None
        self.versions: list[tuple[str, str]] = []  # (label, version or NEWEST)
        root.title(f"EntryNav2 Store Installer {__version__}")
        root.minsize(760, 640)
        self.build()
        self.root.after(100, self.pump)
        self.load_versions()

    # ---- layout ---------------------------------------------------------------
    def build(self) -> None:
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(6, weight=1)
        header = ttk.Frame(root)
        header.grid(row=0, column=0, sticky="ew", **PAD)
        ttk.Label(header, text="EntryNav2 Store Installer", font=("TkDefaultFont", 15, "bold")).pack(side="left")
        link = ttk.Label(header, text=tr("Risk and liability disclaimer"), foreground="#2563eb", cursor="hand2")
        link.pack(side="right")
        link.bind("<Button-1>", lambda _: webbrowser.open(cli.DISCLAIMER))

        car = ttk.LabelFrame(root, text=tr("1  Car"))
        car.grid(row=1, column=0, sticky="ew", **PAD)
        car.columnconfigure(1, weight=1)
        ttk.Label(car, text=tr("Park the car, ignition on, battery charger and ENET cable connected.")).grid(
            row=0, column=0, columnspan=3, sticky="w", **PAD)
        self.car_state = tk.StringVar(value=tr("Not searched yet"))
        ttk.Label(car, textvariable=self.car_state).grid(row=1, column=0, columnspan=2, sticky="w", **PAD)
        ttk.Button(car, text=tr("Find car"), command=lambda: self.start("discover")).grid(row=1, column=2, sticky="e", **PAD)
        self.host = tk.StringVar()
        self.user = tk.StringVar(value="root")
        self.identity = tk.StringVar()
        # Address, user and key are rarely needed; they stay hidden until asked for.
        advanced = ttk.Frame(car)
        self.advanced = advanced
        self.show_advanced = tk.BooleanVar(value=False)
        ttk.Checkbutton(car, text=tr("Advanced settings"), variable=self.show_advanced,
                        command=self.toggle_advanced).grid(row=4, column=0, columnspan=3, sticky="w", **PAD)
        ttk.Label(advanced, text=tr("Address (optional)")).grid(row=0, column=0, sticky="w", **PAD)
        ttk.Entry(advanced, textvariable=self.host, width=16).grid(row=0, column=1, sticky="w", **PAD)
        ttk.Label(advanced, text=tr("User")).grid(row=0, column=2, sticky="w", **PAD)
        ttk.Entry(advanced, textvariable=self.user, width=8).grid(row=0, column=3, sticky="w", **PAD)
        ttk.Label(advanced, text=tr("SSH key (optional)")).grid(row=0, column=4, sticky="w", **PAD)
        ttk.Entry(advanced, textvariable=self.identity, width=16).grid(row=0, column=5, sticky="ew", **PAD)
        ttk.Button(advanced, text="…", width=3, command=self.pick_key).grid(row=0, column=6, **PAD)
        self.remember = tk.BooleanVar(value=False)
        remember = ttk.Checkbutton(car, text=tr("Remember the root password {store}", store=cli.store_name()),
                                   variable=self.remember)
        remember.grid(row=3, column=0, columnspan=3, sticky="w", **PAD)
        if not keystore.available():
            remember.state(["disabled"])

        version = ttk.LabelFrame(root, text=tr("2  Store version"))
        version.grid(row=2, column=0, sticky="ew", **PAD)
        version.columnconfigure(0, weight=1)
        self.version = tk.StringVar(value=tr("Loading versions …"))
        self.version_box = ttk.Combobox(version, textvariable=self.version, state="readonly")
        self.version_box.grid(row=0, column=0, sticky="ew", **PAD)
        ttk.Button(version, text=tr("Refresh"), command=self.load_versions).grid(row=0, column=1, **PAD)
        ttk.Label(version, text=tr("The newest version is recommended. Older versions are for going back by hand."),
                  foreground="#555").grid(row=1, column=0, columnspan=2, sticky="w", **PAD)

        net = ttk.LabelFrame(root, text=tr("3  Home Wi-Fi (optional)"))
        net.grid(row=3, column=0, sticky="ew", **PAD)
        self.ssid = tk.StringVar()
        self.wifi_password = tk.StringVar()
        self.auto_connect = tk.BooleanVar(value=True)
        ttk.Label(net, text=tr("Network name")).grid(row=0, column=0, sticky="w", **PAD)
        ttk.Entry(net, textvariable=self.ssid, width=24).grid(row=0, column=1, sticky="w", **PAD)
        ttk.Label(net, text=tr("Password")).grid(row=0, column=2, sticky="w", **PAD)
        ttk.Entry(net, textvariable=self.wifi_password, width=20, show="•").grid(row=0, column=3, sticky="w", **PAD)
        ttk.Checkbutton(net, text=tr("Connect automatically"), variable=self.auto_connect).grid(
            row=0, column=4, sticky="w", **PAD)
        ttk.Label(net, text=tr("Only a key derived from the password is sent to the car."), foreground="#555").grid(
            row=1, column=0, columnspan=5, sticky="w", **PAD)

        restart = ttk.LabelFrame(root, text=tr("4  Restart after installing"))
        restart.grid(row=4, column=0, sticky="ew", **PAD)
        self.reboot = tk.StringVar(value="ssh")
        for column, (value, text) in enumerate((("ssh", "Clean restart (recommended)"),
                                                ("enet", "Hard reset over ENET"), ("no", "Do not restart"))):
            ttk.Radiobutton(restart, text=tr(text), value=value, variable=self.reboot).grid(
                row=0, column=column, sticky="w", **PAD)

        actions = ttk.Frame(root)
        actions.grid(row=5, column=0, sticky="ew", **PAD)
        self.buttons = []
        for text, command, primary in (("Install", "install", True), ("Check only", "check", False),
                                       ("Status", "status", False), ("Restart now", "reboot", False),
                                       ("Verify", "verify", False), ("Support file", "logs", False)):
            button = ttk.Button(actions, text=tr(text), command=lambda c=command: self.start(c),
                                style="Accent.TButton" if primary else "TButton")
            button.pack(side="left", padx=4)
            self.buttons.append(button)
        self.progress = ttk.Progressbar(actions, mode="indeterminate", length=120)
        self.progress.pack(side="right", padx=4)

        self.log = ScrolledText(root, height=14, wrap="word", state="disabled", font=("TkFixedFont", 10))
        self.log.grid(row=6, column=0, sticky="nsew", **PAD)

    def toggle_advanced(self) -> None:
        if self.show_advanced.get():
            self.advanced.grid(row=2, column=0, columnspan=3, sticky="ew")
        else:
            self.advanced.grid_remove()

    def pick_key(self) -> None:
        path = filedialog.askopenfilename(title=tr("SSH private key"), parent=self.root)
        if path:
            self.identity.set(path)

    # ---- events ---------------------------------------------------------------
    def write(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def pump(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "log":
                    self.write(event[1])
                elif kind == "call":
                    _, function, holder, done = event
                    try:
                        holder["value"] = function()
                    finally:
                        done.set()
                elif kind == "versions":
                    self.show_versions(event[1])
                elif kind == "car":
                    self.car_state.set(event[1])
                elif kind == "done":
                    self.set_busy(False)
        except queue.Empty:
            pass
        self.root.after(100, self.pump)

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        for button in self.buttons:
            button.state(["disabled"] if busy else ["!disabled"])
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def load_versions(self) -> None:
        def work():
            entries = []
            try:
                published = releases.list_releases()
            except releases.ReleaseError as exc:
                published = []
                self.events.put(("log", tr("Version list unavailable: {error}", error=exc)))
            for index, release in enumerate(published):
                label = (tr("{version} – newest (recommended)", version=release.version) if index == 0
                         else tr("{version} – older, manual", version=release.version))
                entries.append((label, NEWEST if index == 0 else release.version))
            known = {r.version for r in published}
            for version in releases.cached_releases(cli.app_dir()):
                if version not in known:
                    entries.append((tr("{version} – downloaded earlier", version=version), version))
            self.events.put(("versions", entries))
        threading.Thread(target=work, daemon=True).start()

    def show_versions(self, entries: list[tuple[str, str]]) -> None:
        self.versions = entries
        self.version_box["values"] = [label for label, _ in entries]
        self.version.set(entries[0][0] if entries else tr("No version found – connect to the internet"))

    def selected_version(self) -> str | None:
        for label, version in self.versions:
            if label == self.version.get():
                return None if version == NEWEST else version
        return None

    # ---- actions --------------------------------------------------------------
    def arguments(self, command: str):
        argv = [command, "--user", self.user.get().strip() or "root"]
        if self.host.get().strip():
            argv += ["--host", self.host.get().strip()]
        if self.identity.get().strip():
            argv += ["--identity", self.identity.get().strip()]
        if command in ("install", "check") and self.selected_version():
            argv += ["--store-version", self.selected_version()]
        if command == "install":
            argv += ["--reboot", self.reboot.get()]
            if self.ssid.get().strip():
                argv += ["--wifi-ssid", self.ssid.get().strip()]
            if not self.auto_connect.get():
                argv.append("--no-auto-connect")
        if command == "reboot":
            argv += ["--method", "enet" if self.reboot.get() == "enet" else "auto"]
        args = cli.complete(cli.parser().parse_args(argv))
        args.remember_password = True if self.remember.get() else None
        args.password = self.root_password
        if command == "install" and self.ssid.get().strip():
            if not self.wifi_password.get():
                raise ValueError(tr("Enter the Wi-Fi password or clear the network name."))
            args.wifi_password = self.wifi_password.get()
        return args

    def start(self, command: str) -> None:
        if self.busy:
            return
        try:
            args = self.arguments(command)
        except (ValueError, SystemExit) as exc:
            messagebox.showerror("EntryNav2 Store", str(exc) or tr("Invalid input"), parent=self.root)
            return
        if command == "reboot" and not messagebox.askyesno(
                tr("Restart"), tr("Restart the head unit now? Display and audio go off. Park the car first."),
                parent=self.root):
            return
        self.set_busy(True)
        self.write(f"\n── {tr(command)} ──")
        ui = GuiUI(self)

        def work():
            session = cli.Session(args, ui)
            if command == "reboot":
                ui.confirm = lambda question, word=None: True  # already confirmed above
            try:
                cli.execute(session)
            finally:
                v = session.vehicle
                if v.hu or v.gateway:
                    parts = [tr("Head unit {address}", address=v.hu) if v.banner else tr("Head unit SSH not reachable")]
                    if v.vin:
                        parts.append(f"VIN {v.vin}")
                    if v.gateway:
                        parts.append(tr("gateway {gateway}", gateway=v.gateway))
                    self.events.put(("car", " · ".join(parts)))
                self.events.put(("done",))
        threading.Thread(target=work, daemon=True).start()


def hide_own_console() -> None:
    """A double-clicked Windows executable gets a console window; hide it when
    nothing else (like cmd.exe) shares it."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        processes = (ctypes.c_uint * 4)()
        count = kernel32.GetConsoleProcessList(processes, 4)
        if count <= (2 if getattr(sys, "frozen", False) else 1):
            window = kernel32.GetConsoleWindow()
            if window:
                ctypes.windll.user32.ShowWindow(window, 0)
    except (OSError, AttributeError):
        pass


def main() -> int:
    if tk is None:
        print(tr("This Python has no Tk. Use the command line (entry-store-installer --help) or the released executable, "
                 "which includes the graphical installer."))
        return 2
    hide_own_console()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(tr("Cannot open a window ({error}). Use the command line: entry-store-installer --help", error=exc))
        return 2
    if sys.platform.startswith("linux"):
        ttk.Style(root).theme_use("clam")
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
