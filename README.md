# EntryNav2 Store

Die erste öffentliche Beta bringt Heim-WLAN, die Android-Auto-Verwaltung und signierte Store-Updates ins iDrive-Menü. Getestet im EntryEvo-Emulator für den MINI F56 mit Firmware 002.176.001. Ein Test im Fahrzeug steht aus. [Beta auf GitHub](https://github.com/elsi06/entrynav2_store/releases/tag/v0.1.0-beta.1)

## Menü ausprobieren

Unter **Media/Radio → Apps → Heim-WLAN** ist die Verbindungseinrichtung ab dem ersten Start offline verfügbar. **Netze suchen** listet sichtbare WPA-PSK-Netze. Netz auswählen, Schlüssel mit dem Drehsteller eingeben und **Verbinden** drücken. Nach erfolgreicher Anmeldung zeigt die App die DHCP-Adresse an. Für weitere Verbindungen kann der gespeicherte Schlüssel verwendet werden. **Internet prüfen** fragt die GitHub-API über diese WLAN-Verbindung ab. **Heim-WLAN deaktivieren** trennt die Verbindung. BACK führt eine Menüebene zurück.

Unter **Apps → Android Auto** stehen **Installieren**, **Aktualisieren** und **Löschen** zur Verfügung. Über **Versionshinweise** lässt sich vor dem Update die deutsche Zusammenfassung der Upstream-Änderungen für die angebotene Android-Auto-Version lesen und durchblättern. Bei einer neuen Installation verwendet der Store die neueste mitgelieferte Version. Das HMI liest neu installierte Plugins beim Start ein.

Der Build benötigt den vorbereiteten benachbarten Checkout von EntryEvo-Emulator mit ARM-Toolchain und Basisimage sowie die beiden originalen Release-Archive von Android Auto. Im Cache-Verzeichnis müssen `entrynav2-android-auto-0.13.0-rc.23-armhf.tar` und `entrynav2-android-auto-1.0.0-armhf.tar` liegen. Der Builder erstellt auf macOS/APFS eine separate Image-Kopie.

```sh
python3 hu_store/build_image.py artifacts/hu-store/mein-wlan.ext4 --android-auto-cache /pfad/zu/den/release-archiven
python3 hu_store/check.py artifacts/hu-store/mein-wlan.ext4 artifacts/hu-store/testlauf
python3 hu_store/check_wifi.py artifacts/hu-store/mein-wlan.ext4 artifacts/hu-store/funkstrecke --menu
```

Die Befehle erwarten jeweils ein neues Ausgabeziel. Der Test bedient eine kurzlebige Kopie der Disk über die emulierten iDrive-Tasten und speichert Log und Bildschirmaufnahmen im Testordner. Interaktiv lässt sich die gebaute Disk mit dem vorhandenen Starter öffnen:

```sh
python3 ../EntryEvo-Emulator/android_auto/persistent_vm.py run artifacts/hu-store/mein-wlan.ext4
```

## Den Store über iDrive aktualisieren

Über **Media/Radio → Apps → Store-Einstellungen → Nach Updates suchen** zeigt die HU die installierte Version und die signierte Version der konfigurierten Quelle an. **Versionshinweise** öffnet die Hinweise der angebotenen Version. **Weiterblättern** und **Zurückblättern** wechseln die Seite, BACK führt wieder zu den Einstellungen. Fehlen Hinweise, zeigt die HU dies an. **Store aktualisieren** lädt die Dateien ins zweite Installationsverzeichnis. Sobald „Bereit für den nächsten HMI-Start“ erscheint, kann die HU beim nächsten regulären Start die neue Version ausprobieren. Das laufende Menü bleibt während des Downloads bedienbar.

Der Starthelfer bestätigt den Kandidaten, wenn der HMI-Prozess die Bibliothek aus dem neuen Verzeichnis geladen hat und das HMI die erfolgreiche Integration des Store-Plugins protokolliert. Stirbt der Prozess während der Prüfung oder fehlt der Nachweis nach rund 150 Sekunden, aktiviert der Helfer die vorherige Version und startet das HMI erneut. Ein abgebrochener Probestart fällt beim nächsten Boot ebenfalls auf die bisherige Version zurück. Die Versionen enthalten Store-Menü, Plugin und Sprach- und Bildressourcen. Der Starthelfer, die externen WLAN-Hilfsprogramme, WLAN-Profile und installierte Apps liegen außerhalb dieser Verzeichnisse.

### Store-Release vorbereiten

Der erste öffentliche Prerelease trägt den Tag `v0.1.0-beta.1` und enthält die numerische Store-Version `0.1.0`. Das Image verwendet den mitgelieferten öffentlichen RSA-Schlüssel und bezieht Updates vom Branch `beta-channel`. Seine feste Basisadresse lautet `https://raw.githubusercontent.com/elsi06/entrynav2_store/beta-channel`. Mit **Nach Updates suchen** findet ein Betatester darüber auch spätere Prereleases. Für jede neue Beta die Paketversion erhöhen, beispielsweise auf `0.1.1` für `v0.1.1-beta.1`.

Mit `--export-store-plugin <ordner>` exportiert der Builder das Plugin. Dieser Befehl erzeugt die signierten Assets der ersten Beta. Die optionale Datei für `--notes` enthält die UTF-8-Versionshinweise mit bis zu 8192 Byte.

```sh
python3 hu_store/store_release.py plugin release-assets --version 0.1.0 --signing-key /pfad/zum/privaten-schluessel.pem --notes versionshinweise.txt
```

Die Dateien aus `release-assets/` unter ihren ursprünglichen Namen an den GitHub-Prerelease hängen. Anschließend den Inhalt des Branch-Stammverzeichnisses von `beta-channel` in einem Commit durch genau diese Dateien ersetzen. Beim ersten Release einen eigenen Branch ohne Quellbaum anlegen. Dadurch bekommen vorhandene Installationen mit derselben Kanaladresse die neue Version. Die HU prüft die RSA-Signatur des Manifests und die SHA-256-Prüfsummen der Dateien vor der Aktivierung. Der private Schlüssel bleibt beim Herausgeber. Firmware-Images bleiben lokal.

### Update und Rückkehr im Emulator testen

```sh
python3 hu_store/build_self_update_test.py artifacts/store-test.ext4 artifacts/store-pakete --android-auto-cache /pfad/zu/den/release-archiven
python3 hu_store/check_self_update.py artifacts/store-test.ext4 artifacts/store-pakete artifacts/test-selbstupdate
python3 hu_store/check_wifi.py artifacts/store-test.ext4 artifacts/test-store-https --store-assets artifacts/store-pakete/good
```

Das Testimage vertraut einem temporären Laborschlüssel. Der iDrive-Test bezieht seine Pakete aus einer lokalen Testquelle. Er verwendet bei allen drei Kaltstarts dieselbe private Kopie der Disk. Der separate WLAN-Test prüft den HTTPS-Download, die Zertifikatsprüfung und eine Weiterleitung über simulierte Funkgeräte.

## Internet über das Heim-WLAN

Der Build verwendet den WLAN-Helfer und die Menüdefinition aus `tools/mini_extensions`. Die HU legt eine zusätzliche Station namens `minihome` an. Der abgeleitete WPA-Schlüssel wird nach erfolgreicher Verbindung privat unter `/var/local/data/mini-extensions` gespeichert. Das Trennen lässt das Profil für die nächste Anmeldung bestehen.

Der Store-DHCP-Hook übernimmt Gateway und DNS aus dem Lease. Eine quelladressgebundene IPv4-Regel nutzt Tabelle 32182 mit Priorität 22182. Der HTTPS-Test bindet sowohl die DNS-Abfrage als auch die HTTPS-Verbindung an die WLAN-Verbindung und prüft das Zertifikat von `api.github.com`. Trennen räumt die Store-Regel und die dazugehörigen Routen auf. Andere Anwendungen verwenden weiter ihre üblichen Routen. Für den Zertifikatstest braucht die HU eine gültige Uhrzeit. Der Build übernimmt die öffentlichen CA-Zertifikate aus `/etc/ssl/cert.pem`. Ein alternatives PEM-Bündel lässt sich über `--ca-bundle` angeben.

Der Funkstreckentest richtet im Emulator zwei simulierte WLAN-Radios, einen WPA2-Access-Point, DHCP und eine lokale HTTPS-Gegenstelle ein. Er prüft eine abgelehnte und eine akzeptierte Zertifikatskette sowie die Wiederverbindung nach dem Trennen. Mit `--menu` bedient er zusätzlich die native Oberfläche. Mit `--github` aktiviert er für einen zusätzlichen öffentlichen GitHub-Abruf den ausgehenden QEMU-Netzzugang. Die vorbereiteten WLAN-Module und Stationspakete stammen aus dem benachbarten Emulatorprojekt. Ein interaktiver Standardstart benötigt eine eigene Funkgegenstelle für die Netzsuche.

## Was der Installer verwaltet

Beim Build prüft der Store den SHA-256-Wert der Archive, die Signatur des UPDATE-Manifests mit dem hinterlegten öffentlichen Projektschlüssel und alle sieben darin aufgeführten Dateien. Im Emulator prüft er die Datei-Hashes erneut, schreibt die Version unter `/opt/entry-store-aa` und schaltet den aktiven Versionslink um. Binärdateien und HMI-Plugin sind über `/opt/aa` und `/opt/hmi/data/ro/Plugins/EntryAad` erreichbar. Löschen entfernt diese Store-Links und die vom Store installierten Versionen. Nutzerdaten bleiben erhalten. Eine externe Installation wird im Menü angezeigt und bleibt in der Verwaltung ihres bisherigen Installers.

## Nächste Ausbaustufe

Der Pilot verwendet zwei beim Image-Build bereitgestellte Android-Auto-Releases. Für Community-Apps braucht der Store einen dynamischen Katalog, unabhängige Paket-IDs, eine Signaturprüfung mit fest hinterlegtem öffentlichen Schlüssel sowie einen Einreichungsprozess. Der öffentliche GitHub-Katalog und seine Releases sollen ausschließlich die zur Verteilung bestimmten App-Artefakte enthalten. Das lokal gebaute Emulator-Image enthält Firmware und bleibt ein Laborartefakt.

## Vorschlag für Community-Quellen

Der mitgelieferte Katalog führt geprüfte App-IDs mit GitHub-Repository, Herausgeber-Schlüssel und freigegebenem Release-Kanal. App-Autoren veröffentlichen ihre Pakete weiterhin in den Releases ihres eigenen Repositorys. Der Katalog enthält Verweise. Die Aufnahme erfolgt per Pull Request nach einem erfolgreichen Emulator-Test.

Unter **Apps → Quellen → GitHub-Repository hinzufügen** soll die Eingabe von `owner/repo` genügen. Vor der ersten Installation zeigt der Store Herausgeber, Herkunft, Schlüsselfingerabdruck und kompatible HU-Versionen. Eigene Quellen bleiben als solche erkennbar. Ein neu hinzugefügtes Repository darf eine installierte App-ID aus einer anderen Quelle nicht übernehmen. Wird eine Quelle entfernt, bleibt die installierte App bedienbar und lässt sich lokal löschen.

Ein versioniertes Release-Manifest beschreibt App-ID, Version, Kanal, Firmware- und HMI-Kompatibilität, Paketdatei, SHA-256 und die unterstützten Aktionen. Die Signatur bindet diese Metadaten an das Paket. Der Store speichert Quelle, Schlüssel und installierte Version. Ein Update prüft dieselben Angaben erneut, bewahrt Nutzerdaten und aktiviert die neue Version erst nach erfolgreicher Prüfung. Die Offline-WLAN-Einrichtung bleibt im Store-Image enthalten.

### Pilot mit Android Auto

Der erste Adapter soll eine vorhandene Installation anhand projektspezifischer Versions- und Herkunftsmerkmale erkennen. Unklare Installationen erscheinen als „extern installiert“. Zur Übernahme zeigt der Store Projekt, erkannte Version und angebotene Aktionen. Für ein kompatibles Upstream-Paket nutzt er den bestehenden Signaturprüfer und Updatepfad. Erstinstallation, Update und Entfernen werden pro Release separat freigegeben und getestet.

### Anfrage an den Maintainer

> Would you be interested in optional EntryNav2 Store support? The store would discover your existing releases, recognize a compatible installation, and hand the original signed archive to your updater. You would keep control of signing, release channels and compatibility. Would a small PR adding a machine-readable release manifest and documenting the supported updater entry point fit your project?
