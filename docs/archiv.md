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

Nur die unveränderte ZUGFeRD-PDF liegt im Archiv. Ihr XML bleibt extrahierbar.
Darin enthaltene [PDF- und Bildanlagen](anlagen.md) teilen sich Aufbewahrung,
Zugriff und Integritätsprüfung mit der Rechnung. Beim Wiederherstellungstest
die ausgegebenen Anlagen aus dem XML abrufen und mit bekannten Prüfsummen der
Ausgabedateien vergleichen. HEIC und HEIF liegen dort als JPG vor. Bei gewählter
Metadatenentfernung sind auch JPG, JPEG und PNG neu kodiert.
Die Datenbank enthält das Original, Bezüge, Ereignisprüfsummen und bei S3 die
technische Quittung. Datenbank und Archiv getrennt sichern und gemeinsam
wiederherstellen. Lokale Dateirechte schützen nicht vor privilegierten Änderungen.
Ein unabhängiger Nachweis für den Ereignisindex, regelmäßige Integritätsprüfungen
des Gesamtbestands und ein praktischer Restore bleiben Teil der Betriebsfreigabe.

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
  Zielhash, die Version, den Digest, die bestätigte Sperrfrist in UTC-Sekunden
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
