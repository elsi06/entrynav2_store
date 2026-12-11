"""German or English, following the computer's language.

Texts are written in English in the code and looked up here; ENTRY_STORE_LANG=de or en
overrides the detected language. Technical details from the head unit stay as they are."""
from __future__ import annotations

import locale
import os
import subprocess
import sys

_language: str | None = None


def detect() -> str:
    for name in ("ENTRY_STORE_LANG", "LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = os.environ.get(name, "")
        if value and value not in ("C", "POSIX") and not value.startswith("C."):
            return "de" if value.lower().startswith("de") else "en"
    try:
        if sys.platform == "win32":
            import ctypes
            # Primary language ID of the Windows display language; 0x07 is German.
            return "de" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x07 else "en"
        if sys.platform == "darwin":
            # An app started from Finder gets no LANG; ask for the first preferred language.
            out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                                 text=True, timeout=3).stdout
            first = out.replace("(", "").replace('"', "").strip().split(",")[0].strip()
            return "de" if first.lower().startswith("de") else "en"
        code = locale.getlocale()[0] or ""
        return "de" if code.lower().startswith("de") else "en"
    except (OSError, AttributeError, ValueError, subprocess.SubprocessError):
        return "en"


def language() -> str:
    global _language
    if _language is None:
        _language = detect()
    return _language


def use(name: str) -> None:
    """Fix the language, for tests or an explicit choice."""
    global _language
    _language = "de" if name == "de" else "en"


def tr(message: str, /, **values) -> str:
    template = GERMAN.get(message, message) if language() == "de" else message
    return template.format(**values) if values else template


