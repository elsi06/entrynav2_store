# Publish an EntryNav2 Store app

The contract between your repository and the head unit is the signed Store package. Your build produces the app, the publisher action maps its files into the package, and the Store installs, updates and deletes it. The head unit does not execute a publisher-supplied installer or uninstall script.

## Quick start

1. Commit `entrynav2-store.json` at the root of your project. The next section describes it.
2. Create an RSA publisher key and store it as the repository secret `ENTRYNAV2_STORE_SIGNING_KEY`.

   ```sh
   openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out publisher-private.pem
   ```

3. Add one workflow. It validates pull requests and publishes every full GitHub release.

   ```yaml
   name: EntryNav2 Store
   on:
     pull_request:
     release:
       types: [published]
   permissions: {}
   concurrency:
     group: entrynav2-store
     cancel-in-progress: false
   jobs:
     store:
       runs-on: ubuntu-latest
       permissions:
         contents: write
       steps:
         - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
           with:
             persist-credentials: false
         - run: make            # your build
         - uses: elsi06/entrynav2_store@v1
           with:
             signing-key: ${{ secrets.ENTRYNAV2_STORE_SIGNING_KEY }}
   ```

   The workflow grants write access only to the Store job. `concurrency` queues releases so two runs do not race for the Store channel. Third-party actions such as `actions/checkout` are pinned to a commit. Reference this action by its `v1` tag, which receives compatible fixes, or pin a commit from this repository if you prefer to review each update. The action passes its token to Git itself, so the checkout does not need to keep credentials.

4. Publish a GitHub release with a tag such as `v1.2.0`. The action takes the Store version from the tag.

Keep the private key out of the repository. Pull request jobs run without the secret and only validate. Prereleases are validated but not published.

## Declare one app per repository

For example, a project that builds a reader executable and ships map tiles can declare the following manifest.

```json
{
  "schema": 3,
  "id": "sample-reader",
  "name": "Sample reader",
  "repository": "example/sample-reader",
  "target": "entryevo-002.176.001-armhf",
  "min_store_version": "0.2.0",
  "permissions": ["network"],
  "description": "docs/description.txt",
  "release_notes": "docs/release-notes.txt",
  "files": {
    "bin/reader": "build/armhf/reader",
    "share/maps/de/tiles.bin": "assets/tiles-de.bin"
  }
}
```

| Field | Contract |
| --- | --- |
| `schema` | Integer `1`, `2` or `3`. Schema 2 adds `share/` destinations and `min_store_version`. Schema 3 adds `permissions`. Unknown versions, fields and duplicate keys fail validation. |
| `id` | Stable app identity, 1–48 characters. Start with a lowercase letter and use lowercase letters, digits or hyphens. Built-in identities are reserved. |
| `name` | Display name, up to 40 characters. Start with an ASCII letter or digit. Spaces, periods, underscores, parentheses and hyphens are also permitted after the first character. |
| `repository` | GitHub `owner/repo`. Use the same spelling on subsequent releases. The action checks this against the repository running the workflow. In-car discovery requires publicly readable packages. |
| `target` | `entryevo-002.176.001-armhf`. Build for the supported firmware and ARM hard-float ABI. The manifest declares compatibility. Test your built binaries on the target or emulator. |
| `min_store_version` | Schema 2 or 3, optional. The oldest Store version that can install this package, such as `0.2.0`. An older Store keeps the installed version and shows “Store update required”. |
| `permissions` | Schema 3, optional. The permissions your app needs, chosen from the table below. The driver reviews them in iDrive before installing, and again for any permission an update adds. A package that declares permissions needs Store `0.2.0` or later, and the publisher raises `requires` for you. |
| `files` | Keys are installed paths, values are project-relative **build outputs**. Put programs directly in `bin/` and HMI plugin files directly in `plugin/`. With schema 2, put data files such as images, maps or models in `share/`, nested up to four path segments, for example `share/maps/de/tiles.bin`. Use 1–256 nonempty regular files of up to 8 MiB each and 64 MiB in total. Each path segment starts with an ASCII letter or digit, permits letters, digits, periods, underscores and hyphens, and has a 96-character limit. Paths have a 200-character limit. |
| `description`, `release_notes` | Optional relative paths to separate UTF-8 text files of up to 8192 bytes each. The description explains the app before installation. Release notes describe changes in this version. |

### Declare permissions

| Permission | Declare it when your app |
| --- | --- |
| `background` | keeps a program running while its screen is closed |
| `network` | opens its own internet or network connections |
| `system-files` | writes anywhere outside `/var/local/data/entry-store-apps/<id>/` |
| `vehicle-bus` | reads or sends MOST, CAN or diagnostic messages |
| `wifi` | reads or changes Wi-Fi settings or saved networks |

Permissions are a declaration, not a sandbox. Store apps still run with the head unit's full rights, and HMI plugins load into the iDrive process itself, so the Store cannot confine them. The list tells the driver what to expect, and catalog reviewers ask you to justify each permission. For catalog submissions, CI also scans your published files for hints of undeclared permissions. Declare everything your app does. An app that declares nothing installs without a review screen. Before an update, iDrive shows only permissions the installed version did not have. The approval is bound to the manifest digest the driver reviewed. If a new check replaces the offer, iDrive asks the driver to check again.

All input paths must remain inside the project. Symlinks, absolute paths, parent traversal and arbitrary device destinations are rejected. Executables in `bin/` and shared objects in `plugin/` are installed with mode 0755. Other files use 0644.

