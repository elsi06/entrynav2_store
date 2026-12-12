# Install and update the EntryNav2 Store

This guide walks you step by step through installing the Store with the installer for Windows, macOS and Linux, and through later updates in iDrive.

> [!WARNING]
> Installing or updating can leave iDrive permanently unusable. A repair may need a workshop or a replacement unit, at your own expense. Use at your own risk. Read the [risk and liability disclaimer](../DISCLAIMER.md) first.

## What you need

- A computer with Windows 10 or 11, macOS on a Mac with Apple silicon, or Linux.
- An ENET cable, which connects the OBD port in the footwell to a network plug. If your computer has no network port, also a USB network adapter.
- A battery charger for the car. Installing takes about 10 to 15 minutes including the restart, and the battery must not run low meanwhile.
- SSH on the head unit must already be enabled, and you need its root password. The installer does not unlock SSH.
- Internet on the computer the first time. The installer downloads the Store from GitHub and checks its signature. After that it also works offline, for example in the garage.
- Optional: the name and password of your home Wi-Fi. The car is then connected for updates right after installing.

## 1. Download the installer

Download one file, the one for your computer. Each link always gives the newest installer.

| Your computer | Download |
|---|---|
| Windows 10 or 11 | [EntryNav2-Store-Installer-Windows.exe](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Windows.exe) |
| Mac with an M1, M2, M3 or newer chip | [EntryNav2-Store-Installer-Mac.zip](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Mac.zip), then unzip it with a double-click |
| Mac with an Intel chip | [EntryNav2-Store-Installer-Python.pyz](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Python.pyz), needs Python 3.8 or newer |
| Linux PC | [EntryNav2-Store-Installer-Linux-x64](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Linux-x64) |
| Raspberry Pi or other Linux on ARM | [EntryNav2-Store-Installer-Linux-ARM64](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Linux-ARM64) |

The installer downloads the Store by itself. You need no other file from the releases page.

The programs are not registered with Apple or Microsoft, so the system warns you the first time you start them, as described below.

## 2. Start the installer for the first time

**Windows:** double-click the file. If **Windows protected your PC** appears, click **More info**, then **Run anyway**. If Windows Firewall asks about network access, choose **Allow access**. Otherwise the installer cannot find the car.

**macOS:** drag the unzipped **EntryNav2 Store Installer** app into the Applications folder and double-click it. macOS reports that it cannot verify the app. Click **Done**. Then open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to the message about the app. Confirm with your Mac password. This is needed only the first time. If macOS asks whether the app may accept incoming connections, choose **Allow**.

**Linux:** make the file executable, for example in the file manager under Properties → Permissions, or in a terminal with `chmod +x EntryNav2-Store-Installer-Linux-x64`. Then start it with a double-click or from the terminal.

The installer shows its texts in English, or in German when the computer is set to German.

## 3. Prepare the car

1. Park the car and switch the ignition on. The engine does not need to run.
2. Connect the battery charger.
3. Plug the ENET cable into the OBD port and into the computer.
4. Leave the computer's network settings as they are. The adapter gets an address automatically, which can take up to a minute.

## 4. Install

The window guides you through four sections:

1. **Car:** click **Find car**. After a few seconds the head unit appears, usually with the vehicle identification number. If nothing is found, wait a minute and try again.
2. **Store version:** keep the suggested newest version.
3. **Home Wi-Fi (optional):** enter the network name and password. The password itself never leaves the computer. Only a key derived from it is sent to the car.
4. **Restart after installing:** keep **Clean restart (recommended)**.

Then click **Install**:

- The installer asks for the head unit's **root password**. If you like, it remembers it securely in the computer's password store. To do so, tick **Remember the root password …**.
- It shows what it is going to do and asks you to confirm a warning. Click **OK** to start.
- It transfers and checks everything on the head unit. If a check fails, it changes nothing.
- It restarts the head unit. Display and audio are off for about three minutes. This is normal.
- It then asks you to open **Media/Radio → Apps** in iDrive. This confirms the new version. Only then click **OK** in the installer.

At the end the window shows **OK: iDrive runs Store …**. You can now unplug the ENET cable.

Before every change, the installer saves a backup of the affected settings on the computer.

## 5. Update the Store in the car

Once the Store is installed, you no longer need a computer for updates. You go straight from the installed version to the newest one, without steps in between.

1. Park the car and secure its power supply, for example with the engine running or a charger connected.
2. In iDrive, open **Media/Radio → Apps → Home Wi-Fi** and connect to your home Wi-Fi if the car is not connected yet.
3. Select **Apps → Store settings → Check for updates**.
4. If a newer version exists, **Update store** appears. **Release notes** shows what is new.
5. Select **Update store**, read the notice and choose **Agree and update**. The download runs in the background.
6. When the update is ready, select **Restart iDrive** and choose **Agree and restart**.
7. After the restart, open **Media/Radio → Apps** once. This confirms the new version. Without this step the next start returns to the previous version.

Older Store versions may name some menu entries slightly differently.

You can also update with the installer, the same way as installing: open the window, **Find car**, **Install**.

## If something goes wrong

- **The car is not found:** is the ignition on and the cable firmly plugged in? Wait a minute. On Windows, answer the firewall question with **Allow access**. Under **Advanced settings** you can enter the head unit's address by hand.
- **Login refused:** the root password is wrong. The installer asks again and deletes a remembered wrong password.
- **The head unit's SSH service is not reachable:** SSH is not enabled. This must be done before installing.
- **The Store is missing under Apps after the restart:** select **Verify** in the installer. If that does not help, select **Support file** and share the file with a description of the problem in a [GitHub issue](https://github.com/elsi06/entrynav2_store/issues). It contains no Wi-Fi names or keys. Read it before sharing.
- **Going back to an older version:** choose the older version under **Store version** and click **Install**.
