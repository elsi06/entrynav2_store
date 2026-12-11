# EntryNav2 Store installieren und aktualisieren

Diese Anleitung führt Schritt für Schritt durch die Installation des Stores mit dem Installer für Windows, macOS und Linux und durch spätere Updates im iDrive.

> [!WARNING]
> Eine Installation oder ein Update kann iDrive dauerhaft außer Betrieb setzen. Eine Reparatur kann eine Werkstatt oder ein Austauschgerät erfordern, auf eigene Kosten. Nutzung auf eigenes Risiko. Bitte vorher den [Risiko- und Haftungshinweis](../DISCLAIMER.md) lesen.

## Das brauchen Sie

- Einen Computer mit Windows 10 oder 11, macOS auf einem Mac mit Apple-Chip, oder Linux.
- Ein ENET-Kabel, das ist ein Kabel vom OBD-Anschluss im Fußraum auf einen Netzwerkstecker. Hat der Computer keinen Netzwerkanschluss, zusätzlich einen USB-Netzwerkadapter.
- Ein Batterieladegerät für das Auto. Die Installation dauert mit Neustart etwa 10 bis 15 Minuten, und die Batterie darf dabei nicht schwach werden.
- SSH auf der Head Unit muss bereits freigeschaltet sein, und Sie brauchen das Root-Passwort. Der Installer schaltet SSH nicht frei.
- Beim ersten Start Internet am Computer. Der Installer lädt den Store von GitHub und prüft seine Signatur. Danach funktioniert er auch ohne Internet, zum Beispiel in der Garage.
- Optional: Name und Passwort Ihres Heim-WLANs. Dann ist das Auto nach der Installation gleich für Updates verbunden.

## 1. Installer herunterladen

