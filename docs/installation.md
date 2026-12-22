# Installation von Invoice Service Germany

Für die Entwicklungsfassung nur synthetische Daten verwenden. Beide Wege
liefern dieselbe REST-API und optional die eingebaute UI ohne Frontend-Build.
Für [PDF- und Bildanlagen](anlagen.md) gilt standardmäßig
`MAX_ATTACHMENT_MIB=10` in der Containerumgebung. Möglich sind ganze Werte
von 5 bis 20. Dasselbe Limit für alle Instanzen und die CLI verwenden.
Am Reverse Proxy mindestens 11 MiB je Upload zulassen, bei einem höheren
Anlagenlimit mindestens 1 MiB mehr als das Limit. Arbeitsspeicher und
temporären Speicher für die lokale Dokumentverarbeitung dimensionieren.

Die Migration `0011` erweitert unter MariaDB und MySQL die Spalten für
Rechnungs-PDFs und Entwürfe auf `LONGBLOB`. Vor dem Update sichern, die
Wartungszeit und freien Speicher für Tabellenänderungen einplanen und
`max_allowed_packet` passend zu den größten Dokumenten einstellen.
Beim Standardlimit von 10 MiB sind 64 MiB Paketgröße empfohlen, bei
20 MiB Anlagen 128 MiB. Der Datenbanktreiber kann Binärwerte als Hextext
übertragen. Eine 10-MiB-Anlage belegt im Entwurfs-INSERT dadurch rund
27 MiB. Nach einer Änderung alle Datenbankverbindungen neu aufbauen. SQLite benötigt keine Spaltenänderung.
Ein Rückbau wird bei inkompatiblen gespeicherten Daten abgebrochen.
Die folgenden Befehle beginnen im Projektverzeichnis.

## Docker Compose

