# EntryNav2 Store

> [!WARNING]
> Installing or modifying this software can brick your head unit. Recovery may require professional service or replacement, at your expense. Provided AS IS; use at your own risk, subject to applicable law. [Read the risk and liability disclaimer](DISCLAIMER.md).

EntryNav2 Store adds home Wi-Fi setup, Android Auto management, and signed Store updates to iDrive. This development version also lets you add a GitHub repository from iDrive and manage its app with the same installer used by the catalog. The first public beta was tested in the EntryEvo emulator for MINI F56 firmware 002.176.001. Store 0.2.0 built from commit `81a44ec` was installed over ENET on a MINI EntryEvo with firmware build `202402191339`. After a full head-unit restart the driver opened **Media/Radio → Apps**. This vehicle check covered first installation and menu startup. [Download the installer](#download)

From Store 0.2.2, connecting to home Wi-Fi enables GitHub access by default for the Store catalog, app installations, and Store and app updates. Change or disable it in **Apps → Home Wi-Fi → Internet access**. [Home Wi-Fi networking](#home-wi-fi-networking)

## Download

Download one file, the installer for your computer. It downloads the Store by itself and guides you through the installation.

| Your computer | Download |
|---|---|
| Windows 10 or 11 | [EntryNav2-Store-Installer-Windows.exe](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Windows.exe) |
| Mac with an M1, M2, M3 or newer chip | [EntryNav2-Store-Installer-Mac.zip](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Mac.zip), then unzip it with a double-click |
| Mac with an Intel chip | [EntryNav2-Store-Installer-Python.pyz](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Python.pyz), needs Python 3.8 or newer |
| Linux PC | [EntryNav2-Store-Installer-Linux-x64](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Linux-x64) |
| Raspberry Pi or other Linux on ARM | [EntryNav2-Store-Installer-Linux-ARM64](https://github.com/elsi06/entrynav2_store/releases/latest/download/EntryNav2-Store-Installer-Linux-ARM64) |

New to this? The [step-by-step install guide](docs/INSTALL-GUIDE.md) covers installing and updating without prior knowledge.

## Install on a parked EntryEvo

### Install with the vehicle installer

The vehicle installer installs the newest signed Store release with signed updates, or brings an existing installation up to it. It runs on Windows 10/11, macOS and Linux and uses the OpenSSH client built into each. Download it [above](#download): the app for Macs with Apple silicon, a single executable for Windows or Linux, or the `.pyz` file for any computer with Python 3.8 or later. The programs are not signed with an Apple or Microsoft certificate; the [install guide](docs/INSTALL-GUIDE.md) shows how to open them the first time. Window and messages follow the computer's language, German or English (`ENTRY_STORE_LANG=de` or `en` overrides it). From a checkout, run `python3 -m hu_installer`. Started without arguments, it opens a window. The same steps are available as commands. SSH on the head unit must already be enabled and you need its root login. The installer does not unlock SSH.

Park the car, switch the ignition on, connect a battery charger and the ENET cable, and leave the network adapter on automatic addressing. In the window, select **Find car**, keep the recommended newest version, optionally enter your home Wi-Fi, and select **Install**. On the command line:

```sh
entry-store-installer discover
entry-store-installer check
entry-store-installer install --wifi-ssid "Home network"
```

The installer downloads the release and the Store base kit from GitHub and checks both signatures against the Store key it carries. It caches them for use without internet. The base kit holds the version-independent part of an installation: the update hook, slot switch, downloader, release key and Wi-Fi helpers. `versions` lists what can be installed. `--store-version 0.2.4` (or the version list in the window) selects an older release by hand. Going back is allowed only this way and never below the base kit's minimum version.

Over SSH the installer reads the head unit's state and saves its current links and HMI service files to a local backup. It then shows the plan. The base kit's `install.sh` verifies the release signature and every file again on the head unit, checks the firmware build and the plugin's libraries, and chooses one of these paths:

- **No Store yet:** installs the release in slot A with signed updates enabled.
- **Initial installation without signed updates** (for example 0.2.0 from the first kit): adds signed updates, then stages the selected release next to the installed one. 0.2.0 goes directly to 0.3.0.
- **Signed updates already enabled:** stages the release in the free slot. At the next iDrive start it runs on trial and is kept once **Media/Radio → Apps** opens. Otherwise the following start returns to the previous version.

Any version can be installed directly over any other, for example 0.2.0 straight to 0.3.0, without the versions in between. A head unit with signed updates enabled also goes straight to the newest release through **Store settings → Update store**, for example 0.2.3 to 0.3.0.

### Keep the updater up to date

The signed update only replaces the Store plugin in its slot. The updater outside the slots, the bootstrap, stays as it was installed: the update hook (`store-update.sh`), the fetcher, the slot switch and the Wi-Fi helpers. Each bootstrap carries a generation number (`/opt/entry-store/bootstrap-generation`; installations without that file count as generation 1). A newer bootstrap reaches the car in two ways:

- **Through iDrive** (from Store 0.3.0): each Store plugin carries the bootstrap it was built with. Once the plugin has passed its trial, the next **Check for updates** brings an older bootstrap up to that generation before checking. The release key, the release URL and the CA bundle are never replaced this way, and the root file system returns to read-only.
- **With the vehicle installer:** every run brings an older bootstrap up to the base kit's generation, the CA bundle included. It keeps the installed release key and URL, and skips the update when the installed updater trusts another Store key.

Raise `hu_store/bootstrap-generation` with every change to the bootstrap files, and keep `store-update.sh` and the slot switch compatible with earlier Store plugins, because a rollback can start an older plugin with the newer bootstrap. For example, `wifi.sh` of generation 2 reports Wi-Fi messages as text keys that Store 0.2.5 and later translate, but writes the earlier German texts while the active Store plugin is older than 0.2.5.

A car jumping across many versions installs the target with the updater it already has, and gets the newer bootstrap only afterwards. Every release therefore has to stay installable by the generation 1 updater: the same signed files, the same MANIFEST format and the same Store key. A release that breaks this needs an intermediate release, or the vehicle installer, for cars still on generation 1.

`check` runs all of this without changing anything. `install` asks for confirmation, runs the checks, makes the change, and checks again. With a Wi-Fi network, it asks for the password twice and saves the network as a home Wi-Fi profile with automatic connection (`--no-auto-connect` turns that off). The WPA key is derived on your computer, so the password itself is never sent, shown or logged. `wifi` saves a network on its own.

After installing, the installer offers a restart, waits for the head unit and checks that iDrive loaded the Store. It asks you to open **Apps** when the Store has not loaded yet or a new version is on trial. `reboot --method ssh` requests a clean restart; the display stays dark for about three minutes. `reboot --method enet` sends the diagnostic ECUReset (`11 01`) through the gateway after a `sync` over SSH where possible. This hard reset skips the orderly shutdown and works even when SSH does not answer. The default `auto` tries SSH first. `verify` repeats the final check, and `logs` writes a support file without Wi-Fi names or keys.

The root password is asked once per run, also on Windows, and handed to each SSH connection through `SSH_ASKPASS` without being written to disk. On request (`--remember-password` or the checkbox in the window) it is saved in Windows Credential Manager, the macOS keychain or the Linux Secret Service, and used from there next time. `forget-password` removes it. An SSH key (`--identity`) needs no password.

Every run writes a JSON report. Reports, backups, support files, the download cache and the pinned SSH host keys (one per VIN) are kept in `%LOCALAPPDATA%\EntryNav2Store` on Windows, `~/Library/Application Support/EntryNav2Store` on macOS and `~/.local/state/entrynav2-store` on Linux. Pass `--host`, `--gateway`, `--source` or `--interface` if automatic detection picks the wrong adapter.

Push a tag such as `installer-v0.1.1` to publish the installer. The workflow builds every program under the names above, attaches `LICENSE`, `DISCLAIMER.md` and `SHA256SUMS`, and records a signed build provenance for each program. It publishes the installer as the repository's latest release, which the download links point to, so create Store releases as prereleases or with `--latest=false`. `gh attestation verify EntryNav2-Store-Installer-Windows.exe --repo elsi06/entrynav2_store` confirms that a download was built by that workflow from this repository. The programs are not signed with an Apple or Microsoft certificate.

The installer and `install.sh` are tested against a simulated gateway and a simulated head-unit file system. Their first run on a car is still to come.

### Manual first installation

Build a fresh image as described below, then package the Store for the matching firmware build. The package contains the ARM plugin, publisher key and Wi-Fi helpers. The vehicle supplies its own HMI, firmware and WLAN binaries.

```sh
python3 hu_store/package_first_install.py artifacts/hu-store/store.ext4 artifacts/hu-store/entrynav2-store-armhf.tar.gz
```

Use your existing authenticated SSH connection to copy the archive to a private temporary directory on the head unit. Compare its SHA-256 digest with the local archive, extract it there, and run the following commands with the vehicle parked and ignition on.

```sh
sh entrynav2-store/first_install.sh check
sh entrynav2-store/first_install.sh install
```

The installer checks the firmware build, all payload hashes and the plugin's shared libraries. It activates the plugin after verifying the installed files and restores the original root mount mode. Repeating the command with the same package verifies the installation. Restart the head unit normally and open **Media/Radio → Apps**. This initial hardware installation keeps the OEM HMI launcher. Install the vehicle updater described below to enable signed slot updates on this hardware. From Store 0.2.3, select **Apps → Android Auto → Check for updates → Install** on the MINI while connected to home Wi-Fi. The Store downloads the archive, checks its digest, publisher signature and file list, then writes the verified Android Auto files under `/opt`. It restores the original read-only root before reporting success. Updates, rollback and removal use the same write protection. ENET and SSH are unnecessary for these operations. Load the installed plugin on the next regular iDrive start. Other apps still require writable installation paths.

### Retrofit the vehicle updater on an existing hardware installation

For the initial 0.2.0 kit on firmware build 202402191339, build the current image and run `python3 hu_store/package_retrofit.py IMAGE updater.tgz`. Copy the kit over the authenticated ENET connection, verify its SHA-256 against the local file, and extract it into a private directory. Run `sh entry-store-updater/install.sh check`, then `sh entry-store-updater/install.sh install` and `systemctl daemon-reload`. The installer restores the original root mount mode before it exits. It leaves the original slot A available under `/opt/entry-store/slots/A`.

The vehicle downloads and verifies the signed release on its persistent noexec data partition. Installing from iDrive briefly makes root writable to copy the verified files into the inactive executable slot under `/opt/entry-store/slots`. The original root mount mode is restored before the next slot is scheduled. The OEM HMI service runs a short preparation hook before its normal executable. Stage a signed release from Store settings, start the HMI normally, then open **Apps** to confirm the trial. If Apps never opens, the next HMI start restores the previous slot. The downloader requires working DHCP DNS and authenticated HTTPS to the configured release channel through the home WLAN.

## Build and open the Store

Use a prepared EntryEvo-Emulator checkout next to this repository, with its ARM toolchain and base image. The builder creates a separate image copy on macOS using APFS.

```sh
python3 hu_store/build_image.py artifacts/hu-store/store.ext4
python3 hu_store/check.py artifacts/hu-store/store.ext4 artifacts/hu-store/app-test
python3 hu_store/check_wifi.py artifacts/hu-store/store.ext4 artifacts/hu-store/wifi-test --menu
```

Use a new output path for each run. The tests drive a temporary disk copy with the emulated iDrive controller and save logs and screenshots. To open the image interactively, run the emulator launcher.

```sh
python3 ../EntryEvo-Emulator/android_auto/persistent_vm.py run artifacts/hu-store/store.ext4
```

### Translate the menus

The layout builders write every label in English. `tools/mini_extensions/texts.tsv` translates them, one column per language, and the build writes the result into each locale file of `MiniExtensions_ALL_Texts.zip`. The head unit then loads the file for its display language. Rows with an `id` and `key` are messages the menus set while they run; the build declares them in a generated `store_texts.h`, and `wifi.sh` reports them as `@key`. To add a language, add a column named after the locale's language, such as `fr` for `fr-FR` and `fr-CA`. An empty cell keeps the English text. `python3 -m unittest hu_store/test_store_texts.py` checks the table.

## Use the iDrive menu

From Store 0.2.5 the menus follow the display language set in iDrive. German and English are translated; other languages show English until a translation is added. This guide names the English controls. Names, versions, network names and publisher texts such as release notes and descriptions appear as published.

Open **Media/Radio → Apps**. Home Wi-Fi setup is available offline from the first boot. Scan for visible WPA-PSK networks, select one, enter its password with the controller, and connect. The menu displays the DHCP address after a successful connection. Open **Home Wi-Fi → Saved networks** to reconnect, enable or disable **Connect automatically** for each network, or delete a profile. Automatic connection is off by default. On HMI startup the Store tries the enabled profiles together. Manually disconnecting pauses reconnection for the rest of the boot. Deleting the active profile also disconnects it. The internet check contacts the GitHub API. Press **BACK** to return one level.

Connect to home Wi-Fi, open an app, then select **Check for updates**. The app screen shows the app's state, such as **Installed**, **Update available** or **Ready to install**, and below it the versions it refers to, for example `1.0.0 → 1.1.0`. Starting with Store 0.2.4 it lists only the controls that apply to the app's current state, with the main action first and focused when the screen opens: **Install** while the app is not installed and a release was found, **Update** only when a newer release is available, **Release notes** after a check, **Restore previous version** while an earlier version is kept, **Delete** while the app is installed and **Delete app data** while it has saved data. **Check for updates** and **Description** are always available. If the app declares permissions, **Install** first opens a screen listing them. Confirm with **Install** or leave with **Cancel**. **Update** shows only permissions the installed version did not have. Deletion works offline. The HMI loads new or updated plugins at its next startup. A Store-managed Android Auto installation also has a **Restart head unit** button at the top of its app screen. While parked, select it and confirm **Agree and restart** to restart the head unit and load the installed version. **Cancel** is selected by default. The Store restarts the whole head unit because restarting only the iDrive interface while Android Auto runs can leave the display black. Store apps keep their settings in a private data directory across updates and removal. Select **Delete app data** to erase it.

For Android Auto the Store reads the latest stable release and its original notes from the upstream GitHub Releases API. The packaged beta 1 previously used two bundled versions. Its Store-managed Android Auto installation is recognized by the new installer. An external installation stays under its existing installer's control. [Android Auto releases](https://github.com/Jiraiya43/EntryNav2-Android-Auto/releases)


## Update the Store

Open **Apps → Store settings → Check for updates** to see the installed version and the signed version offered by the configured source. Store settings is the last entry of the Apps menu. From 0.2.4, **Update store** and **Release notes** appear once a check found a release, and **Update store** only when that release is newer. Open **Release notes** and use the page controls to read longer entries. Press **BACK** to return. The menu indicates when the publisher supplied no notes.

Select **Update store** to download the release into the second installation slot. You can keep using the current menu during the download. Once the Store reports that the update is ready, the next regular HMI start tries the new slot.

Once the signed update is staged, **Update store** changes to **Restart iDrive**. The installed version controls this prompt. Starting with 0.2.3, both **Update store** and **Restart iDrive** show a separate risk notice with **Cancel** selected. Park the vehicle, keep power available and explicitly choose **Agree and update** or **Agree and restart** to proceed. An update can fail and leave iDrive unusable. Display and audio pause during the restart. Canceling a restart leaves the staged update ready for the next regular start. The update from 0.2.2 to 0.2.3 still uses the 0.2.2 prompts.

The startup helper confirms the update after the HMI loads the plugin library from the candidate slot and reports successful integration. If the HMI exits during the trial or confirmation takes more than about 150 seconds, the helper switches back to the previous slot and restarts the HMI. An interrupted trial also reverts at the next boot. Each slot contains the Store plugin, menu, translations, and images. The startup helper, saved network profiles, and installed apps live outside those slots. The signed plugin also carries the Wi-Fi worker used by its menu.

### Publish a Store release

The first prerelease is tagged `v0.1.0-beta.1`. The Store displays the numeric package version `0.1.0`. Beta images use the bundled RSA public key and look for updates at `https://raw.githubusercontent.com/elsi06/entrynav2_store/beta-channel`. Increase the numeric package version for every beta so existing installations can discover it. For example, tag package `0.1.1` as `v0.1.1-beta.1`.

Build with `--export-store-plugin <directory>` to export the plugin. Package and sign it with the publisher's private key. The optional `--notes` argument accepts a UTF-8 text file of up to 8192 bytes.

```sh
python3 hu_store/store_release.py plugin release-assets --version 0.1.0 --signing-key /path/to/private-key.pem --notes release-notes.txt
```

Attach the files in `release-assets/` to the GitHub prerelease under their original names. A stable Store release needs `--latest=false`, because the latest release is the installer that the download links point to. Begin the release text with a line pointing users to the installer, as nobody installs from these files by hand: `**To install or update, you need no file here.** Use the [installer](https://github.com/elsi06/entrynav2_store#download) or **Update store** in iDrive.` Their signed `NOTICE` already carries the project license, its `Required Notice` line and the disclaimer, so `LICENSE` and `DISCLAIMER.md` are not attached separately. Also attach the signed base kit for the vehicle installer, built from the same image and signed with the same key:

```sh
python3 hu_store/package_base_kit.py artifacts/hu-store/store.ext4 entrynav2-store-base.tar.gz --signing-key /path/to/private-key.pem
```

Attach `entrynav2-store-base.tar.gz` and `entrynav2-store-base.tar.gz.sig`. The installer uses the base kit of the newest release that has one. Add `--firmware BUILD` for each further firmware build the kit was tested on and raise `--min-version` when older releases no longer work with the current bootstrap. The packager refuses an image whose bootstrap generation or `store-update.sh` differs from the repository. Publish the signed package files from `release-assets/` at the root of `beta-channel` in one commit. Each installed slot carries the project license and disclaimer in its signed `NOTICE` alongside the third-party notices. For the first release, create that branch with its own history. Before activating an update, the head unit verifies the manifest's RSA signature and each file's SHA-256 digest. Keep the private signing key with the publisher and firmware images in the local lab.

### Release the publisher action

App workflows use `elsi06/entrynav2_store@v1`. After a compatible change to `action.yml` or the publisher reaches `main`, move the `v1` tag to that commit. Use `v2` for a change that breaks existing app workflows.

```sh
git tag -f v1 <commit> && git push -f origin refs/tags/v1
```

### Test updates and rollback

```sh
python3 hu_store/build_self_update_test.py artifacts/store-test.ext4 artifacts/store-packages
python3 hu_store/check_self_update.py artifacts/store-test.ext4 artifacts/store-packages artifacts/self-update-test
python3 hu_store/check_wifi.py artifacts/store-test.ext4 artifacts/store-https-test --store-assets artifacts/store-packages/good
python3 hu_store/build_image.py artifacts/bootstrap-test.ext4 --store-release-url file:///export/store-release --store-version 1.0.0
python3 hu_store/check_bootstrap_refresh.py artifacts/bootstrap-test.ext4 artifacts/bootstrap-refresh-test
```

The test image trusts a temporary lab key. The iDrive test uses locally supplied releases and boots the same private disk copy three times to verify an update and recovery from a broken plugin. The separate Wi-Fi test exercises HTTPS downloads, certificate validation, and a redirect over simulated radios. The bootstrap test marks the image's updater as generation 1 and checks that **Check for updates** in iDrive brings it to the current generation.

## Home Wi-Fi networking

The build uses the helper and native menu from `tools/mini_extensions`. The head unit creates a station named `minihome`. After a successful connection, it stores the derived WPA credential privately under `/var/local/data/mini-extensions`. Disconnecting preserves the profile for future use.

**GitHub access is enabled by default** for new installations and existing Wi-Fi profiles. This mode allows the connectivity check, signed catalog downloads, app installations, and app and Store updates. Catalog refresh requires a signed catalog on the configured `store-catalog` branch. The Store uses the DNS servers supplied by the home router and opens outbound HTTPS to the GitHub addresses needed for each operation, including GitHub release assets. Store and app signature verification remains active.

In **Media/Radio → Apps → Home Wi-Fi → Internet access**, the selected checkbox shows the current mode. **GitHub only (Store and apps)** is the default. Select **Full internet access** to allow general outbound IPv4 traffic through the home Wi-Fi. Clear the selected checkbox to turn Store internet access off. This setting applies to all saved home networks and survives disconnects and head unit restarts. Network permissions take effect while home Wi-Fi is connected. The Store uses the DHCP-provided DNS servers directly. The system-wide resolver configuration stays with the vehicle. The full-access option does not open inbound connections or enable forwarding.

To enter a Wi-Fi key, select **Passwort eingeben**, use the native MINI text input, and confirm with **OK**. **Passwort anzeigen** displays the newly entered password for review before connecting. For a saved network, select **Verbinden** to reuse the stored credential.

Certificate checks require a valid system clock. By default the builder takes the public CA bundle from `/etc/ssl/cert.pem`. Use `--ca-bundle` to supply another PEM bundle.

The Wi-Fi test sets up two simulated radios, a WPA2 access point, DHCP, and a local HTTPS endpoint. It exercises certificate rejection and acceptance, disconnection, and reconnection. Use `--menu` to drive the native interface and `--github` to enable outbound QEMU networking for an additional public GitHub request. The prepared Wi-Fi modules and station packages come from the adjacent emulator checkout. Interactive network discovery requires an access point visible to the emulated radio.

## How app installation works

Each catalog entry has an app ID, a source repository, and a trusted publisher key. A format adapter discovers releases and verifies what that publisher signed. It passes a verified version and payload to the shared installer. The installer binds the app ID to its source, stages files away from the running version, and switches the active link after staging succeeds. Both formats use the same install, update, version-comparison, and removal operations. Updating requires a newer version. Removing an app cleans up its managed files and links while preserving user data outside its installation directory.

#### Roll back an app update

An update keeps the version it replaces in a second slot, behind a `previous` link next to `active`. Only one previous version is kept. The next update removes the older one before it stages its files, so at most two slots exist at any time. Each slot can hold up to 64 MiB. Staging also stops early if less than 16 MiB would remain free on the installation filesystem.

If an update misbehaves, open the app and select **Restore previous version**. The control appears only while an earlier version is kept. The installer switches the active link back with the same atomic rename it uses for updates, restores the plugin link when the previous version has a plugin, and removes the abandoned version. The menu reports **Restored. Restart HMI to load.** Only one step back is possible. Afterwards the control is hidden until the next update. The rolled-back release is offered as an update again after the next check. App data in `/var/local/data/entry-store-apps/<id>/` is not rolled back, so an older version must still read the data a newer one wrote. **Delete** removes both slots. Android Auto keeps its previous slot in `/opt/entry-store-aa` and offers the same control. The Store does not yet detect a failing app on its own.

For Android Auto the adapter reads the stable tag, release body, and official archive and checksum assets. It binds the chosen version to the checksum returned by GitHub, checks the downloaded tar, verifies the upstream RSA signature on `UPDATE`, and compares the version and all seven expected file records with the archive. The release body comes from GitHub over HTTPS. Its text is separate from the signed installation manifest. Notes longer than 8 KiB are shortened for the iDrive reader. Binaries and the HMI plugin remain accessible through the original Android Auto paths, `/opt/aa` and `/opt/hmi/data/ro/Plugins/EntryAad`. [Upstream project](https://github.com/Jiraiya43/EntryNav2-Android-Auto)

### Browse the app catalog in iDrive

Connect to Wi-Fi and open **Media/Radio → Apps → App catalog**. The Store downloads the signed catalog on first use and keeps it for offline browsing. Select **Refresh catalog** to fetch the latest list. **Next page** appears when the catalog has more than four apps. Select an app to add its repository. The catalog pins each publisher's key fingerprint, so the Store adds the repository without the manual fingerprint comparison and opens the app. Apps that are already added show a check mark (✓).

The head unit accepts only a signed catalog and never returns to a catalog with a lower serial number. The catalog exists in three formats with the same apps. Format 1 and 2 are signed with the Store release key. Format 3 is signed with a separate catalog key, which the release key vouches for in `catalog-key.txt`. Stores with format 3 support prefer it and fall back to format 2, then 1, only until they have accepted the newer format. Older Stores keep reading format 2 or 1. Each format has its own serial on the head unit. If a repository's published key differs from the catalog, the Store refuses to add it. Format 2 and 3 can withdraw versions of a listed app. **Check for updates** refreshes the catalog first, then neither offers nor installs a withdrawn version. If the installed version is withdrawn, it suggests **Restore previous version**. Developers submit apps with a pull request to [`catalog/`](catalog/README.md).

Format 3 adds two protections:

- **Revoked publisher keys.** The catalog lists keys the head unit must no longer trust, for every app, whether it came from the catalog or was added by hand. **Check for updates**, **Install** and **Update** then show “Publisher key revoked”, and a repository signed with such a key cannot be added. **Delete** stays available.
- **Expiry.** Each format 3 catalog carries an expiry date, 90 days after signing by default. Once a head unit's saved catalog has expired and no newer one can be downloaded, the Store offers no install or update of the apps the catalog lists and adds no catalog app. The app screen shows “Catalog expired. Refresh it.” This keeps a head unit that cannot reach the catalog from silently missing withdrawals and revocations. Apps that are already installed keep running.

#### Publish the catalog

The Store release key is the trust root and stays offline. It signs only a delegation of the catalog key, `catalog-key.txt`, which names the catalog key's fingerprint and a generation number. Create the catalog key once and delegate it:

```sh
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out catalog-key.pem
python3 hu_store/store_catalog.py delegate catalog-delegation --root-key /path/to/release-private-key.pem --catalog-key catalog-key.pem --generation 1
```

To replace the catalog key, for example after a leak, delegate a new key with a higher generation. A head unit that accepted a generation refuses catalogs signed under every lower one.

Sign the merged submissions with the catalog key and a serial number higher than the published one, for example the date plus a counter:

```sh
python3 hu_store/store_catalog.py build catalog catalog-assets --serial 2026121101 --catalog-key catalog-key.pem --delegation catalog-delegation
```

The output holds format 3 as `store-catalog-3.txt` and `store-catalog-3.txt.sig` plus `catalog-key.txt`, `catalog-key.txt.sig` and `catalog-key.pem`. `--valid-days` sets the expiry, up to 366 days. Publish a new catalog well before it expires. Format 3 starts with `entrynav2-store-catalog 3`, then `serial`, then `expires <Unix time>`, the `app` lines, the `withdraw` lines sorted by ID and version, and `revoke <fingerprint>` lines sorted, from [`catalog/revoked.txt`](catalog/README.md#revoke-a-publisher-key). The head unit re-renders each file and accepts only its exact canonical bytes.

Stores without format 3 support still read format 1 and 2, which only the release key can sign. Add `--legacy-signing-key /path/to/release-private-key.pem` to write them as well, as `store-catalog.txt`, `store-catalog-2.txt` and their signatures. Without it they stay as last published, and older Stores keep that catalog. They never see revocations or expiry.

Commit the output files to the root of the `store-catalog` branch in one commit, replacing the files with the same names. For the first catalog, create that branch with its own history. Builds read the catalog from `https://raw.githubusercontent.com/elsi06/entrynav2_store/store-catalog`. Use `--catalog-url` with `build_image.py` to select another branch. The URL travels inside the signed Store plugin.

### Add a repository in iDrive

Connect to Wi-Fi and open **Media/Radio → Apps → Repositories → Add repository**. The iDrive speller opens. Enter the GitHub repository as `owner/repository` and select **OK**; a pasted-style `github.com/owner/repository` also works. The Store looks it up at once, and **Edit repository** reopens the speller with the text entered. The Store looks for the signed publisher details on the repository’s dedicated Store channel and supports older repositories that publish them with the latest stable release. Compare the displayed SHA-256 public-key fingerprint with the one supplied independently by the publisher, then confirm trust.

Open the app under **Repositories** and select **Check for updates**. Select **Description** to read what the app does before installation. Use **Release notes**, **Install**, **Update**, and **Delete** as you would for a catalog app. The Store remembers the repository and its publisher key across restarts. Deleting the app works offline and leaves the repository available for reinstallation. Updates must verify against the saved key.

### Publish a native Store app

Developers declare their build outputs in `entrynav2-store.json` and add one workflow step, `uses: elsi06/entrynav2_store@v1` with their signing key. It validates pull requests and publishes each full release, taking the version from the release tag. A failed build leaves the previous compatible package available in iDrive. See the [publisher manifest, workflow examples and compatibility rules](docs/publishing.md).

For legacy repositories that attach native v1 assets to the latest stable GitHub release, the direct packaging command below is still supported. Place application binaries in `payload/bin/` and HMI plugin files in `payload/plugin/`. Data files can go in `payload/share/`, nested up to four path segments. At least one file is required, up to 256 files, 8 MiB each and 64 MiB total. App payloads target the supported ARM hard-float EntryEvo firmware. The HMI plugin directory uses the catalog app ID. Apps keep their persistent user data in `/var/local/data/entry-store-apps/<id>/`, outside the versioned slot.

```sh
python3 hu_store/app_package.py sample-reader example/sample-reader 1.0.0 \
  payload release-assets --name "Sample reader" --description DESCRIPTION.txt --signing-key publisher-private.pem --notes RELEASE_NOTES.txt
```

Use the optional `--description` argument for a plain UTF-8 text file of up to 8192 bytes. Describe what the app does, where the driver will find it, and any requirements. For example, “Read saved articles on the iDrive display. Connect to Wi-Fi to download new articles.” Use release notes for changes in a specific version. The package builder creates `store-description.txt` and `store-description.txt.sig`. The Store checks their signature against the trusted publisher key and matches the app ID and repository before showing the text. After the first successful download, the description is also available offline. Existing packages can still be installed without one.

Upload every file in `release-assets/` under its original name. The tool signs `store-package.manifest` with RSA/SHA-256. It records the app ID, repository, firmware/ABI target, version, and each payload file's relative name, mode, size, and SHA-256 digest. Optional release notes are covered by the same manifest. Declared permissions are covered too. iDrive shows them before an install, and before an update only the ones the installed version did not have. The driver confirms them for that exact manifest digest. Lines whose first word starts with `x-` are signed but skipped by the Store, and a line the Store must understand comes with a `requires` line naming the first Store version that reads it (see [how the package format grows](docs/publishing.md#how-the-package-format-grows)). The stored offer binds the version and manifest digest the user selected. If the current release changes before installation, the Store asks for another check.

For discovery in iDrive, the same command produces `store-source.txt`, its detached signature `store-source.txt.sig`, and the RSA public key `store-source-key.pem`. Publish all three alongside the package assets in each stable GitHub release. Keep the same app ID, repository identity, and signing key for updates. Each repository provides one app. You can reproduce the fingerprint shown in iDrive with the following command.

```sh
openssl pkey -pubin -in release-assets/store-source-key.pem -outform DER | openssl dgst -sha256
```

To also include the app in the built-in catalog, add it to a JSON file such as `catalog.json`. Obtain the public key from the publisher through a trusted channel. Key paths are relative to the catalog file.

```json
[
  {
    "id": "sample-reader",
    "name": "Sample reader",
    "description": "Read saved articles on the iDrive display.",
    "repository": "example/sample-reader",
    "public_key": "keys/sample-reader.pem"
  }
]
```

Build with `python3 hu_store/build_image.py artifacts/store.ext4 --app-catalog catalog.json`. A catalog entry can include an optional `description` string for first-use offline access. Each catalog entry receives the same iDrive controls. The catalog, publisher keys and runtime helpers travel inside the signed Store plugin, including when delivered as a Store update. Native apps have their own installation directories under `/opt/entry-store-apps/<id>/`. User-added repositories work on the same Store build without editing this catalog.

### Exercise both package formats

`hu_store/check.py` checks Android Auto with a simulated home WLAN and public GitHub. It uses the GitHub CLI on the host for an independent release reference. `hu_store/check_native_app.py` creates a private publisher key and a test catalog, then serves two signed native releases through a local HTTPS fixture. It installs, updates, rolls back through **Restore previous version**, and deletes the app. The sample is scoped to that test image. `hu_store/check_user_source.py` runs a separate two-boot test that starts with an ordinary Store image and enters the repository through iDrive.

```sh
python3 hu_store/check.py artifacts/hu-store/store.ext4 artifacts/hu-store/upstream-app-test
python3 hu_store/check_native_app.py artifacts/hu-store/native-app-test
python3 hu_store/check_user_source.py artifacts/hu-store/store.ext4 artifacts/hu-store/user-source-test
python3 hu_store/check_catalog.py artifacts/hu-store/catalog-test
```

`hu_store/check_catalog.py` builds an image that trusts a temporary Store key, serves a signed catalog over the simulated home WLAN, and adds and installs an app from it in iDrive. It also checks that a repository with a different key, an older catalog and a forged catalog are refused, and covers format 3: the delegated catalog key, key rotation, an expired catalog and revoked publisher keys.

## License

Starting with Store 0.2.4, the original code and documentation in this repository are licensed under [PolyForm Noncommercial 1.0.0](LICENSE). Keep the `Required Notice` line from [LICENSE](LICENSE) with every copy. Commercial use requires separate permission from elsi06. Releases up to 0.2.3 were published under the MIT License and keep those terms. `hu_store/vendor/` keeps the MIT license of the vendored cJSON library.

The build downloads the plugin framework and manifest template from [EntryNav2 (EntryEvo) Android Auto](https://github.com/Jiraiya43/EntryNav2-Android-Auto), which is licensed under PolyForm Noncommercial 1.0.0. Built Store packages and releases contain that code and ship its `LICENSE.md` and `NOTICE`; their use is subject to those terms as well.

Use of this software is at your own risk; see the [risk and liability disclaimer](DISCLAIMER.md).
