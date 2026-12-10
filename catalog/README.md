# EntryNav2 Store app catalog

This folder lists the apps that iDrive shows under **Apps → App catalog**. Each app has one JSON file in `apps/`. The Store maintainer signs the list with the Store release key and publishes it on the `store-catalog` branch. Head units download it over Wi-Fi, so a new app appears without a Store update. The signed list is published in two formats with the same apps: `store-catalog.txt` for older Stores and `store-catalog-2.txt`, which current Stores prefer. Submissions do not depend on the format.

Selecting a catalog app in iDrive adds its repository with the publisher key fingerprint pinned here. The driver does not need to compare the fingerprint manually. Installation, updates and removal work as for a repository added by hand.

## Submit an app

1. Publish your app to the `entrynav2-store-v1` branch with the Store GitHub Action. See [Publish an EntryNav2 Store app](../docs/publishing.md).
2. Compute the fingerprint of your publisher key.

   ```sh
   openssl pkey -in publisher-private.pem -pubout -outform DER | openssl dgst -sha256 | awk '{print toupper($NF)}'
   ```

3. Add `apps/<id>.json` in a pull request. The file name must match the app ID.

   ```json
   {
     "id": "sample-reader",
     "name": "Sample reader",
     "repository": "example/sample-reader",
     "fingerprint": "3F2A…64 uppercase hex digits…"
   }
   ```

4. Check the entry against your published channel before you open the pull request.

   ```sh
   python3 hu_store/store_catalog.py validate catalog --online
   ```

The `id`, `name` and `repository` must match the published `store-source.txt` exactly, apart from the letter case of the repository. The fingerprint must match `store-source-key.pem` on your channel branch. CI runs the same check on every pull request.

Reviewers confirm that the fingerprint came from the repository owner, for example through a signed commit or a statement in the repository README. They also read the permissions in your `entrynav2-store.json`. Explain in the pull request why the app needs each one, especially `vehicle-bus`, `system-files` and `wifi`. Permissions are declared, not enforced, so an app that does more than it declares is not listed. A merged entry takes effect when the maintainer publishes the next signed catalog.

## Change or remove an app

Open a pull request that edits or deletes the JSON file. A new publisher key needs a new fingerprint and the same review as a new submission. Removing an entry hides the app from the catalog. Head units that already added the repository keep their pinned key until the driver removes the repository.

## Withdraw a broken release

If a published version must not be installed, list it in the entry's optional `withdrawn` field and open a pull request.

```json
{
  "id": "sample-reader",
  "name": "Sample reader",
  "repository": "example/sample-reader",
  "fingerprint": "3F2A…",
  "withdrawn": ["1.2.0"]
}
```

Use numeric `major.minor.patch` versions, each listed once, up to 64 per app. Once the maintainer publishes the next signed catalog, each **Check for updates** on a head unit first refreshes the catalog. The Store then behaves as follows:

- It does not offer a withdrawn version. The app screen shows “Release withdrawn”, and **Install** and **Update** stay unavailable for it.
- If the installed version is withdrawn and nothing newer is available, it shows “Withdrawn: restore the previous version”. **Restore previous version** returns to the version kept before the last update.
- A head unit without a connection applies the catalog it saved last.

The channel branch serves only its newest package, so withdrawing that version leaves nothing to install until the publisher releases a fixed, higher version. Withdrawal applies only to apps listed here, and only to the repository listed for that ID. Only format 2 carries it. Stores that read format 1 ignore it.
