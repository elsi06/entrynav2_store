"""EntryNav2 Store installer for a parked car on the ENET cable.

Finds the head unit, installs the newest signed Store release (or a version
you pick) with signed updates, saves a home Wi-Fi network, restarts the head
unit over SSH or ENET diagnostics and checks that iDrive loaded the Store.
Start without arguments for the graphical installer."""
from __future__ import annotations

import argparse
import base64
import dataclasses
import datetime
import getpass
import io
import json
import os
import sys
import tarfile
import time
from pathlib import Path

from . import __version__, askpass, hsfz, keystore, netif, planning, releases, remote, scripts, wifi
from .i18n import tr

DISCLAIMER = "https://github.com/elsi06/entrynav2_store/blob/main/DISCLAIMER.md"
SSH_HINT = "SSH on the head unit must already be enabled and you need its root login; this installer does not unlock SSH."
# Where a password is kept, as a phrase that follows "Save the password".
STORE_NAMES = {"win32": "in Windows Credential Manager", "darwin": "in the macOS keychain"}
RESULTS = {"fresh": "installed", "integrate": "signed updates added", "update": "update staged",
           "staged": "update was already staged", "current": "files verified"}


def store_name() -> str:
    return tr(STORE_NAMES.get(sys.platform, "in the system keyring"))


class Abort(Exception):
    pass


def app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "EntryNav2Store"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "EntryNav2Store"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "entrynav2-store"
    base.mkdir(parents=True, exist_ok=True)
    return base


def stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class ConsoleUI:
    """Terminal prompts. The graphical installer provides the same methods."""

    def __init__(self, assume_yes: bool = False):
        self.assume_yes = assume_yes

    @property
    def interactive(self) -> bool:
        return sys.stdin.isatty()

    def say(self, text: str) -> None:
        print(text, flush=True)

    def remote(self, text: str) -> None:
        print("  │ " + text, flush=True)

    def confirm(self, question: str, word: str | None = None) -> bool:
        if self.assume_yes:
            print(tr("{question} -> yes (--yes)", question=question))
            return True
        if not self.interactive:
            raise Abort(tr("{question} Needs an answer: run interactively or pass --yes.", question=question))
        prompt = (tr("{question} Type '{word}' to continue: ", question=question, word=word) if word
                  else tr("{question} [y/N] ", question=question))
        answer = input(prompt).strip().lower()
        return answer == word if word else answer in ("y", "yes", "j", "ja")

    def secret(self, prompt: str, kind: str | None = None) -> str | None:
        if not self.interactive:
            return None
        return getpass.getpass(prompt)

    def ask(self, prompt: str) -> str | None:
        return input(prompt).strip() if self.interactive else None

    def pause(self, prompt: str) -> bool:
        """Wait for the user; False when they want to stop waiting."""
        if not self.interactive or self.assume_yes:
            return False
        return input(tr("{prompt} Press Enter when done (or type q): ", prompt=prompt)).strip().lower() != "q"


@dataclasses.dataclass
class Vehicle:
    source: str | None = None
    interface: str | None = None
    gateway: str | None = None
    vin: str | None = None
    hu: str | None = None
    banner: str | None = None
    hu_diagnostics: bool = False


