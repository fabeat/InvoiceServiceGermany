# Archivierung je Unternehmenskonto

Bei der ersten verbindlichen Speicherung werden die Archivwahl und das
aufgelöste Ziel gemeinsam mit Nummer und geprüftem Original festgeschrieben.
Vorher dürfen Berechtigte die Auswahl über [API](vertraege.md#archivwahl-je-unternehmenskonto),
[Oberfläche](oberflaeche.md#archivwahl) oder die lokale Betreiber-CLI ändern.
Ein Konto ist der Aussteller. Ein Rechnungsempfänger hat keinen Zugriff auf diese Wahl.

| Modus | Speicherung und Abruf |
| --- | --- |
| `local` | Standard. Private POSIX-Ablage unter dem absoluten `ARCHIVE_ROOT`. Bei der [Migration](entwicklung.md#umstieg-auf-die-archivwahl) denselben Pfad verwenden. |
| `disabled` | Der Client archiviert. Der Dienst behält Rechnungsdaten und PDF, prüft den Hash und extrahiert das XML beim Abruf. |
| `s3` | Versionierter Bucket mit Object Lock. Der Dienst fordert für jedes Objekt explizit `COMPLIANCE` und ein absolutes Sperrende an und prüft das Ergebnis. |

Vor dem Einzelabruf, Versand und Buchhaltungsexport vergleicht der Dienst
die Ausstellerkennung im eingebetteten XML mit dem berechtigten Unternehmen.
Auch Rechnungsnummer, Datum und Belegart müssen übereinstimmen. Bei einer
Abweichung gibt der Dienst das Original nicht heraus.

Das Archiv enthält pro Beleg die vollständige ZUGFeRD-PDF, bei Bedarf
[clientseitig verschlüsselt](#clientseitige-verschlüsselung-für-s3). Ihr XML bleibt extrahierbar.
Darin enthaltene [PDF- und Bildanlagen](anlagen.md) teilen sich Aufbewahrung,
Zugriff und Integritätsprüfung mit der Rechnung. Beim Wiederherstellungstest
die ausgegebenen Anlagen aus dem XML abrufen und mit bekannten Prüfsummen der
Ausgabedateien vergleichen. HEIC und HEIF liegen dort als JPG vor. Bei gewählter
Metadatenentfernung sind auch JPG, JPEG und PNG neu kodiert.
Die Datenbank enthält das Original, Bezüge, Ereignisprüfsummen und bei S3 die
technische Quittung. Datenbank und Archiv getrennt sichern und gemeinsam
wiederherstellen. Lokale Dateirechte schützen nicht vor privilegierten Änderungen.
Ein unabhängig geschützter Prüfbericht und ein praktischer Wiederherstellungstest
bleiben Teil der Betriebsfreigabe.

## Lokalen Bestand prüfen

Die Anwendung schreibt Originale mit Modus `0400` in private Verzeichnisse.
Lesen und erneutes Ablegen verlangen genau einen Dateilink und das Dienstkonto
als Eigentümer. Zugriffe koordinieren sich über `flock` auf dem Verzeichnis
des Ausstellers. Das Dateisystem muss POSIX-Rechte, Hardlinks, Verzeichnissperren
und `fsync` unterstützen. Vor einem Update restaurierte oder mit anderen
Rechten kopierte Bestände kontrollieren. Die Prüfung ändert keine Dateirechte
und repariert keine Originale.

Bei einem Abbruch vor dem Anlegen des endgültigen Dateinamens kann eine
temporäre Datei zurückbleiben. Beim erneuten Speichern desselben Belegs
verwendet der Dienst sie nur, wenn genau ein Kandidat zum Aussteller und
zur Beleg-ID passt, die Datei privat und schreibgeschützt ist, nur einen
Link hat und ihr Inhalt bytegenau dem auszustellenden Original entspricht.
Nach einem Abbruch unmittelbar nach dem Anlegen des endgültigen Namens
kann der Dienst den noch vorhandenen temporären Link auf dasselbe Original
beim Wiederholen entfernen. Unklare, unvollständige oder abweichende
Dateien bleiben für die Bestandsprüfung erhalten. Auffällige Einträge
vor einer manuellen Bereinigung unabhängig sichern und untersuchen.

Die Betreiber-CLI prüft jeweils ein an das lokale Ziel gebundenes Unternehmen.
`DATABASE_URL` und `ARCHIVE_ROOT` müssen zur Installation passen. Aus einem
privaten Arbeitsverzeichnis außerhalb des Archivs ausführen. Für jeden Lauf
einen neuen Dateinamen wählen.

```bash
umask 077
set -C
invoices check-archive "$ISSUER_ID" > erstpruefung.json
```

Nach erfolgreicher Prüfung den Bericht getrennt und gegen Änderungen schützen.
Für die nächste Kontrolle die letzte geschützte Fassung nur lesbar einbinden.

```bash
umask 077
set -C
INVOICE_FILE_ROOT=/nachweise invoices check-archive "$ISSUER_ID" --baseline vorher.json > folgepruefung.json
```

| Exitcode | Bedeutung und Reaktion |
| --- | --- |
| 0 | Kein Befund. Bericht prüfen und unabhängig sichern. |
| 1 | Abweichungen oder offene Aufträge. Bericht sichern, Ursache klären, nach Abschluss bzw. Wiederherstellung erneut prüfen. |
| 2 | Prüfung nicht durchführbar, etwa bei falschem Archivziel, ungültigem Vergleichsbericht oder fehlerhafter Datenbankkonfiguration. Fehlermeldung auf Standardfehler prüfen. Es entsteht kein JSON-Bericht. |

Der [JSON-Bericht](../schemas/archive-audit.v1.json) enthält Aussteller-ID,
Zeitpunkte, Anzahlen und je erfolgreich geprüftem Beleg ID, Nummer, PDF-Prüfsumme
und die letzte nachgerechnete Ereignisprüfsumme. Vertraulich behandeln.
`--baseline` akzeptiert einen fehlerfreien Bericht desselben Ausstellers mit
mindestens einem geprüften Beleg. Weitere Belege sind zulässig. Der Vergleich
erkennt fehlende oder abweichende frühere Nachweise auch nach einem Rollback
von Datenbank und Dateibestand. Die Echtheit der Vergleichsdatei muss der
Betreiber sicherstellen.

| Befund | Prüfung |
| --- | --- |
| `pending` | Ausstellung oder Archivierung läuft noch. |
| `numbering` | Nummernfolge je Jahr einschließlich alter Aufträge, Zähler oder leerer gebundener Bestand stimmen nicht. |
| `invalid_data`, `invalid_events` | Daten, Bezüge oder die verketteten Ereignisprüfsummen des ausgestellten Belegs stimmen nicht. |
| `database_copy`, `invalid_original` | Datenbankkopie bzw. Archivdatei fehlt oder ist fehlerhaft. Die Datei durchläuft auch die [Hybridprüfung](buchhaltung.md#fehler-und-verlauf). |
| `unexpected_file` | Zusätzliche Verzeichniseinträge ohne passende Belegzuordnung. `unexpected_files` nennt die Anzahl. |
| `missing_evidence`, `changed_evidence` | Früherer Nachweis lässt sich nicht mehr vollständig bestätigen oder hat sich geändert. |

**Betrieb.** Den Aufruf regelmäßig je Aussteller einplanen, beispielsweise
nachts und nach jeder Wiederherstellung. Exitcodes überwachen und Fehler
eskalieren. Die Anwendung installiert keinen Zeitgeber auf dem Host.
Möglichst ohne parallele Schreibvorgänge prüfen. Datenbank und Dateisystem
haben keinen gemeinsamen atomaren Lesestand. Bei paralleler Ausstellung
auffällige Ergebnisse in einem ruhigen Zeitfenster nachprüfen.
Einen fehlerhaften oder unvollständigen Lauf nie zum Vergleichsstand machen.

Wer die VM einschließlich Datenbank, Archiv und aller Berichte kontrolliert,
kann die Prüfgrundlage ändern. Getrennte Zugriffsrechte, unabhängige
unveränderliche Sicherungen, Wiederherstellungsübungen sowie dokumentierte
Kontrollen sind Aufgaben des Betreibers. Der Bericht ist weder ein
Ersatz für die Originale noch ein umfassender Prüfungsexport. Siehe
[Freigabeprüfung](freigabe.md) und
[GoBD, Rz. 110–111](https://ao.bundesfinanzministerium.de/ao/2026/Anhaenge/BMF-Schreiben-und-gleichlautende-Laendererlasse/Anhang-33/inhalt.html).

## Archiv über die Betreiber-CLI wählen

Mit der UUID des Ausstellers als `ISSUER_ID` zuerst die aktuelle Wahl abrufen.
Beim Ändern den gelesenen Wert von `version` verwenden. Das Beispiel wählt
das lokale Archiv bei Version 1.

```bash
uv run invoices get-archive "$ISSUER_ID"
uv run invoices set-archive "$ISSUER_ID" local --version 1
```

## S3 einrichten

`ARCHIVE_S3_CONFIG` enthält JSON mit der optionalen globalen Vorgabe `default`
und optionalen vollständigen Einstellungen unter `accounts` je Aussteller-UUID.
Ein Kontoeintrag hat Vorrang. Die Zugangsdaten selbst über die benannten
Umgebungsvariablen des Dienstes bereitstellen. Keine Schlüssel in JSON, in der
CLI, in Beispieldateien oder im Browser übergeben. Die folgenden Adressen sind
synthetisch.

```json
{
  "default": {
    "endpoint": "https://s3.example.org",
    "region": "eu-central-1",
    "bucket": "invoice-test",
    "prefix": "originals/",
    "retention_years": 8,
    "access_key_env": "INVOICE_S3_ACCESS",
    "secret_key_env": "INVOICE_S3_SECRET"
  },
  "accounts": {
    "11111111-1111-4111-8111-111111111111": {
      "endpoint": "https://storage.example.org",
      "region": "eu-central-1",
      "bucket": "account-test",
      "prefix": "",
      "retention_years": 10,
      "access_key_env": "ACCOUNT_S3_ACCESS",
      "secret_key_env": "ACCOUNT_S3_SECRET"
    }
  }
}
```

Der Dienst verwendet HTTPS, S3-Pfadadressierung und Signature V4. Das optionale
Präfix besteht aus mit `/` abgeschlossenen Segmenten mit Buchstaben, Ziffern,
Unterstrich und Bindestrich. Der Schlüssel darunter lautet
`<Aussteller-UUID ohne Bindestriche>/<Beleg-UUID ohne Bindestriche>.pdf`.
Bei clientseitiger Verschlüsselung lautet die Endung `.enc`.
Endpunkt, Region, Bucket, Präfix und Frist gehören zur festen Konfiguration.
Auch eine Änderung der globalen Vorgabe darf bestehende Konten nicht umleiten.
Deren bisheriges Ziel vor dem Wechsel als Konto-Override eintragen.
Zugangsdaten und ihre Referenzen dürfen rotieren. Alle Instanzen mit derselben
Konfiguration neu starten.

`retention_years` ist explizit mit 8 bis 99 vollen Folgejahren zu setzen. Bei
Ausstellung im Jahr 2026 und dem Beispielwert 8 beginnt der erste Zeitpunkt
nach der Sperre am 1. Januar 2035 um 00:00 UTC. Vor Aktivierung die nötige
Frist je Unterlagenart und Betreiber klären. Der Dienst löscht nichts bei
Fristablauf. Verlängerungen, laufende Verfahren und Legal Holds separat überwachen.

## Anbieter und Wiederanlauf prüfen

* Vor der Wahl prüfen, dass das Konto nur die notwendigen Bucket- und
  Objektberechtigungen besitzt. Erforderlich sind Versions- und Lock-Abfrage,
  Versionsliste, bedingtes Schreiben mit Sperre sowie versionsbezogenes Lesen
  einschließlich SHA-256 und Sperrmetadaten. Schlüsselverwaltung, Zuständigkeit
  für Legal Holds und Löschverbote im Betrieb klären. Die Bucket-Richtlinie
  muss für die Archivschlüssel unbedingtes Schreiben, weitere Schreiber,
  Löschmarker und Versionslöschungen ausschließen. Insbesondere `DeleteObject`
  und `DeleteObjectVersion` sperren und `If-None-Match: *` erzwingen.
  Vor und nach dem Lesen prüft der Dienst die Versionsliste. Eine spätere
  Änderung durch andere Berechtigte lässt sich mit getrennten S3-Aufrufen
  nicht ausschließen. Keine SDK-Debugprotokolle.
* `s3_available` zeigt eine passende Konfiguration an. Beim Speichern der
  Archivwahl und vor dem Schreiben prüft der Dienst Versionierung und Object
  Lock. Bei ungültiger S3-Konfiguration stehen `local` und `disabled` weiter
  zur Wahl. Gebundene S3-Konten wechseln niemals automatisch den Modus.
  Die verbindliche Bestätigung pro Beleg erfolgt nach dem Zurücklesen
  seiner konkreten Version. Die [Object-Lock-Dokumentation](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html)
  erläutert, weshalb zusätzliche Versionen und Löschmarker gesondert geprüft werden.
* Ein [bedingtes PUT](https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutObject.html)
  verwendet `If-None-Match: *`. Der Dienst liest die einzige Version zurück
  und prüft ID, Bytes, SHA-256, Modus und Frist. Die Quittung hält den
  Zielhash, die Version, den SHA-256-Wert des Originals, gegebenenfalls
  den SHA-256-Wert des verschlüsselten Objekts, die bestätigte Sperrfrist in UTC-Sekunden
  und den gemeldeten aktiven Legal Hold fest. Fehlt der Hold-Header, ist
  kein aktiver Hold nachgewiesen. Ein Hold ersetzt keine Compliance-Sperre.
* Bei HTTP 202 mit `archive_pending` den Status unter `Location` abfragen.
  Der Dienst gleicht nach einem Timeout die bestehende Version ab. Bei
  anderen Bytes, einer zweiten Version, einem Löschmarker oder ungeklärter
  Sperre bleibt die Ausgabe gesperrt. Kein Ausweichen auf eine lokale Kopie.
  Bei verlorenem Zugang die Referenzen wiederherstellen und den
  [automatischen Wiederanlauf](entwicklung.md#archiv-und-wiederanlauf) prüfen.
  Keine Objekte zur Fehlerbehebung löschen oder ersetzen.
* Die automatisierten Tests verwenden ausschließlich lokale Simulationen.
  Vor produktiver Nutzung die tatsächlichen Speicherbedingungen, Zugriffsrechte,
  Sperrfristen, Versionslisten und Wiederherstellung beim Anbieter prüfen.
  Es gibt keine GoBD-Freigabe.

## Clientseitige Verschlüsselung für S3

Standardmäßig ist diese Funktion aus. Mit ihr verlässt die gesamte PDF
einschließlich XML, Logo und Anlagen den Dienst in Richtung S3 nur verschlüsselt.
Object Lock im Modus `COMPLIANCE` bleibt erforderlich. S3 sieht weiterhin
Bucket, Präfix, Aussteller- und Beleg-UUID, Schlüsselkennung, Größe, Zeitpunkte
und Sperrdaten. Der Dienst und seine Datenbank haben Zugriff auf das Original.
Datenbanksicherungen, Downloads, E-Mails und Exporte separat schützen.

### Einrichtung

1. Einen zufälligen 32-Byte-Schlüssel außerhalb des S3-Anbieters erzeugen und
   getrennt sichern. In einer geschützten Umgebung liefert etwa
   `openssl rand -base64 32` die nötige Standard-Base64-Darstellung mit Padding.
   Den Wert ohne Zeilenumbruch ausschließlich über die Geheimnisverwaltung an
   alle Instanzen liefern. Keine Passwörter, S3-Zugangsdaten oder SMTP-Schlüssel
   wiederverwenden. Pro Unternehmen sind separate Schlüssel möglich.
2. In `ARCHIVE_S3_CONFIG` das folgende Feld dem vollständigen Ziel unter
   `default` oder `accounts` hinzufügen. Ein Kontoeintrag ersetzt die gesamte
   Vorgabe einschließlich der Verschlüsselung. Die Werte unter `keys` sind
   Namen von Umgebungsvariablen. Als öffentliche Kennung 1 bis 32 ASCII-Zeichen
   aus Buchstaben, Ziffern, Unterstrich und Bindestrich wählen.

```json
{
  "encryption": {
    "active_key": "v1",
    "keys": {"v1": "INVOICE_ARCHIVE_V1"}
  }
}
```

3. Alle Instanzen einheitlich konfigurieren und neu starten. Vor der ersten
   Ausstellung das Ziel kontrollieren und mit der gelesenen Version auswählen.
   Beispiel für Version 1 mit verpflichtender Verschlüsselung aus Sicht des Clients.

```bash
uv run invoices get-archive "$ISSUER_ID"
uv run invoices set-archive "$ISSUER_ID" s3 --version 1 --require-encryption
```

Die [API](vertraege.md#archivwahl-je-unternehmenskonto) erlaubt dieselbe
Prüfung mit `s3_encrypted: true`. Die UI übermittelt die angezeigte Erwartung.
Bereits die Auswahl merkt sich Prüfwerte der Schlüssel. Ein versehentlich
entferntes Verschlüsselungsfeld kann dann keine Klartextausstellung auslösen.
Bis zur ersten Speicherung lässt sich die Archivwahl explizit ändern.

Soll S3 nach einer bewussten Umstellung durch den Betreiber ohne clientseitige
Verschlüsselung verwendet werden, zuerst `get-archive` prüfen. Nur wenn
`s3_plaintext_available` den Wert `true` hat, ist dieser
[direkte Wechsel](vertraege.md#archivwahl-je-unternehmenskonto) aus einer
bestehenden verschlüsselten Auswahl möglich. Die CLI verlangt dafür eine
ausdrückliche Bestätigung. Beispiel für die gelesene Version 2.

```bash
uv run invoices set-archive "$ISSUER_ID" s3 --version 2 --confirm-unencrypted
```

Das S3-Ziel erhält dann die PDF einschließlich XML und Anlagen im Klartext
über HTTPS. Bei einem unbeabsichtigten Konfigurationsfehler stattdessen die
ursprüngliche Konfiguration wiederherstellen.

**Bestandsschutz.** Die Verschlüsselungsart gehört zum festen Archivziel.
Bestehende gebundene Konten behalten ihre bisherige Konfiguration. Vor einer
globalen Umstellung für sie vollständige Ausnahmen unter `accounts` einrichten.
Ein Wechsel nach der ersten Speicherung erfordert ein neues Unternehmenskonto.
Migration `0006` schreibt keine alten Objekte um. Die
[Upgrade-Anleitung](entwicklung.md#migration-der-archivverschlüsselung) beachten.

### Schlüsselwechsel und Wiederherstellung

Einen neuen Schlüssel unter einer neuen Kennung hinzufügen. Zuerst alle
Instanzen mit beiden Versionen ausstatten, anschließend `active_key` wechseln.
Eine vorhandene Kennung darf nie mit einem anderen Schlüssel belegt werden.

```json
{
  "encryption": {
    "active_key": "v2",
    "keys": {"v1": "INVOICE_ARCHIVE_V1", "v2": "INVOICE_ARCHIVE_V2"}
  }
}
```

Neue Uploads nutzen die aktive Version. Bereits abgelegte Objekte behalten
ihre Version. Der Dienst prüft je Konto die gespeicherten SHA-256-Werte der
abgeleiteten Schlüssel. Fehlende oder geänderte registrierte Schlüssel
blockieren weitere Schreibvorgänge. Eine fehlende Umgebungsvariable für eine
konfigurierte Kennung macht das Ziel unbenutzbar. Bei einem Fehler die
ursprüngliche Konfiguration und die richtigen Schlüssel wiederherstellen.
Es gibt keinen Rückfall auf unverschlüsselte Speicherung.

Schlüssel aller Versionen so lange getrennt und wiederherstellbar halten,
wie Originale oder Sicherungen benötigt werden, auch bei verlängerten Sperren.
Die Wiederherstellung von Datenbank, Zielkonfiguration, Schlüsseln und Objekten
in einer isolierten Umgebung testen. Für jede Schlüsselversion PDF, XML und
Anlagen abrufen und die Prüfsummen abgleichen. Ohne zugehörige Schlüssel
lässt sich der verschlüsselte S3-Bestand allein nicht wiederherstellen.

### Speicherformat und Prüfung

Der Dienst verwendet [PyNaCl Aead](https://pynacl.readthedocs.io/en/latest/secret/)
mit [XChaCha20-Poly1305](https://doc.libsodium.org/secret-key_cryptography/aead/chacha20-poly1305/xchacha20-poly1305_construction).
Für jede PDF erzeugt er einen zufälligen 256-Bit-Datenschlüssel. Diesen schützt
ein pro Konto abgeleiteter Schlüssel. Beide Operationen erhalten jeweils eine
frische zufällige 192-Bit-Nonce. Der Betreiber behält die Schlüssel außerhalb
des Speicherdienstes, wie bei [clientseitiger S3-Verschlüsselung](https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingClientSideEncryption.html)
üblich. Das Dateiformat ist projektspezifisch.

* Der Kopf besteht aus ASCII `ISGE`, Versionsbyte `0x01`, einem Byte für die
  Kennungslänge und der ASCII-Kennung. Es folgen der geschützte Datenschlüssel
  (72 Byte) und die verschlüsselte PDF. Jeder Block enthält in dieser Reihenfolge
  Nonce (24 Byte), verschlüsselte Nutzdaten und Authentifizierungstag (16 Byte).
  S3 erhält `application/octet-stream`.
* Die Schlüsselableitung verwendet HKDF-SHA256 mit dem Schlüssel der Kennung,
  32 Byte Ausgabe, Salt `invoice-service-germany/archive/envelope/v1` und Info
  `issuer-kek`, Nullbyte und 16 binären Bytes der Aussteller-UUID.
* Der authentifizierte Kontext besteht aus Kopf, Länge der Zielkennung
  (4 Byte, Big Endian), Zielkennung in UTF-8 und den jeweils 16 binären Bytes
  der Aussteller- und Beleg-UUID in Netzwerkreihenfolge. Die exakte Zielkennung
  aus der Datenbank beginnt mit `xchacha20-poly1305-v1:` vor dem kompakten JSON
  aus `endpoint`, `region`, `bucket`, `prefix` und `retention_years` in dieser
  Reihenfolge. Vor dem Kontext stehen als zusätzliche authentifizierte Daten
  jeweils `wrap` oder `payload` und ein Nullbyte.
* Nach einem unklaren Upload prüft der Dienst die vorhandene Objektversion
  und vergleicht das entschlüsselte Original bytegenau. Er erzeugt zum Vergleich
  keine zweite verschlüsselte Fassung. Bei jedem Abruf prüft er die Quittung
  einschließlich Version, Ziel und beider SHA-256-Werte. Bei Abweichungen
  bleibt die Ausgabe gesperrt.

Der [Interoperabilitätstest](../tests/archive/test_envelope.py) liest das
Format unabhängig über die Bibliotheksfunktionen von libsodium.