Docker mit [Compose ab 2.30](https://docs.docker.com/compose/how-tos/environment-variables/set-environment-variables)
verwenden. Der Build lädt Python-Pakete, Java und den per SHA-256 geprüften
veraPDF-Installer. Die spätere Dokumentenprüfung läuft lokal. Der Prozess
läuft mit UID 10001, migriert beim Start und lauscht am Host auf
`127.0.0.1:8080`. Mit `API_PORT` kann der Host-Port geändert werden.

```bash
docker compose up -d --build --wait
docker compose exec -T api invoices check-db
docker compose exec -T api invoices create-issuer examples/issuer.json
```

Die zurückgegebene UUID für `ISSUER_ID` einsetzen. Für einen reinen
Browserzugang entfällt die Schlüsselerstellung. Die CLI zeigt den Schlüssel
einmalig an. Nur an einem privaten Terminal erzeugen, sicher verwahren und
keine Ausgabe in Logs übernehmen.

```bash
docker compose exec -T api invoices create-key "$ISSUER_ID" \
  --scope issuer:read --scope invoice:preview --scope invoice:issue --scope invoice:read
```

Für den [CLI-Zugriff](cli.md) den Schlüssel auf dem Client als `INVOICE_KEY`
bereitstellen. Für den ersten Lesetest im Container kann Compose die bereits
gesetzte Variable übernehmen.

```bash
docker compose exec -T -e INVOICE_KEY api invoices issuer
docker compose restart api
docker compose exec -T api invoices check-db
```

Das benannte Volume `invoices` hält SQLite unter `/data/invoices.db` und das
lokale Archiv unter `/data/archive`. Projektname und Volume bei Updates
beibehalten. `docker compose down` behält die Daten. Die Option `--volumes`
löscht sie. Vor einem Update Schreibzugriffe und laufende Aufträge beenden,
den Dienst stoppen, Datenbank und Archiv konsistent sichern und die
[Upgrade-Hinweise](entwicklung.md) beachten. Nur eine Instanz migrieren lassen.
Ein Volume allein ersetzt weder Backups noch den Schutz vor Veränderungen.

## Update auf weitere Einheiten und Positionsrabatte

Nach einer Sicherung alle Instanzen zusammen aktualisieren. Die Migration
`0012` kennzeichnet die erweiterte Struktur der gespeicherten Positionen.
Sie schreibt weder Entwürfe noch Originale um. Bei einem Rückbau auf
`0011` prüft der Dienst Rechnungen und Entwürfe einschließlich derer mit
Anlagen. Enthalten sie neue Einheiten, mehrere Pauschalen oder Rabatte,
bricht der Rückbau ab. Ältere Clients und Dienstversionen können solche
Aufträge nicht lesen. Vor der ersten Nutzung auch die CLI aktualisieren
und geöffnete Eingabeformulare neu laden.

## Update auf Gründungsmodus und Entwürfe

Nach Sicherung und Stopp aller Instanzen mit `invoices migrate` auf `0012`
aktualisieren und mit `invoices check-db` prüfen. Der Schritt `0010` ergänzt
`invoice_drafts` und erweitert den Platz für Rechte in `api_keys`.
Bestehende API-Schlüssel erhalten keine zusätzlichen Rechte. Die
[Entwurfsverwaltung](vertraege.md#gründungsmodus-und-entwürfe) erfordert
`draft:manage`. Bearbeiter in der Oberfläche können Entwürfe ihres
Unternehmens verwalten. Die Datenbank enthält damit auch nicht ausgestellte
Rechnungsdaten samt Anlagen. Bei Speicherung und Sicherung entsprechend
schützen. Die standardmäßig bis zu 10 MiB großen Anlagen benötigen durch
Base64-Kodierung zusammen bis zu rund 13,4 MiB zuzüglich der Rechnungsdaten.
Gespeicherte Entwürfe ohne Anlagen bleiben lesbar.

CLI und Dienst gemeinsam aktualisieren, offene Formulare neu laden.
Ein Rückbau auf `0009` ist mit gespeicherten Entwürfen, Schlüsseln
mit Entwurfsrecht oder inkompatiblen Profilen gesperrt. Die Prüfung umfasst
alle Profilversionen und gespeicherten Belege. Ältere Anwendungen können
Profile ohne Steuernummer oder mit USt-IdNr. nicht verarbeiten. Für eine Rückkehr
zur Vorgängerversion die vollständige konsistente Sicherung verwenden.

## Plattformbetrieb

[Einrichtung und Aufrufe](plattformen.md) für Dienste mit mehreren Unternehmen.
Migration `0009` ergänzt Plattformen, Zuordnungen, Schlüssel und Ereignisse.
Vor dem Update die Datenbank und das Archiv wie oben beschrieben sichern.
Bestehende Unternehmen bleiben eigenständig. Kein Benutzer erhält durch das
Update zusätzliche Rechte. Ein Rückbau der Migration ist nach der ersten
Plattformanlage gesperrt. Alle geöffneten Formulare nach dem Update neu laden.

## Update auf konfigurierbare Rechnungspräfixe

Bestehende Profile und Belege ohne Präfixfeld behalten `RE`. Das Präfix
liegt im versionierten Profil. Für die Sperre zählen die vorhandenen
Nummernvergaben aller Jahre. Es ist keine Datenmigration erforderlich.
Vor der ersten Ausstellung das [Rechnungspräfix](vertraege.md#rechnungspräfix)
prüfen und offene Vorschauen neu erstellen, da das Profil in den
Fingerabdruck einfließt. Den Dienst und die CLI zusammen aktualisieren.
Exportprogramme müssen Dateinamen mit abweichenden Präfixen unterstützen.

## Update auf Steuersätze je Position

Für bestehende Profile ohne `default_tax_rate` gilt bei Regelbesteuerung
der Regelsatz von 19 %. Seit `de-3` ändert das Leistungsdatum weder den
Regelsatz noch den ermäßigten Satz von 7 %. Frühere Originale werden bei
der Exportprüfung nach ihrer ursprünglichen Regelversion geprüft. Die Kleinunternehmerregelung
bleibt unverändert. Nach dem Update sind drei Punkte wichtig.

1. **Vorschauen erneuern.** Mit der Steuerregelversion `de-3`
   ändern sich die Fingerabdrücke. Gespeicherte Entwürfe bleiben bestehen.
   Bei historischen Leistungszeiträumen den passenden Satz manuell wählen. Vor einer Ausstellung die neue
   Vorschau prüfen. Bei unklarem Ausgang eines früheren Auftrags zuerst
   [den bestehenden Vorgang ermitteln](cli.md#nach-einer-unterbrechung). Vergebene Nummern und
   ausgestellte Originale bleiben erhalten.
2. **CSV-Import prüfen.** Die [Buchhaltungsübersicht](buchhaltung.md)
   enthält je Beleg eine Zeile pro Steuersatz. Wiederholte Belegnummern
   sind bei Mischbelegen zu erwarten. Für die Beleganzahl das Manifest
   nutzen. Die Beträge aller zugehörigen Zeilen ergeben die Belegsumme.
3. **Briefpapier prüfen.** Bei [Minimal und Schlicht](vorlagen.md)
   haben sich Briefkopf und Adressfeld geändert. Für den Postversand
   einen Probeausdruck in Originalgröße verwenden.

## Nativ mit uv

Python 3.15, uv, ein POSIX-Dateisystem, Java 21 und die Werkzeuge aus
[Entwicklung](entwicklung.md) für den veraPDF-Installer bereitstellen.
Die Laufzeit lässt sich ohne Entwicklungsabhängigkeiten installieren.

```bash
uv sync --locked --no-dev --no-editable
export VERAPDF_HOME="$(pwd -P)/.venv/vera"
bash tools/install-verapdf.sh "$VERAPDF_HOME"
export PATH="$PWD/.venv/bin:$VERAPDF_HOME:$PATH"
export DATABASE_URL="sqlite:///$PWD/data/invoices.db"
export ARCHIVE_ROOT="$PWD/data/archive"
export UI_ENABLED=false
invoices migrate
invoices check-db
invoices create-issuer examples/issuer.json
uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080 \
  --no-access-log --no-proxy-headers
```

Den Installer einmalig mit einem noch nicht vorhandenen absoluten Zielpfad
ausführen. Zulässig sind ASCII-Buchstaben, Ziffern, Unterstrich,
Bindestrich, Punkt und Schrägstrich. Leere Pfadbestandteile sowie `.` und `..`
als eigene Bestandteile sind unzulässig. Bestehende Ziele einschließlich
defekter symbolischer Links werden abgelehnt. Vorhandene Elternpfade müssen
durchsuchbare Ordner sein. Links auf solche Ordner sind zulässig, defekte Links
und Dateien im Elternpfad nicht. Noch fehlende Ordner sind zulässig. Die Prüfung
schützt nicht vor gleichzeitigen Änderungen am Dateisystem. Liegt das Projekt unter einem
unzulässigen Pfad, die Zuweisung von `VERAPDF_HOME` im Beispiel durch ein
geeignetes absolutes Ziel außerhalb des Projekts ersetzen.
Die Umgebung für alle künftigen Prozesse einschließlich der Betreiber-CLI
beibehalten. Bei einem Neustart Aussteller und Schlüssel weiterverwenden.
Neue Schlüssel entstehen mit `invoices create-key` wie oben ohne das
Compose-Präfix. Für den nativen UI-Betrieb gilt die
[Proxy-Anleitung](oberflaeche.md).

## Datenbank und optionale Dienste

SQLite ist für den Einstieg voreingestellt. Für mehrere gleichzeitige Clients
eine eigene leere Datenbank mit utf8mb4 und eigenem Benutzer in MariaDB 11.8
oder MySQL 8.4 bereitstellen. Vor dem ersten Start die passende URL wählen,
Sonderzeichen in Benutzer und Passwort URL-kodieren und die Verbindung
absichern. Für Container muss der Host vom Container aus erreichbar sein.

| Datenbank | Beispiel für DATABASE_URL |
| --- | --- |
| MariaDB | `mariadb+pymysql://USER:PASSWORD@db.internal:3306/invoices` |
| MySQL | `mysql+pymysql://USER:PASSWORD@db.internal:3306/invoices` |

Nativ die Variablen in der Prozessumgebung setzen. Compose verwendet die
[Standarddatei](../examples/runtime.env). Für eigene Einstellungen
`INVOICE_ENV_FILE` auf eine geschützte Datei außerhalb des Repositorys
setzen, etwa `export INVOICE_ENV_FILE="$HOME/.config/invoices/runtime.env"`.
Je Zeile `NAME=Wert` ohne Shell-Anführungszeichen. Die Datei wird roh gelesen.
Dort ebenfalls bei Bedarf [S3](archiv.md) und den Schlüssel für
[SMTP je Unternehmen](versand.md) bereitstellen. Wer Docker administriert,
kann Container-Variablen lesen. Konfigurationsausgaben vertraulich halten.
Eine geänderte URL kopiert keine Bestandsdaten. Die Pfade lokaler Archive
und den SMTP-Schlüssel auch bei einem Datenbankwechsel erhalten.

## Oberfläche hinter Tinyauth

Zuerst ein Unternehmen anlegen und die [Voraussetzungen für Tinyauth und
Caddy](oberflaeche.md#voraussetzungen) erfüllen. Tinyauth und Caddy teilen
ein separates vertrauenswürdiges Docker-Netz. Nur Caddy verbindet dieses Netz
mit dem Dienst. Der Rechnungsdienst selbst veröffentlicht im UI-Betrieb
[keinen Backend-Port](https://docs.docker.com/reference/compose-file/merge/).
Caddy nimmt auf Loopback HTTPS für die UI und separat HTTP für `/v1/` an.
Für externen Zugriff einen vertrauenswürdigen Zugang einrichten.
Der HTTPS-Name muss auf den Zugang zeigen und Caddy muss ein gültiges Zertifikat
erhalten können. Bei rein lokalem Betrieb kann ein Name unter `.localhost`
mit Caddys eigener, im Browser gezielt zu vertrauender CA verwendet werden.

Beispiel für ein bestehendes privates Netz mit Tinyauth unter dem DNS-Namen
`tinyauth`. Zuerst `UI_PROVIDER` und `UI_ACCESS` gemäß der
[UI-Konfiguration](oberflaeche.md#konfiguration) setzen. Den stabilen
[OIDC-Identifikator](https://tinyauth.app/docs/reference/headers/) und die
Aussteller-UUID einsetzen. Compose bildet den Browser-Ursprung aus `UI_HOST`
und `UI_PORT`. Das Proxygeheimnis aus einem geschützten Speicher laden.
Für einen lokalen Test erzeugt der folgende Befehl ein neues Geheimnis.

```bash
export AUTH_NETWORK=login-intern
export TINYAUTH_UPSTREAM=tinyauth:3000
export UI_HOST=rechnungen.example.org
export UI_PROXY_SECRET="$(openssl rand -hex 32)"
docker compose down
docker compose -f compose.yaml -f compose.ui.yaml up -d --build --wait
```

Die UI liegt unter `https://rechnungen.example.org/ui/`. Der optionale
`UI_PORT` ist standardmäßig 443 und Teil des geprüften Browser-Ursprungs.
Bei Änderungen der Zuordnungen die Container mit denselben beiden Dateien
neu erstellen. Für die Rückkehr zum API-Betrieb zuerst beide Dateien mit
`down` verwenden und danach nur mit `compose.yaml` starten. Ein Benutzer
erhält ausschließlich die in [UI_ACCESS](oberflaeche.md#konfiguration)
explizit zugewiesenen Rechte. API-Schlüssel gehören nicht in den Browser.