GERMAN = {
    # ---- console prompts -----------------------------------------------------------
    "{question} -> yes (--yes)": "{question} -> ja (--yes)",
    "{question} Needs an answer: run interactively or pass --yes.":
        "{question} Braucht eine Antwort: interaktiv starten oder --yes angeben.",
    "{question} Type '{word}' to continue: ": "{question} Zum Fortfahren '{word}' eingeben: ",
    "{question} [y/N] ": "{question} [j/N] ",
    "{prompt} Press Enter when done (or type q): ": "{prompt} Danach Enter drücken (oder q eingeben): ",
    # ---- discovery -----------------------------------------------------------------
    "ENET adapter      {source}": "ENET-Adapter      {source}",
    " on {interface}": " an {interface}",
    "                  ({count} link-local adapters; pass --source to pick another)":
        "                  ({count} Adapter mit 169.254.x.x; mit --source einen anderen wählen)",
    "No network adapter with a 169.254.x.x address found. Connect the ENET cable, switch the ignition on, "
    "leave the adapter on automatic IP (DHCP) and wait up to a minute.":
        "Kein Netzwerkadapter mit einer Adresse 169.254.x.x gefunden. ENET-Kabel anschließen, Zündung "
        "einschalten, den Adapter auf automatische IP-Adresse (DHCP) lassen und bis zu einer Minute warten.",
    "Vehicle gateway   {gateway}": "Fahrzeug-Gateway  {gateway}",
    "no answer": "keine Antwort",
    "Head unit (ENET)  answers diagnostics": "Head Unit (ENET)  antwortet auf Diagnose",
    "Head unit (ENET)  no diagnostic answer": "Head Unit (ENET)  keine Diagnoseantwort",
    "Head unit (SSH)   {address} ({banner})": "Head Unit (SSH)   {address} ({banner})",
    "Head unit (SSH)   {address} does not answer yet": "Head Unit (SSH)   {address} antwortet noch nicht",
    "Head unit (SSH)   not found (tried {tried})": "Head Unit (SSH)   nicht gefunden (versucht: {tried})",
    "SSH on the head unit must already be enabled and you need its root login; this installer does not unlock SSH.":
        "SSH muss auf der Head Unit bereits freigeschaltet sein, und Sie brauchen das Root-Passwort; "
        "dieser Installer schaltet SSH nicht frei.",
    "The head unit's SSH service is not reachable. {hint} If you know its address, pass --host.":
        "Die Head Unit ist über SSH nicht erreichbar. {hint} Ist ihre Adresse bekannt, mit --host angeben.",
    "No head-unit address known.": "Keine Adresse der Head Unit bekannt.",
    # ---- password ------------------------------------------------------------------
    "Root password of the head unit ({host}): ": "Root-Passwort der Head Unit ({host}): ",
    "Login refused. Check the root password.": "Anmeldung abgelehnt. Bitte das Root-Passwort prüfen.",
    "in Windows Credential Manager": "in der Windows-Anmeldeinformationsverwaltung",
    "in the macOS keychain": "im macOS-Schlüsselbund",
    "in the system keyring": "im Schlüsselbund des Systems",
    "Save the password {store} for next time?": "Passwort für das nächste Mal {store} speichern?",
    "Password saved {store}.": "Passwort {store} gespeichert.",
    # ---- status --------------------------------------------------------------------
    "Reading head-unit state over SSH …": "Lese den Zustand der Head Unit über SSH …",
    "SSH login failed or was refused": "SSH-Anmeldung fehlgeschlagen oder abgelehnt",
    "no status received": "kein Zustand empfangen",
    "{detail} (exit code {code}).": "{detail} (Exit-Code {code}).",
    "Backup of current links and service files: {path}-*": "Sicherung der Links und Dienstdateien: {path}-*",
    "Firmware          {firmware}  (root {mode}, /opt free {free} MiB)":
        "Firmware          {firmware}  (Root {mode}, /opt frei {free} MiB)",
    "not installed": "nicht installiert",
    "{version} active": "{version} aktiv",
    ", plugin link {link}": ", Plugin-Link {link}",
    "missing": "fehlt",
    ", signed updates on": ", signierte Updates an",
    ", no signed updates": ", keine signierten Updates",
    ", updater generation {generation}": ", Updater-Generation {generation}",
    ", update on trial": ", Update im Probelauf",
    ", update staged": ", Update bereitgelegt",
    "Store             {store}": "Store             {store}",
    "running (pid {pid})": "läuft (PID {pid})",
    "not running": "läuft nicht",
    ", Store plugin loaded": ", Store-Plugin geladen",
    "iDrive (HMI)      {hmi}": "iDrive (HMI)      {hmi}",
    "Home Wi-Fi        {networks}": "Heim-WLAN         {networks}",
    "no saved network": "kein gespeichertes Netz",
    "Warning: head-unit clock is off by {days} days; HTTPS downloads fail until it is correct "
    "(GPS fix or time sync).":
        "Warnung: Die Uhr der Head Unit geht {days} Tage falsch; HTTPS-Downloads scheitern, bis sie "
        "stimmt (GPS-Empfang oder Zeitabgleich).",
    # ---- releases ------------------------------------------------------------------
    "Store release     {version} from {folder} (signature OK)": "Store-Version     {version} aus {folder} (Signatur OK)",
    "Release list unavailable ({error}); using downloaded releases.":
        "Versionsliste nicht abrufbar ({error}); nutze bereits geladene Versionen.",
    "Store {version} is not published. Available: {available}":
        "Store {version} ist nicht veröffentlicht. Verfügbar: {available}",
    "No Store release available: connect this computer to the internet once.":
        "Keine Store-Version verfügbar: Diesen Computer einmal mit dem Internet verbinden.",
    "Store {version} is not downloaded. Available offline: {available}":
        "Store {version} ist nicht heruntergeladen. Offline verfügbar: {available}",
    "Store release     {version} (newest), signature OK": "Store-Version     {version} (neueste), Signatur OK",
    "Store release     {version} (newest is {latest}), signature OK":
        "Store-Version     {version} (neueste ist {latest}), Signatur OK",
    "Warning: using an unsigned local base kit.": "Warnung: Nutze ein unsigniertes lokales Basis-Kit.",
    "{name}.sig not found next to the base kit (or pass --allow-unsigned-kit).":
        "{name}.sig fehlt neben dem Basis-Kit (oder --allow-unsigned-kit angeben).",
    "Base kit          firmware {firmware}, Store {version} or newer":
        "Basis-Kit         Firmware {firmware}, Store {version} oder neuer",
    "Downloading {item}": "Lade {item} herunter",
    # ---- Wi-Fi ---------------------------------------------------------------------
    "Wi-Fi password for '{ssid}' (not shown): ": "WLAN-Passwort für '{ssid}' (wird nicht angezeigt): ",
    "The Wi-Fi password is read from the keyboard; run interactively.":
        "Das WLAN-Passwort wird über die Tastatur eingegeben; interaktiv starten.",
    "Repeat the password: ": "Passwort wiederholen: ",
    "Passwords differ, try again.": "Die Passwörter unterscheiden sich, bitte erneut eingeben.",
    "No valid Wi-Fi password entered.": "Kein gültiges WLAN-Passwort eingegeben.",
    "The network name must be 1 to 32 bytes long": "Der Netzwerkname muss 1 bis 32 Bytes lang sein",
    "The Wi-Fi password must be 8 to 63 printable ASCII characters":
        "Das WLAN-Passwort muss aus 8 bis 63 druckbaren ASCII-Zeichen bestehen",
    # ---- versions ------------------------------------------------------------------
    "Release list unavailable: {error}": "Versionsliste nicht abrufbar: {error}",
    "newest": "neueste",
    "manual": "manuell",
    "downloaded": "heruntergeladen",
    "base kit": "Basis-Kit",
    # ---- install -------------------------------------------------------------------
    "Plan              {text}": "Plan              {text}",
    "Warning: {text}": "Warnung: {text}",
    "Blocked: {text}": "Blockiert: {text}",
    "Nothing to install; checking files.": "Nichts zu installieren; prüfe die Dateien.",
    "WARNING: Installing can make iDrive unusable. Park the car, keep the ignition on and a":
        "WARNUNG: Die Installation kann iDrive unbrauchbar machen. Auto parken, Zündung an lassen und",
    "battery charger connected. You use this software at your own risk: {link}":
        "ein Ladegerät anschließen. Die Nutzung erfolgt auf eigenes Risiko: {link}",
    "Install now?": "Jetzt installieren?",
    "Cancelled. Nothing was changed.": "Abgebrochen. Es wurde nichts geändert.",
    "Transferring and checking on the head unit …": "Übertrage und prüfe auf der Head Unit …",
    "{step} failed": "{step} fehlgeschlagen",
    "SSH exit code {code}": "SSH-Exit-Code {code}",
    "FAILED: {reason}. See the output above; the root filesystem mode is restored.":
        "FEHLGESCHLAGEN: {reason}. Details stehen oben; das Root-Dateisystem ist wieder wie vorher eingehängt.",
    "Checks passed. Nothing was changed.": "Prüfung bestanden. Es wurde nichts geändert.",
    "Home Wi-Fi '{ssid}' saved with automatic connection.": "Heim-WLAN '{ssid}' gespeichert, verbindet automatisch.",
    "Home Wi-Fi '{ssid}' saved.": "Heim-WLAN '{ssid}' gespeichert.",
    "Done: {result} – Store {version}.": "Fertig: {result} – Store {version}.",
    "installed": "installiert",
    "signed updates added": "signierte Updates eingerichtet",
    "update staged": "Update bereitgelegt",
    "update was already staged": "Update war schon bereitgelegt",
    "files verified": "Dateien geprüft",
    "Updater brought to generation {generation}.": "Updater auf Generation {generation} gebracht.",
    "Restart the head unit later (Restart button or a normal restart), then open Media/Radio → Apps.":
        "Die Head Unit später neu starten (Schaltfläche Neu starten oder normaler Neustart), dann "
        "Media/Radio → Apps öffnen.",
    "Restart the head unit right after installing? Display and audio go off for about 3 minutes.":
        "Head Unit direkt nach der Installation neu starten? Bildschirm und Ton gehen für etwa 3 Minuten aus.",
    # ---- restart and verify ----------------------------------------------------------
    "Restarting the head unit over SSH (clean shutdown) …": "Starte die Head Unit über SSH neu (sauberes Herunterfahren) …",
    "The restart request over SSH failed.": "Der Neustart über SSH ist fehlgeschlagen.",
    "No vehicle gateway found for a restart over ENET.": "Kein Fahrzeug-Gateway für einen Neustart über ENET gefunden.",
    "Restarting the head unit over ENET diagnostics (ECUReset, hard reset) …":
        "Starte die Head Unit über ENET-Diagnose neu (ECUReset, harter Reset) …",
    "ECUReset answer: {outcome}": "Antwort auf ECUReset: {outcome}",
    "No restart path available.": "Kein Weg für einen Neustart verfügbar.",
    "Restart requested. No SSH address known to follow the start.":
        "Neustart angefordert. Ohne bekannte SSH-Adresse kann der Start nicht verfolgt werden.",
    "Waiting for the head unit to come back (a few minutes) …": "Warte, bis die Head Unit wieder da ist (einige Minuten) …",
    "The head unit did not answer on SSH in time. Check the display and run Verify later.":
        "Die Head Unit hat nicht rechtzeitig über SSH geantwortet. Bildschirm prüfen und später Start prüfen wählen.",
    "Checking that iDrive loads the Store …": "Prüfe, ob iDrive den Store lädt …",
    "No status received over SSH.": "Kein Zustand über SSH empfangen.",
    "Warning: head-unit uptime is {uptime} s; it does not seem to have restarted.":
        "Warnung: Die Head Unit läuft seit {uptime} s; sie scheint nicht neu gestartet zu sein.",
    "Open Media/Radio → Apps on iDrive so the Store loads and confirms itself.":
        "Im iDrive Media/Radio → Apps öffnen, damit der Store lädt und sich bestätigt.",
    "The new Store version is on trial: open Media/Radio → Apps once to confirm it. "
    "Otherwise the next start returns to the previous version.":
        "Die neue Store-Version läuft im Probelauf: Einmal Media/Radio → Apps öffnen, um sie zu bestätigen. "
        "Sonst kehrt der nächste Start zur vorherigen Version zurück.",
    "OK: iDrive runs Store {version}.": "OK: iDrive läuft mit Store {version}.",
    "The Store plugin is not loaded yet. Open Media/Radio → Apps; if it is missing, collect logs.":
        "Das Store-Plugin ist noch nicht geladen. Media/Radio → Apps öffnen; fehlt es, eine Supportdatei erstellen.",
    "WARNING: the head unit restarts now; display and audio go off. Park the car first.":
        "WARNUNG: Die Head Unit startet jetzt neu; Bildschirm und Ton gehen aus. Vorher das Auto parken.",
    "Restart the head unit?": "Head Unit neu starten?",
    "Cancelled.": "Abgebrochen.",
    # ---- Wi-Fi, logs, password commands -----------------------------------------------
    "Wi-Fi network name (SSID): ": "WLAN-Name (SSID): ",
    "No network name given.": "Kein Netzwerkname angegeben.",
    "FAILED: {reason}": "FEHLGESCHLAGEN: {reason}",
    "Saved '{ssid}' with automatic connection. The car connects at the next iDrive start when the network "
    "is in range.":
        "'{ssid}' gespeichert, verbindet automatisch. Das Auto verbindet sich beim nächsten iDrive-Start, "
        "wenn das Netz in Reichweite ist.",
    "Saved '{ssid}'. The car connects at the next iDrive start when the network is in range.":
        "'{ssid}' gespeichert. Das Auto verbindet sich beim nächsten iDrive-Start, wenn das Netz in "
        "Reichweite ist.",
    "Support file written: {path}": "Supportdatei geschrieben: {path}",
    "Read it before sharing: it contains head-unit logs and file listings, no Wi-Fi names or keys.":
        "Vor dem Weitergeben lesen: Sie enthält Protokolle und Dateilisten der Head Unit, keine WLAN-Namen "
        "oder Schlüssel.",
    "Removed a saved password for {account}, if there was one.":
        "Gespeichertes Passwort für {account} entfernt, falls vorhanden.",
    "Error: {error}": "Fehler: {error}",
    "Interrupted.": "Unterbrochen.",
    "Report: {path}": "Bericht: {path}",
    # ---- plan (planning.py) -----------------------------------------------------------
    "The SSH user is not root.": "Der SSH-Benutzer ist nicht root.",
    "Unexpected head-unit architecture {arch}.": "Unerwartete Architektur der Head Unit: {arch}.",
    "Firmware {firmware} is not among the builds tested with this kit ({tested}).":
        "Firmware {firmware} gehört nicht zu den mit diesem Kit getesteten Versionen ({tested}).",
    "Store {version} is older than {minimum}, the oldest version the kit supports.":
        "Store {version} ist älter als {minimum}, die älteste Version, die das Kit unterstützt.",
    "Store {installed} is installed. Going back to {version} must be selected explicitly.":
        "Store {installed} ist installiert. Die Rückkehr zu {version} muss ausdrücklich gewählt werden.",
    "Install Store {version} with signed updates": "Store {version} mit signierten Updates installieren",
    "Unexpected /opt/entry-store": "Unerwartetes /opt/entry-store",
    "The Store directory is not a plain directory.": "Das Store-Verzeichnis ist kein normales Verzeichnis.",
    "Add signed updates to Store {installed}": "Signierte Updates für Store {installed} einrichten",
    " and stage {version}": " und {version} bereitlegen",
    "A Store update is on trial": "Ein Store-Update läuft im Probelauf",
    "A Store update is on trial: open Media/Radio → Apps once on iDrive, then retry.":
        "Ein Store-Update läuft im Probelauf: Einmal im iDrive Media/Radio → Apps öffnen, dann erneut versuchen.",
    "An update is already staged; restart the head unit to try it":
        "Ein Update ist schon bereitgelegt; die Head Unit neu starten, um es zu testen",
    "Store {version} is installed; verify its files": "Store {version} ist installiert; Dateien prüfen",
    "Stage Store {version} next to {installed}; it starts on trial at the next iDrive start":
        "Store {version} neben {installed} bereitlegen; startet beim nächsten iDrive-Start im Probelauf",
    "Unknown Store layout": "Unbekannter Store-Aufbau",
    "Unexpected active Store link {link}.": "Unerwarteter aktiver Store-Link {link}.",
    " (going back to an older version)": " (Rückkehr zu einer älteren Version)",
    "; update the updater from generation {old} to {new}": "; Updater von Generation {old} auf {new} aktualisieren",
    # ---- window (gui.py) --------------------------------------------------------------
    "Install": "Installieren",
    "Installing can make iDrive unusable. Park the car, keep the ignition on and a battery charger "
    "connected. You use this software at your own risk.":
        "Die Installation kann iDrive unbrauchbar machen. Auto parken, Zündung an lassen und ein Ladegerät "
        "anschließen. Die Nutzung erfolgt auf eigenes Risiko.",
    "Click OK when done, or Cancel to stop waiting.": "Danach OK klicken, oder Abbrechen, um nicht länger zu warten.",
    "Risk and liability disclaimer": "Risiko- und Haftungshinweis",
    "1  Car": "1  Auto",
    "Park the car, ignition on, battery charger and ENET cable connected.":
        "Auto parken, Zündung an, Ladegerät und ENET-Kabel angeschlossen.",
    "Not searched yet": "Noch nicht gesucht",
    "Find car": "Auto suchen",
    "Address (optional)": "Adresse (optional)",
    "User": "Benutzer",
    "SSH key (optional)": "SSH-Schlüssel (optional)",
    "Remember the root password {store}": "Root-Passwort {store} merken",
    "2  Store version": "2  Store-Version",
    "Loading versions …": "Lade Versionen …",
    "Refresh": "Aktualisieren",
    "The newest version is recommended. Older versions are for going back by hand.":
        "Empfohlen ist die neueste Version. Ältere Versionen sind für eine Rückkehr von Hand.",
    "3  Home Wi-Fi (optional)": "3  Heim-WLAN (optional)",
    "Network name": "Netzwerkname",
    "Password": "Passwort",
    "Connect automatically": "Automatisch verbinden",
    "Only a key derived from the password is sent to the car.":
        "Nur ein aus dem Passwort abgeleiteter Schlüssel wird ans Auto gesendet.",
    "4  Restart after installing": "4  Neustart nach der Installation",
    "Clean restart (recommended)": "Sauberer Neustart (empfohlen)",
    "Hard reset over ENET": "Harter Reset über ENET",
    "Do not restart": "Nicht neu starten",
    "Check only": "Nur prüfen",
    "Status": "Status",
    "Restart now": "Jetzt neu starten",
    "Verify": "Start prüfen",
    "Support file": "Supportdatei",
    "SSH private key": "Privater SSH-Schlüssel",
    "Advanced settings": "Erweiterte Einstellungen",
    "Version list unavailable: {error}": "Versionsliste nicht abrufbar: {error}",
    "{version} – newest (recommended)": "{version} – neueste (empfohlen)",
    "{version} – older, manual": "{version} – älter, manuell",
    "{version} – downloaded earlier": "{version} – früher heruntergeladen",
    "No version found – connect to the internet": "Keine Version gefunden – mit dem Internet verbinden",
    "Enter the Wi-Fi password or clear the network name.":
        "WLAN-Passwort eingeben oder den Netzwerknamen leeren.",
    "Invalid input": "Ungültige Eingabe",
    "Restart": "Neustart",
    "Restart the head unit now? Display and audio go off. Park the car first.":
        "Head Unit jetzt neu starten? Bildschirm und Ton gehen aus. Vorher das Auto parken.",
    "Head unit {address}": "Head Unit {address}",
    "Head unit SSH not reachable": "Head Unit über SSH nicht erreichbar",
    "gateway {gateway}": "Gateway {gateway}",
    "discover": "Auto suchen",
    "install": "Installieren",
    "check": "Nur prüfen",
    "status": "Status",
    "reboot": "Neustart",
    "verify": "Start prüfen",
    "logs": "Supportdatei",
    "This Python has no Tk. Use the command line (entry-store-installer --help) or the released executable, "
    "which includes the graphical installer.":
        "Diesem Python fehlt Tk. Die Kommandozeile nutzen (entry-store-installer --help) oder das "
        "veröffentlichte Programm, das die Fensteroberfläche enthält.",
    "Cannot open a window ({error}). Use the command line: entry-store-installer --help":
        "Kann kein Fenster öffnen ({error}). Kommandozeile nutzen: entry-store-installer --help",
}