class Session:
    def __init__(self, args, ui=None):
        self.args = args
        self.ui = ui or ConsoleUI(getattr(args, "yes", False))
        self.dir = app_dir()
        self.started = stamp()
        self.report: dict = {"installer": __version__, "command": args.command, "started": self.started,
                             "platform": sys.platform, "events": []}
        self.vehicle = Vehicle()
        self.target: remote.Target | None = None
        self.password: str | None = None
        self.password_source: str | None = None
        self.askpass: askpass.Server | None = None
        self.status: dict[str, str] = {}

    # ---- output -------------------------------------------------------------
    def say(self, text: str = "") -> None:
        self.ui.say(text)
        self.report["events"].append(text)

    def hu_line(self, text: str) -> None:
        self.ui.remote(text)
        self.report["events"].append("HU: " + text)

    def save_report(self, ok: bool) -> Path:
        self.report.update(ok=ok, finished=stamp(), vehicle=dataclasses.asdict(self.vehicle))
        folder = self.dir / "reports"
        folder.mkdir(exist_ok=True)
        path = folder / f"{self.started}-{self.args.command}.json"
        counter = 1
        while path.exists():
            counter += 1
            path = folder / f"{self.started}-{self.args.command}-{counter}.json"
        path.write_text(json.dumps(self.report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path

    def close(self) -> None:
        if self.target:
            remote.close(self.target)
        if self.askpass:
            self.askpass.close()
        self.password = None

    # ---- discovery ----------------------------------------------------------
    def discover(self, need_ssh: bool = True) -> Vehicle:
        args, v = self.args, self.vehicle
        if args.source:
            sources = [(args.source, args.interface)]
        else:
            sources = [(ip, name) for name, ip in netif.link_local_addresses()]
            if args.interface:
                sources = [s for s in sources if s[1] == args.interface]
        if sources:
            v.source, v.interface = sources[0]
            self.say(tr("ENET adapter      {source}", source=v.source)
                     + (tr(" on {interface}", interface=v.interface) if v.interface else ""))
            if len(sources) > 1:
                self.say(tr("                  ({count} link-local adapters; pass --source to pick another)",
                            count=len(sources)))
        elif not args.host:
            raise Abort(tr("No network adapter with a 169.254.x.x address found. Connect the ENET cable, switch the "
                           "ignition on, leave the adapter on automatic IP (DHCP) and wait up to a minute."))
        if args.gateway:
            v.gateway = args.gateway
        elif sources:
            answers = hsfz.identify(sources)
            if answers:
                v.gateway, v.vin = answers[0]["gateway"], answers[0]["vin"]
        self.say(tr("Vehicle gateway   {gateway}", gateway=v.gateway or tr("no answer"))
                 + (f", VIN {v.vin}" if v.vin else ""))
        candidates: list[str] = [args.host] if args.host else []
        if v.gateway:
            try:
                vin = hsfz.read_did(v.gateway, 0xF190, source=v.source, interface=v.interface,
                                    timeout=4).decode("ascii", "replace").strip("\x00 ")
                v.hu_diagnostics = True
                v.vin = v.vin or vin or None
            except (OSError, hsfz.HsfzError):
                pass
            if not args.host:
                try:
                    found = netif.hu_address_from_did(hsfz.read_did(
                        v.gateway, 0x172A, source=v.source, interface=v.interface, timeout=4))
                    if found:
                        candidates.append(found)
                except (OSError, hsfz.HsfzError):
                    pass
        self.say(tr("Head unit (ENET)  answers diagnostics") if v.hu_diagnostics
                 else tr("Head unit (ENET)  no diagnostic answer"))
        if not args.host:
            own = {s[0] for s in sources}
            candidates += [netif.DEFAULT_HU] + [ip for ip in netif.neighbours() if ip not in own and ip != v.gateway]
        seen: list[str] = []
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.append(candidate)
            banner = netif.ssh_banner(candidate, args.port, v.source, v.interface)
            if banner:
                v.hu, v.banner = candidate, banner
                break
        if v.hu:
            self.say(tr("Head unit (SSH)   {address} ({banner})", address=f"{v.hu}:{args.port}", banner=v.banner))
        elif args.host:
            v.hu = args.host
            self.say(tr("Head unit (SSH)   {address} does not answer yet", address=f"{args.host}:{args.port}"))
        else:
            self.say(tr("Head unit (SSH)   not found (tried {tried})", tried=", ".join(seen)))
        if need_ssh and not v.banner:
            raise Abort(tr("The head unit's SSH service is not reachable. {hint} If you know its address, pass --host.",
                           hint=tr(SSH_HINT)))
        return v

    # ---- SSH and password -----------------------------------------------------
    @property
    def account(self) -> str:
        return f"{self.args.user}@{self.vehicle.vin or self.vehicle.hu or 'unknown'}"

    def ssh_target(self) -> remote.Target:
        if self.target is None:
            v, args = self.vehicle, self.args
            if not v.hu:
                raise Abort(tr("No head-unit address known."))
            self.target = remote.Target(host=v.hu, known_hosts=self.dir / "known_hosts",
                                        alias="entrynav2-hu-" + (v.vin or v.hu),
                                        user=args.user, port=args.port, source=v.source, interface=v.interface,
                                        identity=Path(args.identity) if args.identity else None,
                                        extra_options=args.ssh_option or [], ssh=remote.find_ssh(args.ssh))
        return self.target

    def _answer(self, prompt: str) -> str | None:
        lower = prompt.lower()
        if "password" not in lower and "passphrase" not in lower:
            return None  # host-key questions are answered by StrictHostKeyChecking=accept-new
        if self.password is None and self.password_source is None and getattr(self.args, "password", None):
            self.password, self.password_source = self.args.password, "given"
        if self.password is None and self.password_source is None and keystore.available():
            stored = keystore.get(self.account)
            if stored:
                self.password, self.password_source = stored, "stored"
        if self.password is None:
            typed = self.ui.secret(tr("Root password of the head unit ({host}): ", host=self.vehicle.hu), kind="root")
            if typed:
                self.password, self.password_source = typed, "typed"
        return self.password

    def run(self, script: str, args: list[str] = (), stdin: bytes | None = None, echo: bool = True) -> remote.Result:
        target = self.ssh_target()
        if self.askpass is None:
            self.askpass = askpass.Server(self._answer)
        result = None
        for _ in range(3):
            before = self.askpass.calls
            result = remote.run(target, script, list(args), stdin, self.hu_line if echo else None,
                                env=self.askpass.environment())
            asked = self.askpass.calls > before
            if result.returncode == 255 and not result.values and asked and self.password is not None:
                self.say(tr("Login refused. Check the root password."))
                if self.password_source == "stored":
                    keystore.delete(self.account)
                self.password, self.password_source = None, "retry"
                continue
            if asked and self.password_source == "typed" and result.values:
                self.offer_remember()
            break
        self.report.setdefault("remote", []).append({"returncode": result.returncode, "values": {
            k: v for k, v in result.values.items() if not k.startswith("wifi")}})
        return result

    def offer_remember(self) -> None:
        self.password_source = "confirmed"
        choice = getattr(self.args, "remember_password", None)
        if not keystore.available() or choice is False:
            return
        store = store_name()
        if choice or (self.ui.interactive and self.ui.confirm(tr("Save the password {store} for next time?", store=store))):
            if keystore.set(self.account, self.password):
                self.say(tr("Password saved {store}.", store=store))

    def read_status(self, backup: bool = False) -> dict[str, str]:
        self.say(tr("Reading head-unit state over SSH …"))
        result = self.run(scripts.status_script(backup), echo=False)
        if "uid" not in result.values:
            detail = tr("SSH login failed or was refused") if result.returncode == 255 else tr("no status received")
            tail = " ".join(result.lines[-3:])
            raise Abort(f"{tr('{detail} (exit code {code}).', detail=detail, code=result.returncode)} {tail} "
                        f"{tr(SSH_HINT)}".strip())
        self.status = result.values
        self.report["status"] = {k: v for k, v in self.status.items() if not k.startswith("wifi")}
        if backup:
            self.save_backup(result)
        return self.status

    def save_backup(self, result: remote.Result) -> None:
        folder = self.dir / "backups"
        folder.mkdir(exist_ok=True)
        name = f"{self.vehicle.vin or self.vehicle.hu}-{self.started}"
        (folder / f"{name}-listing.txt").write_text("\n".join(result.blocks.get("listing", [])) + "\n",
                                                    encoding="utf-8")
        if result.blocks.get("backup"):
            (folder / f"{name}-config.tar.gz").write_bytes(base64.b64decode("".join(result.blocks["backup"])))
        self.say(tr("Backup of current links and service files: {path}-*", path=folder / name))

    def show_status(self, s: dict[str, str]) -> None:
        self.say(tr("Firmware          {firmware}  (root {mode}, /opt free {free} MiB)",
                    firmware=s.get("firmware") or "?", mode=s.get("root_mode") or "?",
                    free=int(s.get("free_opt_kb") or 0) // 1024))
        if s.get("store") == "absent":
            store = tr("not installed")
        else:
            store = tr("{version} active", version=s.get("active_version") or "?")
            if s.get("plugin_link") != "/opt/entry-store/current":
                store += tr(", plugin link {link}", link=s.get("plugin_link") or tr("missing"))
            store += tr(", signed updates on") if s.get("updater_conf") == "present" else tr(", no signed updates")
            if s.get("updater_conf") == "present":
                store += tr(", updater generation {generation}", generation=s.get("bootstrap_generation") or 1)
            if s.get("updater_trial"):
                store += tr(", update on trial")
            elif s.get("updater_pending"):
                store += tr(", update staged")
        self.say(tr("Store             {store}", store=store))
        hmi = tr("running (pid {pid})", pid=s["hmi_pid"]) if s.get("hmi_pid") else tr("not running")
        if s.get("plugin_loaded"):
            hmi += tr(", Store plugin loaded")
        self.say(tr("iDrive (HMI)      {hmi}", hmi=hmi))
        networks = [bytes.fromhex(h).decode("utf-8", "replace") for h in s.get("wifi_profiles", "").split(",") if h]
        self.say(tr("Home Wi-Fi        {networks}", networks=", ".join(networks) if networks else tr("no saved network")))
        try:
            skew = abs(int(s.get("epoch", "0")) - time.time())
            if skew > 86400:
                self.say(tr("Warning: head-unit clock is off by {days} days; HTTPS downloads fail until it is correct "
                            "(GPS fix or time sync).", days=f"{skew / 86400:.0f}"))
        except ValueError:
            pass


# ---- releases -------------------------------------------------------------------
@dataclasses.dataclass
class Selection:
    version: str
    folder: Path
    explicit: bool
    kit: releases.BaseKit


def select_release(session: Session) -> Selection:
    args = session.args
    cache = session.dir
    published: list[releases.Release] = []
    if args.release_dir:
        folder = Path(args.release_dir)
        version = releases.verify_release_dir(folder)
        session.say(tr("Store release     {version} from {folder} (signature OK)", version=version, folder=folder))
        explicit = True
    else:
        try:
            published = releases.list_releases()
        except releases.ReleaseError as exc:
            session.say(tr("Release list unavailable ({error}); using downloaded releases.", error=exc))
        if published:
            if args.version:
                chosen = next((r for r in published if r.version == args.version), None)
                if not chosen:
                    raise Abort(tr("Store {version} is not published. Available: {available}", version=args.version,
                                   available=", ".join(r.version for r in published)))
            else:
                chosen = published[0]
            folder = releases.download_release(chosen, cache,
                                               progress=lambda item: session.say(tr("Downloading {item}", item=item)))
            version = chosen.version
        else:
            offline = releases.cached_releases(cache)
            if not offline:
                raise Abort(tr("No Store release available: connect this computer to the internet once."))
            version = args.version or offline[0]
            if version not in offline:
                raise Abort(tr("Store {version} is not downloaded. Available offline: {available}", version=version,
                               available=", ".join(offline)))
            folder = cache / "releases" / version
        explicit = bool(args.version)
        latest = published[0].version if published else version
        session.say(tr("Store release     {version} (newest), signature OK", version=version) if version == latest
                    else tr("Store release     {version} (newest is {latest}), signature OK", version=version,
                            latest=latest))
    if args.base_kit:
        path = Path(args.base_kit)
        signature = Path(str(path) + ".sig")
        if signature.exists():
            kit = releases.inspect_base_kit(path, signature.read_bytes())
        elif args.allow_unsigned_kit:
            kit = releases.inspect_base_kit(path, None)
            session.say(tr("Warning: using an unsigned local base kit."))
        else:
            raise Abort(tr("{name}.sig not found next to the base kit (or pass --allow-unsigned-kit).", name=path.name))
    else:
        if not published:
            published = releases.list_releases()
        kit = releases.download_base_kit(published, cache)
    session.say(tr("Base kit          firmware {firmware}, Store {version} or newer", firmware=", ".join(kit.firmware),
                   version=kit.min_version))
    return Selection(version, folder, explicit, kit)


def outer_archive(selection: Selection, profile: bytes | None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        def add(name: str, data: bytes):
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
            archive.addfile(info, io.BytesIO(data))
        info = tarfile.TarInfo("release")
        info.type, info.mode = tarfile.DIRTYPE, 0o700
        archive.addfile(info)
        add("base.tgz", selection.kit.data)
        for path in sorted(selection.folder.iterdir()):
            if path.is_file() and (path.name in releases.SLOT_FILES or
                                   path.name in ("MANIFEST", "MANIFEST.sig", releases.NOTES)):
                add("release/" + path.name, path.read_bytes())
        if profile:
            add("wifi-profile", profile)
    return buffer.getvalue()


def wifi_profile(session: Session, ssid: str | None) -> bytes | None:
    args = session.args
    if not ssid:
        return None
    auto = not getattr(args, "no_auto_connect", False)
    given = getattr(args, "wifi_password", None)
    if given:
        return wifi.profile_payload(ssid, given, auto)
    for _ in range(3):
        first = session.ui.secret(tr("Wi-Fi password for '{ssid}' (not shown): ", ssid=ssid), kind="wifi")
        if first is None:
            raise Abort(tr("The Wi-Fi password is read from the keyboard; run interactively."))
        if session.ui.secret(tr("Repeat the password: "), kind="wifi") != first:
            session.say(tr("Passwords differ, try again."))
            continue
        try:
            return wifi.profile_payload(ssid, first, auto)
        except ValueError as exc:
            session.say(tr(str(exc)))
    raise Abort(tr("No valid Wi-Fi password entered."))


# ---- commands -----------------------------------------------------------------
def cmd_discover(session: Session) -> bool:
    session.discover(need_ssh=False)
    return bool(session.vehicle.banner or session.vehicle.hu_diagnostics)


def cmd_versions(session: Session) -> bool:
    try:
        published = releases.list_releases()
    except releases.ReleaseError as exc:
        session.say(tr("Release list unavailable: {error}", error=exc))
        published = []
    offline = set(releases.cached_releases(session.dir))
    for index, release in enumerate(published):
        tags = [tr("newest") if index == 0 else tr("manual")]
        if release.version in offline:
            tags.append(tr("downloaded"))
        if release.has_base_kit:
            tags.append(tr("base kit"))
        session.say(f"{release.version:10} {release.tag:18} {', '.join(tags)}")
    for version in sorted(offline - {r.version for r in published}, key=releases.version_key, reverse=True):
        session.say(f"{version:10} {'':18} {tr('downloaded')}")
    return bool(published or offline)


def cmd_status(session: Session) -> bool:
    session.discover()
    session.show_status(session.read_status())
    return True


def install_like(session: Session, mode: str) -> bool:
    args = session.args
    selection = select_release(session)
    session.discover()
    status = session.read_status(backup=mode == "install")
    session.show_status(status)
    plan = planning.preview(status, selection.version, selection.kit, allow_older=selection.explicit,
                            any_firmware=args.any_firmware)
    session.report["plan"] = {**dataclasses.asdict(plan), "version": selection.version}
    session.say(tr("Plan              {text}", text=plan.text))
    for warning in plan.warnings:
        session.say(tr("Warning: {text}", text=warning))
    for error in plan.errors:
        session.say(tr("Blocked: {text}", text=error))
    if plan.errors:
        return False
    profile = wifi_profile(session, args.wifi_ssid) if mode == "install" else None
    if mode == "install" and not plan.changes and not profile:
        session.say(tr("Nothing to install; checking files."))
        mode = "check"
    reboot = "none"
    if mode == "install":
        session.say("")
        session.say(tr("WARNING: Installing can make iDrive unusable. Park the car, keep the ignition on and a"))
        session.say(tr("battery charger connected. You use this software at your own risk: {link}", link=DISCLAIMER))
        if not session.ui.confirm(tr("Install now?"), word="install"):
            raise Abort(tr("Cancelled. Nothing was changed."))
        if plan.restart:
            reboot = choose_reboot(session)
    flags = (["allow-older"] if plan.downgrade else []) + (["any-firmware"] if args.any_firmware else [])
    session.say(tr("Transferring and checking on the head unit …"))
    result = session.run(scripts.install_script(),
                         [mode, "ssh" if reboot == "ssh" else "none", selection.kit.sha256] + flags,
                         stdin=outer_archive(selection, profile))
    values = result.values
    session.report["result"] = {k: v for k, v in values.items() if k.startswith(("kit_", "step_", "error"))}
    if values.get("done") != "ok" and values.get("reboot") != "requested":
        failed = values.get("step_failed")
        reason = values.get("error") or (tr("{step} failed", step=failed) if failed
                                         else tr("SSH exit code {code}", code=result.returncode))
        session.say(tr("FAILED: {reason}. See the output above; the root filesystem mode is restored.", reason=reason))
        return False
    if mode == "check":
        session.say(tr("Checks passed. Nothing was changed."))
        return True
    if values.get("wifi_saved"):
        session.say(tr("Home Wi-Fi '{ssid}' saved.", ssid=args.wifi_ssid) if getattr(args, "no_auto_connect", False)
                    else tr("Home Wi-Fi '{ssid}' saved with automatic connection.", ssid=args.wifi_ssid))
    result_name = values.get("kit_result", plan.action)
    session.say(tr("Done: {result} – Store {version}.", result=tr(RESULTS.get(result_name, result_name)),
                   version=selection.version))
    if values.get("kit_refresh") == "1":
        session.say(tr("Updater brought to generation {generation}.", generation=values.get("kit_bootstrap")))
    session.show_status(values)
    if reboot == "none":
        if plan.restart:
            session.say(tr("Restart the head unit later (Restart button or a normal restart), then open "
                           "Media/Radio → Apps."))
        return True
    return restart(session, reboot, already_requested=values.get("reboot") == "requested")


def choose_reboot(session: Session) -> str:
    choice = session.args.reboot
    if choice == "ask":
        if not session.ui.interactive and not session.ui.assume_yes:
            return "none"
        choice = "ssh" if session.ui.confirm(
            tr("Restart the head unit right after installing? Display and audio go off for about 3 minutes.")) else "no"
    return "none" if choice == "no" else choice


def restart(session: Session, method: str, already_requested: bool = False) -> bool:
    v = session.vehicle
    requested_at = time.time()
    used = "ssh" if already_requested else None
    if not used and method in ("ssh", "auto") and v.banner:
        session.say(tr("Restarting the head unit over SSH (clean shutdown) …"))
        if session.run(scripts.build(scripts.REBOOT)).values.get("reboot") == "requested":
            used = "ssh"
        elif method == "ssh":
            session.say(tr("The restart request over SSH failed."))
            return False
    if not used and method in ("enet", "auto"):
        if not v.gateway:
            session.say(tr("No vehicle gateway found for a restart over ENET."))
            return False
        if v.banner:
            session.run(scripts.build(scripts.SYNC), echo=False)
        session.say(tr("Restarting the head unit over ENET diagnostics (ECUReset, hard reset) …"))
        outcome = hsfz.ecu_reset(v.gateway, source=v.source, interface=v.interface, timeout=5)
        session.say(tr("ECUReset answer: {outcome}", outcome=outcome))
        if outcome.startswith(("refused", "unexpected")):
            return False
        used = "enet"
    if not used:
        session.say(tr("No restart path available."))
        return False
    session.report["restart"] = used
    if session.target:
        remote.close(session.target)
    return wait_and_verify(session, requested_at)


def wait_and_verify(session: Session, requested_at: float) -> bool:
    v, args = session.vehicle, session.args
    if not v.hu:
        session.say(tr("Restart requested. No SSH address known to follow the start."))
        return True
    session.say(tr("Waiting for the head unit to come back (a few minutes) …"))
    time.sleep(15)
    deadline = time.time() + args.boot_timeout
    while time.time() < deadline:
        if netif.ssh_banner(v.hu, args.port, v.source, v.interface, timeout=3):
            break
        time.sleep(5)
    else:
        session.say(tr("The head unit did not answer on SSH in time. Check the display and run Verify later."))
        return False
    return verify(session, requested_at)


def verify(session: Session, requested_at: float | None = None) -> bool:
    session.say(tr("Checking that iDrive loads the Store …"))
    status = session.run(scripts.build(scripts.VERIFY), [str(session.args.hmi_wait)], echo=False).values
    if "uid" not in status:
        session.say(tr("No status received over SSH."))
        return False
    if requested_at is not None:
        uptime = int(status.get("uptime_s") or 0)
        if uptime > time.time() - requested_at + 60:
            session.say(tr("Warning: head-unit uptime is {uptime} s; it does not seem to have restarted.", uptime=uptime))
    session.show_status(status)
    while (not status.get("plugin_loaded") or status.get("updater_trial")) and \
            session.ui.pause(tr("Open Media/Radio → Apps on iDrive so the Store loads and confirms itself.")):
        status = session.run(scripts.build(scripts.VERIFY), ["20"], echo=False).values
        session.show_status(status)
    session.report["verify"] = {k: v for k, v in status.items() if not k.startswith("wifi")}
    if status.get("updater_trial"):
        session.say(tr("The new Store version is on trial: open Media/Radio → Apps once to confirm it. "
                       "Otherwise the next start returns to the previous version."))
        return False
    if status.get("plugin_loaded"):
        session.say(tr("OK: iDrive runs Store {version}.", version=status.get("active_version") or ""))
        return True
    session.say(tr("The Store plugin is not loaded yet. Open Media/Radio → Apps; if it is missing, collect logs."))
    return False


def cmd_reboot(session: Session) -> bool:
    method = session.args.method
    session.discover(need_ssh=method == "ssh")
    session.say(tr("WARNING: the head unit restarts now; display and audio go off. Park the car first."))
    if not session.ui.confirm(tr("Restart the head unit?")):
        raise Abort(tr("Cancelled."))
    return restart(session, method)


def cmd_verify(session: Session) -> bool:
    session.discover()
    return verify(session)


def cmd_wifi(session: Session) -> bool:
    session.discover()
    ssid = session.args.ssid or session.ui.ask(tr("Wi-Fi network name (SSID): "))
    if not ssid:
        raise Abort(tr("No network name given."))
    profile = wifi_profile(session, ssid)
    result = session.run(scripts.wifi_script(), stdin=profile)
    if result.values.get("done") != "ok":
        session.say(tr("FAILED: {reason}", reason=result.values.get("error")
                       or tr("SSH exit code {code}", code=result.returncode)))
        return False
    session.say(tr("Saved '{ssid}'. The car connects at the next iDrive start when the network is in range.", ssid=ssid)
                if session.args.no_auto_connect else
                tr("Saved '{ssid}' with automatic connection. The car connects at the next iDrive start when the network "
                   "is in range.", ssid=ssid))
    return True


def cmd_logs(session: Session) -> bool:
    session.discover()
    result = session.run(scripts.build(scripts.LOGS), echo=False)
    folder = session.dir / "support"
    folder.mkdir(exist_ok=True)
    path = folder / f"{session.started}-support.txt"
    status = {k: v for k, v in result.values.items() if not k.startswith("wifi")}
    lines = [f"EntryNav2 Store installer {__version__}, {session.started}", "", "[status]"]
    lines += [f"{k}={v}" for k, v in status.items()]
    for block in ("journal", "files"):
        lines += ["", f"[{block}]"] + result.blocks.get(block, [])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    session.say(tr("Support file written: {path}", path=path))
    session.say(tr("Read it before sharing: it contains head-unit logs and file listings, no Wi-Fi names or keys."))
    return "uid" in result.values


def cmd_forget_password(session: Session) -> bool:
    session.discover()
    keystore.delete(session.account)
    session.say(tr("Removed a saved password for {account}, if there was one.", account=session.account))
    return True


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="entry-store-installer", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    common = argparse.ArgumentParser(add_help=False)
    net = common.add_argument_group("connection")
    net.add_argument("--host", help="head-unit address (default: found automatically)")
    net.add_argument("--gateway", help="vehicle gateway address for ENET diagnostics (default: found automatically)")
    net.add_argument("--source", help="local address of the ENET adapter")
    net.add_argument("--interface", help="ENET adapter name, e.g. en7 (macOS) or eth1 (Linux)")
    net.add_argument("--user", default="root")
    net.add_argument("--port", type=int, default=22)
    net.add_argument("--identity", help="SSH private key file instead of a password")
    net.add_argument("--ssh", help="path of the OpenSSH client")
    net.add_argument("--ssh-option", action="append", metavar="OPTION", help="extra ssh -o option, repeatable")
    remember = net.add_mutually_exclusive_group()
    remember.add_argument("--remember-password", dest="remember_password", action="store_true", default=None,
                          help="save the root password in the system's credential store")
    remember.add_argument("--no-remember-password", dest="remember_password", action="store_false")
    common.add_argument("--yes", action="store_true", help="answer yes to confirmations (not to passwords)")
    timing = argparse.ArgumentParser(add_help=False)
    timing.add_argument("--boot-timeout", type=int, default=480, help="seconds to wait for the restart")
    timing.add_argument("--hmi-wait", type=int, default=180, help="seconds to wait for iDrive to load the Store")
    release = argparse.ArgumentParser(add_help=False)
    group = release.add_argument_group("release")
    group.add_argument("--store-version", dest="version", metavar="X.Y.Z",
                       help="install this version instead of the newest (going back must be chosen this way)")
    group.add_argument("--release-dir", help="use a downloaded release folder instead of GitHub")
    group.add_argument("--base-kit", help="use a local base kit (.tar.gz with .sig next to it)")
    group.add_argument("--allow-unsigned-kit", action="store_true", help=argparse.SUPPRESS)
    group.add_argument("--any-firmware", action="store_true",
                       help="allow firmware builds the kit was not tested with (loader checks still run)")
    commands = p.add_subparsers(dest="command")
    commands.add_parser("gui", help="open the graphical installer (default without arguments)")
    commands.add_parser("discover", parents=[common], help="find the ENET adapter, gateway and head unit")
    commands.add_parser("versions", parents=[common], help="list the Store versions that can be installed")
    commands.add_parser("status", parents=[common], help="show what is installed")
    commands.add_parser("check", parents=[common, release], help="run all checks without changing anything")
    install = commands.add_parser("install", parents=[common, release, timing],
                                  help="install or update the Store, optionally save Wi-Fi and restart")
    install.add_argument("--wifi-ssid", help="also save this home Wi-Fi network (asks for its password)")
    install.add_argument("--no-auto-connect", action="store_true", help="save Wi-Fi without automatic connection")
    install.add_argument("--reboot", choices=("ask", "ssh", "enet", "auto", "no"), default="ask")
    reboot = commands.add_parser("reboot", parents=[common, timing], help="restart the head unit")
    reboot.add_argument("--method", choices=("auto", "ssh", "enet"), default="auto",
                        help="ssh: clean restart (tried first by auto); enet: diagnostic hard reset")
    commands.add_parser("verify", parents=[common, timing], help="check that iDrive loaded the Store")
    wifi_cmd = commands.add_parser("wifi", parents=[common], help="save a home Wi-Fi network on the head unit")
    wifi_cmd.add_argument("--ssid", help="network name (asked if missing)")
    wifi_cmd.add_argument("--no-auto-connect", action="store_true")
    commands.add_parser("logs", parents=[common], help="collect a support file")
    commands.add_parser("forget-password", parents=[common], help="remove a saved root password")
    return p


DEFAULTS = {"boot_timeout": 480, "hmi_wait": 180, "version": None, "release_dir": None, "base_kit": None,
            "allow_unsigned_kit": False, "any_firmware": False, "wifi_ssid": None, "no_auto_connect": False,
            "reboot": "ask", "remember_password": None, "password": None, "wifi_password": None}


def complete(args):
    for name, value in DEFAULTS.items():
        if not hasattr(args, name):
            setattr(args, name, value)
    return args


HANDLERS = {"discover": cmd_discover, "versions": cmd_versions, "status": cmd_status,
            "check": lambda s: install_like(s, "check"), "install": lambda s: install_like(s, "install"),
            "reboot": cmd_reboot, "verify": cmd_verify, "wifi": cmd_wifi, "logs": cmd_logs,
            "forget-password": cmd_forget_password}


def execute(session: Session) -> bool:
    """Run the session's command; report problems through its UI."""
    ok = False
    try:
        ok = HANDLERS[session.args.command](session)
    except Abort as exc:
        session.say(str(exc))
    except (releases.ReleaseError, remote.SshError, ValueError, OSError) as exc:
        session.say(tr("Error: {error}", error=tr(str(exc))))
    except KeyboardInterrupt:
        session.say(tr("Interrupted."))
    finally:
        session.close()
        path = session.save_report(ok)
        session.ui.say(tr("Report: {path}", path=path))
    return ok


def main(argv: list[str] | None = None) -> int:
    if os.environ.get(askpass.ENV_PORT):
        return askpass.client_main(sys.argv[1:] if argv is None else argv)
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] == "gui":
        from . import gui
        return gui.main()
    args = complete(parser().parse_args(argv))
    if not args.command:
        parser().print_help()
        return 2
    return 0 if execute(Session(args)) else 1
