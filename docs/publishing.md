# Publish an EntryNav2 Store app

The contract between your repository and the head unit is the signed v1 package. Your build produces the app, the publisher action maps its files into the package, and the Store installs, updates and deletes it. The head unit does not execute a publisher-supplied installer or uninstall script.

## Declare one app per repository

Commit `entrynav2-store.json` at the root of the project you pass to the action. For example, a project that builds a reader executable can declare the following manifest.

```json
{
  "schema": 1,
  "id": "sample-reader",
  "name": "Sample reader",
  "repository": "example/sample-reader",
  "target": "entryevo-002.176.001-armhf",
  "description": "docs/description.txt",
  "release_notes": "docs/release-notes.txt",
  "files": {
    "bin/reader": "build/armhf/reader"
  }
}
```

| Field | Contract |
| --- | --- |
| `schema` | Integer `1`. Unknown versions, fields and duplicate keys fail validation. |
| `id` | Stable app identity, 1–48 characters. Start with a lowercase letter and use lowercase letters, digits or hyphens. Built-in identities are reserved. |
| `name` | Display name, up to 40 characters. Start with an ASCII letter or digit. Spaces, periods, underscores, parentheses and hyphens are also permitted after the first character. |
| `repository` | GitHub `owner/repo`. Use the same spelling on subsequent releases. The action checks this against the repository running the workflow. In-car discovery requires publicly readable packages. |
| `target` | `entryevo-002.176.001-armhf`. Build for the supported firmware and ARM hard-float ABI. The manifest declares compatibility. Test your built binaries on the target or emulator. |
| `files` | Keys are installed paths, values are project-relative **build outputs**. Put 1–64 regular files directly in `bin/` or `plugin/`. Each file must be nonempty, up to 8 MiB, with a 32 MiB total limit. Destination leaf names start with an ASCII letter or digit, permit letters, digits, periods, underscores and hyphens, and have a 96-character limit. |
| `description`, `release_notes` | Optional relative paths to separate UTF-8 text files of up to 8192 bytes each. The description explains the app before installation. Release notes describe changes in this version. |

All input paths must remain inside the project. Symlinks, absolute paths, parent traversal and arbitrary device destinations are rejected. Executables in `bin/` and shared objects in `plugin/` are installed with mode 0755. Other plugin files use 0644. Store persistent user data outside the versioned installation directory.

**When your repository layout changes**, change the value for the affected file. If the build starts producing `out/reader-arm`, replace `"bin/reader": "build/armhf/reader"` with `"bin/reader": "out/reader-arm"`. The installed path, app identity, and publisher key stay the same. A missing build output fails the check before publication.

## Validate a pull request

Run your usual build first. Then invoke the action in a Linux job with Python 3, Git and OpenSSL. PR jobs need only read access. Validation exercises the package builder with a temporary key. The example pins the action revision that implements schema 1. A consuming workflow can resolve that pin once the Store commit is published on GitHub.

```yaml
- uses: elsi06/entrynav2_store@fb77ad1fb4a6c57746edea571d1dfba584f8b69a
  with:
    mode: validate
    version: 1.2.0
```

To check locally, run the same publisher from a Store checkout after building the app.

```sh
python3 /path/to/entrynav2_store/hu_store/publisher.py validate \
  --root . --repository example/sample-reader --version 1.2.0
```

## Publish a compatible version

Use a trusted release job with `permissions: { contents: write }`. Supply the app publisher's RSA private key as a release secret and give users the public-key fingerprint through a separate trusted channel. Each app has its own key. A release job should package the reviewed build outputs. PR jobs never need the publishing key.

The action supports a published release event or a manual workflow dispatch. Supply a numeric `major.minor.patch` version. Each component can have up to six digits and uses no leading zeroes. For a tag such as `v1.2.0`, pass `1.2.0`.

```yaml
- uses: elsi06/entrynav2_store@fb77ad1fb4a6c57746edea571d1dfba584f8b69a
  with:
    mode: publish
    version: 1.2.0
    signing-key: ${{ secrets.ENTRYNAV2_STORE_SIGNING_KEY }}
    token: ${{ github.token }}
```

Publication advances the repository's `entrynav2-store-v1` branch in one Git update. This branch contains generated package files. Keep other development on your normal branches. Use a higher version for changed content. Retrying identical bytes at the same version succeeds. A downgrade, same-version replacement, identity or key change, or conflicting concurrent push fails. A publisher whose push lost a race can rerun the job against the current branch. Existing GitHub releases may continue using the project's own formats.

## What iDrive installs

Users enter `owner/repo` under **Apps → Repositories → Add repository** and confirm the publisher's SHA-256 key fingerprint. For channel packages, the car reads the last successfully published Store version from the dedicated branch. An incompatible upstream release or a failed build leaves that version available. Once a channel has been selected, a download or signature failure leaves the installed app in place. The Store verifies the package identity, target, signature and file hashes. Users can remove the managed app offline.

Legacy v1 packages attached to the latest stable GitHub release remain supported. An already enrolled legacy app can adopt the channel on **Check for updates** when its first channel package verifies under the same pinned key and identity. In a built-in JSON catalog, set `"channel": "entrynav2-store-v1"` to select the branch explicitly. Android Auto's reserved system paths require a Store-curated catalog entry and a pinned key. An arbitrary repository cannot claim that profile.

## Reproduce the Android Auto layout test

Use the Android Auto fork checkout containing the manifest, a prepared EntryEvo emulator, and the official signed `entrynav2-android-auto-0.13.0-rc.23-armhf.tar` and `entrynav2-android-auto-1.0.0-armhf.tar` archives. Run the following command from the Store checkout.

```sh
python3 hu_store/check_publisher_fork.py artifacts/hu-store/fork-layout \
  --fork ../EntryNav2-Android-Auto --archives /path/to/signed-archives \
  --emulator ../EntryEvo-Emulator
```

The test uses a temporary checkout, an ephemeral publisher key, and a local HTTPS server. The first archive supplies the bytes for the numeric test version `0.13.0`. The second supplies `1.0.0`. The test records both mappings, the rejected stale mapping, and iDrive results in the output directory. The default Store build continues to use the original Android Auto upstream adapter. The emulator test build selects the fork's native channel and pins the temporary key.
