# EntryNav2 Store

EntryNav2 Store adds home Wi-Fi setup, Android Auto management, and signed Store updates to iDrive. The first public beta was tested in the EntryEvo emulator for MINI F56 firmware 002.176.001. In-vehicle testing is still pending. [Download the beta](https://github.com/elsi06/entrynav2_store/releases/tag/v0.1.0-beta.1)

## Build and open the Store

Use a prepared EntryEvo-Emulator checkout next to this repository, with its ARM toolchain and base image. Place the original Android Auto archives `entrynav2-android-auto-0.13.0-rc.23-armhf.tar` and `entrynav2-android-auto-1.0.0-armhf.tar` in a cache directory. The builder creates a separate image copy on macOS using APFS.

```sh
python3 hu_store/build_image.py artifacts/hu-store/store.ext4 --android-auto-cache /path/to/release-archives
python3 hu_store/check.py artifacts/hu-store/store.ext4 artifacts/hu-store/app-test
python3 hu_store/check_wifi.py artifacts/hu-store/store.ext4 artifacts/hu-store/wifi-test --menu
```

Use a new output path for each run. The tests drive a temporary disk copy with the emulated iDrive controller and save logs and screenshots. To open the image interactively, run the emulator launcher.

```sh
python3 ../EntryEvo-Emulator/android_auto/persistent_vm.py run artifacts/hu-store/store.ext4
```

## Use the iDrive menu

Open **Media/Radio → Apps**. Home Wi-Fi setup is available offline from the first boot. Scan for visible WPA-PSK networks, select one, enter its password with the controller, and connect. The menu displays the DHCP address after a successful connection. You can reconnect using the saved credential, check internet access against the GitHub API, or disconnect. Press **BACK** to return one level.

Open **Android Auto** to install, update, or delete the app. Open **Release notes** before updating to read about the offered version. The first beta includes German summaries of the upstream Android Auto releases. A fresh installation uses the newest bundled version. The HMI loads newly installed plugins at startup.

## Update the Store

Open **Apps → Store settings → Check for updates** to see the installed version and the signed version offered by the configured source. Open **Release notes** and use the page controls to read longer entries. Press **BACK** to return. The menu indicates when the publisher supplied no notes.

Select **Update store** to download the release into the second installation slot. You can keep using the current menu during the download. Once the Store reports that the update is ready, the next regular HMI start tries the new slot.

The startup helper confirms the update after the HMI loads the plugin library from the candidate slot and reports successful integration. If the HMI exits during the trial or confirmation takes more than about 150 seconds, the helper switches back to the previous slot and restarts the HMI. An interrupted trial also reverts at the next boot. Each slot contains the Store plugin, menu, translations, and images. The startup helper, Wi-Fi utilities, saved network profiles, and installed apps live outside those slots.

### Publish a Store release

The first prerelease is tagged `v0.1.0-beta.1`. The Store displays the numeric package version `0.1.0`. Beta images use the bundled RSA public key and look for updates at `https://raw.githubusercontent.com/elsi06/entrynav2_store/beta-channel`. Increase the numeric package version for every beta so existing installations can discover it. For example, tag package `0.1.1` as `v0.1.1-beta.1`.

Build with `--export-store-plugin <directory>` to export the plugin. Package and sign it with the publisher's private key. The optional `--notes` argument accepts a UTF-8 text file of up to 8192 bytes.

```sh
python3 hu_store/store_release.py plugin release-assets --version 0.1.0 --signing-key /path/to/private-key.pem --notes release-notes.txt
```

Attach the files in `release-assets/` to the GitHub prerelease under their original names. Publish exactly those files at the root of `beta-channel` in one commit. For the first release, create that branch with its own history. Before activating an update, the head unit verifies the manifest's RSA signature and each file's SHA-256 digest. Keep the private signing key with the publisher and firmware images in the local lab.

### Test updates and rollback

```sh
python3 hu_store/build_self_update_test.py artifacts/store-test.ext4 artifacts/store-packages --android-auto-cache /path/to/release-archives
python3 hu_store/check_self_update.py artifacts/store-test.ext4 artifacts/store-packages artifacts/self-update-test
python3 hu_store/check_wifi.py artifacts/store-test.ext4 artifacts/store-https-test --store-assets artifacts/store-packages/good
```

The test image trusts a temporary lab key. The iDrive test uses locally supplied releases and boots the same private disk copy three times to verify an update and recovery from a broken plugin. The separate Wi-Fi test exercises HTTPS downloads, certificate validation, and a redirect over simulated radios.

## Home Wi-Fi networking

The build uses the helper and native menu from `tools/mini_extensions`. The head unit creates a station named `minihome`. After a successful connection, it stores the derived WPA credential privately under `/var/local/data/mini-extensions`. Disconnecting preserves the profile for future use.

The Store DHCP hook reads the gateway and DNS servers from the lease. A source-specific IPv4 rule uses table 32182 at priority 22182. The connectivity check binds DNS and HTTPS to the Wi-Fi connection and validates the certificate for `api.github.com`. Disconnecting clears the Store's routing rule and routes. Other applications continue using their usual routes. Certificate checks require a valid system clock. By default the builder takes the public CA bundle from `/etc/ssl/cert.pem`. Use `--ca-bundle` to supply another PEM bundle.

The Wi-Fi test sets up two simulated radios, a WPA2 access point, DHCP, and a local HTTPS endpoint. It exercises certificate rejection and acceptance, disconnection, and reconnection. Use `--menu` to drive the native interface and `--github` to enable outbound QEMU networking for an additional public GitHub request. The prepared Wi-Fi modules and station packages come from the adjacent emulator checkout. Interactive network discovery requires an access point visible to the emulated radio.

## Android Auto package management

At build time the Store checks the archive digests, verifies the UPDATE manifest with the upstream project's public key, and validates all seven listed files. At installation time it checks the file hashes again, writes the version under `/opt/entry-store-aa`, and switches the active version link. The binaries and HMI plugin are available through `/opt/aa` and `/opt/hmi/data/ro/Plugins/EntryAad`. Deletion removes Store-managed links and versions while preserving user data. The menu identifies external installations so their existing installer can continue managing them.

## Proposed community catalog

The pilot uses two Android Auto releases supplied at image build time. The proposed community catalog would list app IDs, upstream GitHub repositories, publisher keys, and approved release channels. Authors would publish packages in their own repositories and submit catalog entries by pull request after an emulator test. The public catalog would link to distributable app artifacts.

The proposed **Apps → Sources → Add GitHub repository** flow would accept an `owner/repo` name and show the publisher, source, key fingerprint, and compatible firmware before installation. User-added sources would be identified in the menu. An app ID already installed from one source would stay bound to that source. Removing a source would leave its installed apps usable and locally removable.

A versioned release manifest would describe the app ID, version, channel, firmware and HMI compatibility, filename, digest, and supported actions. Its signature would bind that information to the package. The Store would record the source, key, and installed version, check them again on update, preserve user data, and activate only a verified release. Offline Wi-Fi setup would remain part of the base image.

For Android Auto, the proposed adapter would use upstream version and provenance information to recognize an external installation. Before adopting one, it would show the project, detected version, and available actions. Compatible packages would use the upstream verifier and update path. Installation, updates, and removal would each be enabled and tested per release.

### Question for upstream maintainers

> Would you be interested in optional EntryNav2 Store support? The store would discover your existing releases, recognize a compatible installation, and hand the original signed archive to your updater. You would keep control of signing, release channels and compatibility. Would a small PR adding a machine-readable release manifest and documenting the supported updater entry point fit your project?
