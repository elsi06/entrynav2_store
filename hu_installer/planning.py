"""Explain in advance what the base kit's install.sh will do on this head unit.

install.sh decides again on the unit; this preview lets the user confirm the
right thing and blocks obvious mismatches before anything is transferred."""
from __future__ import annotations

import dataclasses

from .i18n import tr
from .releases import BaseKit, version_key

BRIDGE = "/var/local/data/entry-store/updater/current"


@dataclasses.dataclass
class Plan:
    action: str  # fresh | integrate | update | staged | current | blocked
    text: str
    errors: list[str]
    warnings: list[str]
    downgrade: bool = False
    bootstrap: bool = False  # the installed updater is older than the kit's and gets replaced

    @property
    def changes(self) -> bool:
        return self.restart or self.bootstrap

    @property
    def restart(self) -> bool:
        """Only a new or staged plugin needs an iDrive start; the updater is used as it is."""
        return self.action in ("fresh", "integrate", "update")


def preview(status: dict[str, str], version: str, kit: BaseKit, allow_older: bool = False,
            any_firmware: bool = False) -> Plan:
    errors: list[str] = []
    warnings: list[str] = []
    if status.get("uid") != "0":
        errors.append(tr("The SSH user is not root."))
    if status.get("arch") != "armv7l":
        errors.append(tr("Unexpected head-unit architecture {arch}.", arch=repr(status.get("arch"))))
    firmware = status.get("firmware", "")
    if firmware not in kit.firmware:
        message = tr("Firmware {firmware} is not among the builds tested with this kit ({tested}).",
                     firmware=firmware or "?", tested=", ".join(kit.firmware))
        (warnings if any_firmware else errors).append(message)
    if version_key(version) < version_key(kit.min_version):
        errors.append(tr("Store {version} is older than {minimum}, the oldest version the kit supports.",
                         version=version, minimum=kit.min_version))
    store = status.get("store", "absent")
    current = status.get("current_link", "")
    installed = status.get("slot_a_version", "") if current == "slots/A" else status.get("active_version", "")
    downgrade = bool(installed) and installed != version and version_key(version) < version_key(installed)
    if downgrade and not allow_older:
        errors.append(tr("Store {installed} is installed. Going back to {version} must be selected explicitly.",
                         installed=installed, version=version))
    if store == "absent":
        action, text = "fresh", tr("Install Store {version} with signed updates", version=version)
    elif store != "present":
        action, text = "blocked", tr("Unexpected /opt/entry-store")
        errors.append(tr("The Store directory is not a plain directory."))
    elif current == "slots/A":
        action = "integrate"
        text = tr("Add signed updates to Store {installed}", installed=installed) + (
            "" if installed == version else tr(" and stage {version}", version=version))
    elif current == BRIDGE:
        if status.get("updater_trial"):
            action, text = "blocked", tr("A Store update is on trial")
            errors.append(tr("A Store update is on trial: open Media/Radio → Apps once on iDrive, then retry."))
        elif status.get("updater_pending"):
            action, text = "staged", tr("An update is already staged; restart the head unit to try it")
        elif installed == version:
            action, text = "current", tr("Store {version} is installed; verify its files", version=version)
        else:
            action = "update"
            text = tr("Stage Store {version} next to {installed}; it starts on trial at the next iDrive start",
                      version=version, installed=installed)
    else:
        action, text = "blocked", tr("Unknown Store layout")
        errors.append(tr("Unexpected active Store link {link}.", link=repr(current)))
    if downgrade:
        text += tr(" (going back to an older version)")
    installed_generation = status.get("bootstrap_generation") or "1"
    installed_generation = int(installed_generation) if installed_generation.isdigit() else 1
    bootstrap = action in ("update", "staged", "current") and kit.generation > installed_generation
    if bootstrap:
        text += tr("; update the updater from generation {old} to {new}", old=installed_generation, new=kit.generation)
    return Plan(action if not errors else "blocked", text, errors, warnings, downgrade, bootstrap and not errors)