Öffnen Sie die [Releases-Seite](https://github.com/elsi06/entrynav2_store/releases) und suchen Sie den neuesten Eintrag **Vehicle installer**. Laden Sie die Datei für Ihren Computer herunter:

| Computer | Datei |
|---|---|
| Windows | `entry-store-installer-windows-x64.exe` |
| Mac mit Apple-Chip (M1 oder neuer) | `entry-store-installer-macos-app.zip`, danach per Doppelklick entpacken |
| Linux (PC) | `entry-store-installer-linux-x64` |
| Linux (ARM, zum Beispiel Raspberry Pi) | `entry-store-installer-linux-arm64` |
| Mac mit Intel-Chip oder ein anderer Computer mit Python 3.8 oder neuer | `entry-store-installer.pyz` |

Die Programme sind nicht bei Apple oder Microsoft registriert. Beim ersten Start warnt das System deshalb, wie unten beschrieben.

## 2. Installer zum ersten Mal starten

**Windows:** Doppelklick auf die Datei. Erscheint **Der Computer wurde durch Windows geschützt**, auf **Weitere Informationen** klicken, dann auf **Trotzdem ausführen**. Fragt die Windows-Firewall nach dem Netzwerkzugriff, **Zugriff zulassen** wählen. Sonst findet der Installer das Auto nicht.

**macOS:** Die entpackte App **EntryNav2 Store Installer** in den Ordner Programme ziehen und per Doppelklick öffnen. macOS meldet, dass die App nicht überprüft werden kann. Auf **Fertig** klicken. Dann **Systemeinstellungen → Datenschutz & Sicherheit** öffnen, nach unten scrollen und bei der Meldung zur App auf **Dennoch öffnen** klicken. Mit dem Mac-Passwort bestätigen. Das ist nur beim ersten Start nötig. Fragt macOS, ob die App eingehende Verbindungen annehmen darf, **Erlauben** wählen.

**Linux:** Die Datei ausführbar machen, zum Beispiel im Dateimanager unter Eigenschaften → Berechtigungen, oder im Terminal mit `chmod +x entry-store-installer-linux-x64`. Dann per Doppelklick oder im Terminal starten.

Der Installer zeigt seine Texte auf Deutsch, wenn der Computer auf Deutsch eingestellt ist.

## 3. Auto vorbereiten

1. Auto parken und die Zündung einschalten. Der Motor muss nicht laufen.
2. Das Batterieladegerät anschließen.
3. Das ENET-Kabel am OBD-Anschluss und am Computer einstecken.
4. Am Computer die Netzwerkeinstellungen nicht ändern. Der Adapter bekommt automatisch eine Adresse. Das kann bis zu einer Minute dauern.

## 4. Installieren

Das Fenster führt in vier Abschnitten durch die Installation:

1. **Auto:** Auf **Auto suchen** klicken. Nach einigen Sekunden steht dort die Head Unit, meist mit Fahrgestellnummer. Findet der Installer nichts, eine Minute warten und es noch einmal versuchen.
2. **Store-Version:** Die vorgeschlagene neueste Version lassen.
3. **Heim-WLAN (optional):** Netzwerkname und Passwort eintragen. Das Passwort selbst verlässt den Computer nicht. Ans Auto geht nur ein daraus abgeleiteter Schlüssel.
4. **Neustart nach der Installation:** **Sauberer Neustart (empfohlen)** lassen.

Dann auf **Installieren** klicken:

- Der Installer fragt nach dem **Root-Passwort** der Head Unit. Auf Wunsch merkt er es sich sicher im Passwortspeicher des Computers. Dafür das Häkchen bei **Root-Passwort … merken** setzen.
- Er zeigt an, was er vorhat, und fragt nach einer Bestätigung mit Warnhinweis. Mit **OK** geht es los.
- Er überträgt und prüft alles auf der Head Unit. Schlägt eine Prüfung fehl, ändert er nichts.
- Er startet die Head Unit neu. Bildschirm und Ton sind dabei etwa drei Minuten aus. Das ist normal.
- Danach bittet er Sie, im iDrive **Media/Radio → Apps** zu öffnen. Das bestätigt die neue Version. Erst dann im Installer auf **OK** klicken.

Am Ende steht im Fenster **OK: iDrive läuft mit Store …**. Jetzt können Sie das ENET-Kabel abziehen.

Der Installer legt vor jeder Änderung eine Sicherung der betroffenen Einstellungen auf dem Computer an.

## 5. Store im Auto aktualisieren

Ist der Store einmal installiert, brauchen Sie für Updates keinen Computer mehr. Sie gehen direkt von der installierten auf die neueste Version, ohne Zwischenschritte.

1. Auto parken und die Stromversorgung sichern, zum Beispiel mit laufendem Motor oder einem Ladegerät.
2. Im iDrive **Media/Radio → Apps → Heim-WLAN** öffnen und mit dem Heim-WLAN verbinden, falls das Auto nicht schon verbunden ist.
3. **Apps → Store-Einstellungen → Nach Updates suchen** wählen.
4. Gibt es eine neuere Version, erscheint **Store aktualisieren**. Unter **Versionshinweise** steht, was neu ist.
5. **Store aktualisieren** wählen, den Hinweis lesen und **Zustimmen und aktualisieren** wählen. Der Download läuft im Hintergrund.
6. Ist das Update bereit, **iDrive neu starten** und **Zustimmen und neu starten** wählen.
7. Nach dem Neustart einmal **Media/Radio → Apps** öffnen. Damit ist die neue Version bestätigt. Ohne diesen Schritt kehrt der nächste Start zur vorherigen Version zurück.

Bei älteren Store-Versionen können einzelne Menüpunkte noch englisch oder etwas anders heißen.

Alternativ aktualisiert der Installer auf dieselbe Weise wie bei der Installation: Fenster öffnen, **Auto suchen**, **Installieren**.

## Wenn etwas nicht klappt

- **Auto wird nicht gefunden:** Zündung an? Kabel fest eingesteckt? Eine Minute warten. Unter Windows die Firewall-Abfrage mit **Zugriff zulassen** beantworten. Unter **Erweiterte Einstellungen** kann die Adresse der Head Unit von Hand eingetragen werden.
- **Anmeldung abgelehnt:** Das Root-Passwort stimmt nicht. Der Installer fragt erneut. Ein gemerktes falsches Passwort löscht er dabei.
- **Die Head Unit ist über SSH nicht erreichbar:** SSH ist nicht freigeschaltet. Das muss vor der Installation erledigt sein.
- **Nach dem Neustart fehlt der Store unter Apps:** Im Installer **Start prüfen** wählen. Hilft das nicht, **Supportdatei** wählen und die Datei mit der Fehlerbeschreibung in einem [GitHub-Issue](https://github.com/elsi06/entrynav2_store/issues) teilen. Sie enthält keine WLAN-Namen oder Schlüssel. Bitte vorher durchlesen.
- **Zu einer älteren Version zurück:** Unter **Store-Version** die ältere Version wählen und **Installieren** klicken.