**When your repository layout changes**, change the value for the affected file. If the build starts producing `out/reader-arm`, replace `"bin/reader": "build/armhf/reader"` with `"bin/reader": "out/reader-arm"`. The installed path, app identity, and publisher key stay the same. A missing build output fails the check before publication.

## Where your app finds its files

| Path on the head unit | Contents |
| --- | --- |
| `/opt/entry-store-apps/<id>/active/bin/` | Your programs. The Store does not start them. Your plugin starts them when it needs them. |
| `/opt/hmi/data/ro/Plugins/<id>/` | Your HMI plugin. The HMI loads it at its next start. |
| `/opt/entry-store-apps/<id>/active/share/` | Your read-only data files. |
| `/var/local/data/entry-store-apps/<id>/` | Private, writable app data. The Store creates it on install with mode 0700. It is kept across updates and removal until the driver selects **Delete app data**. |

The versioned directory behind `active` is replaced on each update. Write settings, caches and downloads only to the data directory.

## Check before you publish

Run the same publisher from a Store checkout after building the app.

```sh
python3 /path/to/entrynav2_store/hu_store/publisher.py validate \
  --root . --repository example/sample-reader --version 1.2.0
```

## Action options

The action needs Python 3, Git and OpenSSL, which GitHub's Ubuntu runners provide. The publishing job needs `permissions: { contents: write }`.

| Input | Default |
| --- | --- |
| `signing-key` | None. Required to publish. Pass it from a secret. |
| `mode` | `auto` validates pull requests and other events, and publishes full releases and manual runs. Use `validate` or `publish` to choose explicitly. |
| `version` | The release tag without its leading `v`. A manual run on a tag uses that tag. Set it explicitly for a manual run on a branch. Use numeric `major.minor.patch`, each part up to six digits without leading zeroes. |
| `root` | `.`, the directory containing `entrynav2-store.json`. |
| `token` | The workflow's `github.token`. |

Give users the public-key fingerprint through a separate trusted channel, or list the app in the Store catalog. Each app has its own key.

Publication advances the repository's `entrynav2-store-v1` branch in one Git update. This branch contains generated package files. Keep other development on your normal branches. Use a higher version for changed content. Retrying identical bytes at the same version succeeds. A downgrade, same-version replacement, identity or key change, or conflicting concurrent push fails. A publisher whose push lost a race can rerun the job against the current branch. Existing GitHub releases may continue using the project's own formats.

## List your app in the Store catalog

Once your channel branch has a published package, add `catalog/apps/<id>.json` to the Store repository in a pull request. The entry names your app ID, display name, repository and the SHA-256 fingerprint of your publisher key. After the maintainer publishes the next signed catalog, drivers find your app under **Apps → App catalog** and can add it without typing the repository or comparing the fingerprint. See [the catalog submission guide](../catalog/README.md).

Keep the app ID, display name, repository and key stable. A changed name needs a catalog update. A changed key needs a new review.

## What iDrive installs

Users enter `owner/repo` under **Apps → Repositories → Add repository** and confirm the publisher's SHA-256 key fingerprint. For channel packages, the car reads the last successfully published Store version from the dedicated branch. An incompatible upstream release or a failed build leaves that version available. Once a channel has been selected, a download or signature failure leaves the installed app in place. The Store verifies the package identity, target, signature and file hashes. Users can remove the managed app offline.

### How the package format grows

The signed `store-package.manifest` starts with five fixed lines: format, app, source, target and version. An optional sixth line, `requires <major.minor.patch>`, names the oldest Store that can read the package. The publisher writes it from `min_store_version`. The Store reads that line before anything else. An older Store shows “Store update required” and keeps the installed version instead of reporting a signature error.

New lines follow two rules, so packages never break a Store that is already in cars.

- A new line type that the Store must understand raises `requires` to the first Store version that reads it. The publisher sets this for you when you use the field that produces the line.
- A line whose first word starts with `x-` is informational. The signature covers it, and Stores that do not use it skip it. It must not move `requires` off line 6.

Stores that predate this rule reject any unknown line, including `x-` lines. Released Store builds up to `0.1.0-beta.1` do not install native packages at all.

Legacy v1 packages attached to the latest stable GitHub release remain supported. An already enrolled legacy app can adopt the channel on **Check for updates** when its first channel package verifies under the same pinned key and identity. In a built-in JSON catalog, set `"channel": "entrynav2-store-v1"` to select the branch explicitly. Android Auto's reserved system paths require a Store-curated catalog entry and a pinned key. An arbitrary repository cannot claim that profile.

## Reproduce the Android Auto layout test

Use the Android Auto fork checkout containing the manifest, a prepared EntryEvo emulator, and the official signed `entrynav2-android-auto-0.13.0-rc.23-armhf.tar` and `entrynav2-android-auto-1.0.0-armhf.tar` archives. Run the following command from the Store checkout.

```sh
python3 hu_store/check_publisher_fork.py artifacts/hu-store/fork-layout \
  --fork ../EntryNav2-Android-Auto --archives /path/to/signed-archives \
  --emulator ../EntryEvo-Emulator
```

The test uses a temporary checkout, an ephemeral publisher key, and a local HTTPS server. The first archive supplies the bytes for the numeric test version `0.13.0`. The second supplies `1.0.0`. The test records both mappings, the rejected stale mapping, and iDrive results in the output directory. The default Store build continues to use the original Android Auto upstream adapter. The emulator test build selects the fork's native channel and pins the temporary key.
