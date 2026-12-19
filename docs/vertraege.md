# Schnittstellen der ersten Version

Die [generierte API-Referenz](api.md) enthält die vollständige Liste der
Endpunkte mit Rechten, Beispielen, Parametern, Antworten und Feldbeschreibungen.
Die folgenden Erläuterungen ergänzen die Referenz um die fachlichen Abläufe.

Der [OpenAPI-Vertrag](../schemas/openapi.v1.json) beschreibt den implementierten
Stand einschließlich [PDF- und Bildanlagen](anlagen.md). Die geplanten Änderungen stehen im [P4-Plan](p4.md). Sie ändern
die geltenden Verträge erst mit Umsetzung und Abnahme.

Die [CLI](cli.md) und der [LLM-Skill](../.agents/skills/invoice-service-germany/SKILL.md)
verwenden dieselben REST-Aufrufe und Zugriffsrechte. Für die CLI ist bei der
Ausstellung der Fingerabdruck aus der Vorschau erforderlich. Er wird über
`X-Preview-Fingerprint` an den Dienst übergeben.

Bei [PDF- und Bildanlagen](anlagen.md#api) übertragen beide POST-Aufrufe das
JSON als Feld `invoice` in `multipart/form-data`. Je Eintrag in `attachments`
kommt ein Dateifeld mit dessen ID als Feldnamen hinzu. Dateiname, MIME-Typ und
Bytes müssen zur Quelldatei passen. Auch bei Wiederholung die Originaldateien
senden. Freigabe und Idempotenz umfassen Metadaten, Reihenfolge und Quellbytes.
Die ausgegebenen Dateien werden geprüft. Ohne Dateien genügt JSON.

## Beispielauftrag für Vorschau und Ausstellung

```json
{
  "schema_version": "1",
  "external_reference": "example-2026-11",
  "customer": {
    "name": "Musterfirma GmbH",
    "street": "Beispielweg 5",
    "postal_code": "10115",
    "city": "Berlin",
    "country": "DE",
    "capacity": "business"
  },
  "currency": "EUR",
  "service_period": {"start": "2026-11-01", "end": "2026-11-30"},
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Import von Bestandsdaten\nAbgleich mit dem Kundenportal",
      "quantity": "32",
      "unit": "HUR",
      "unit_net_cents": 10000,
      "tax_category": "standard"
    }
  ],
  "payment_terms_days": 14,
  "template": {"id": "classic"}
}
```

Der Schlüssel oder die UI-Berechtigung bestimmt den Aussteller. Eine externe
Referenz dient der Zuordnung beim Client. Sie ist kein Idempotenznachweis.
Der Client liefert weder Steuersumme und Endbetrag noch die endgültige Nummer.
Der Dienst validiert Steuerkategorie und anwendbaren Satz für den Leistungszeitraum.
Für den synthetischen Testfall mit 19 % gelten 320000 Cent netto, 60800 Cent
Steuer und 380800 Cent brutto. Unbekannte Felder und nicht unterstützte Fälle
scheitern eindeutig. Auch bei einer einzelnen Position keine Gleitkommazahlen.

### Positionen

`lines[].description` ist weiterhin die Pflichtbezeichnung (bis 160 Zeichen).
`lines[].details` ergänzt eine optionale Beschreibung mit 1 bis 500 Zeichen
und höchstens acht Eingabezeilen. Einen Zeilenumbruch in JSON als `\n`
schreiben. Die Grenzen gelten für die Eingabe einschließlich Leerzeichen
und Zeilenumbrüchen. Der Dienst prüft den Text vor dem Entfernen von Leerraum
an den Rändern. Reiner Leerraum, Tabulatoren und das unsichtbare Zeichen U+FEFF
sind unzulässig.
Ohne Beschreibung das Feld weglassen oder `null` senden. Beides erhält
den bisherigen Auftrags-Hash.
Eine Änderung am Text erfordert eine neue Vorschau, falls die Ausstellung
einen Vorschaufingerabdruck verwendet. Dieselbe Idempotenzkennung mit
geändertem Text ergibt HTTP 409.

Im PDF erscheint die Beschreibung unter der Bezeichnung. Im eingebetteten
XML stehen beide unter `SpecifiedTradeProduct` als `Name` und optionales
`Description`. Ein Vollstorno übernimmt beide Texte aus dem Original.
Für den Druck fasst der Dienst zusammengesetzte Umlaute zusammen und
setzt Umbrüche selbst. Im XML bleiben die Eingabezeichen erhalten.
Verbleibende kombinierende Zeichen, die der PDF-Prüfer nicht zuverlässig
auslesen kann, führen bei Vorschau und Ausstellung zu HTTP 422 mit
`unsupported_glyph`.

## Gestaltung

Im Ausstellerprofil legt `default_template` die Gestaltung für neue Belege
fest. Beispiel für `PATCH /v1/issuer` mit dem Recht `issuer:write` und der
aktuellen Profilversion im Header `X-Issuer-Version`

```json
{"default_template": {"id": "modern", "accent": "#203C68"}}
```

Der Patch ersetzt die ganze Vorgabe. Ein Patch ohne dieses Feld lässt sie
unverändert, `{"default_template": null}` setzt sie auf Klassisch mit den
Vorlagenfarben zurück. Bestehende Profile ohne das Feld benötigen keine
Migration. Die Vorgabe gehört zur jeweiligen Profilversion des Unternehmens.

- Fehlt `template` im Auftrag, gilt die Profilvorgabe bei Vorschau und Ausstellung.
- Ein mitgesendetes `template` ersetzt die Vorgabe für den einzelnen Beleg.
  So wählt `{"template": {"id": "plain"}}` Schlicht mit den eigenen
  Vorlagenfarben. Zulässig sind `classic` (auch bei fehlender ID), `modern`,
  `minimal` und `plain`.
- `accent` akzeptiert sechs hexadezimale Ziffern mit führendem `#` sowie
  `teal` (Petrol), `navy` (Marineblau) und `berry` (Beere). Ein fehlender
  Wert oder `null` erhält die Farben der gewählten Vorlage. Bei hellen
  Akzenten bleibt die gewählte Farbe auf Linien sichtbar. Der Dienst
  dunkelt Schrift bei Bedarf für besseren Kontrast ab.

Die Freigabe bindet die Profilversion und die tatsächlich verwendete Gestaltung.
Für eine Wiederholung den ursprünglichen Auftrag unverändert senden, also
auch ein zuvor ausgelassenes `template` weglassen. Bereits ausgestellte
Belege und ihr Vollstorno behalten die ursprüngliche Gestaltung.

## API

Alle Routen unter `/v1`. Ein API-Schlüssel gehört genau einem Aussteller und
erhält explizite Rechte. Verwaltung von Mandanten und Schlüsseln zuerst per
lokaler Betreiber-CLI. Kein mandantenübergreifender API-Hauptschlüssel.

| Methode und Pfad | Recht | Ergebnis |
| --- | --- | --- |
| `GET /issuer`, `PATCH /issuer` | `issuer:read`, `issuer:write` | Aktuelle Stammdaten bzw. neue Version mit Versionsprüfung |
| `PUT /issuer/logo` | `issuer:write` | Geprüfte, versionierte Ressource des Ausstellers |
| `POST /invoices/preview` | `invoice:preview` | Flüchtige PDF-Vorschau mit Entwurfsvermerk und Prüffingerabdruck im Header |
| `POST /invoices` | `invoice:issue` | Auftrag mit `Idempotency-Key`, bei laufender Arbeit 202 und Status-URL |
| `GET /invoices` | `invoice:read` | Stabile Cursor-Paginierung mit Zeitraum, Nummer, Status und Referenzfilter |
| `GET /invoices/{id}` | `invoice:read` | Status, Summen, Ausstellungsdaten, Bezüge, Prüf- und Archivstatus |
| `GET /invoices/{id}/attachments/{attachment_id}` | `invoice:read` | Ausgegebene Anlage aus dem XML mit `Content-Digest` |
| `GET /invoices/{id}/pdf`, `GET /invoices/{id}/xml` | `invoice:read` | Bestätigtes Original bzw. exakt eingebettetes XML |
| `POST /invoices/{id}/cancellations` | `invoice:cancel` | Separater Stornobeleg mit Grund und Originalbezug, eigener Idempotenzschlüssel |
| `GET /issuer/smtp`, `PUT /issuer/smtp` | `smtp:manage` | Versionierte SMTP-Einstellungen des eigenen Unternehmens |
| `POST /invoices/{id}/deliveries` | `invoice:send` | Versand des Originals mit `Idempotency-Key` und `recipient`, HTTP 202 |
| `GET /invoices/{id}/deliveries` | `invoice:send` | Letzte 50 Versandaufträge mit Verlauf |

Das optionale Feld `email_to` bei Ausstellung oder Storno erfordert zusätzlich
`invoice:send`. Es ist Teil des idempotenten Auftrags und gehört weder zur
Vorschau noch in die PDF. [Versand einrichten und Status auswerten](versand.md).

Für eine Korrektur nach Vollstorno referenziert ein neuer Auftrag über
`replaces_invoice_id` den ursprünglichen Beleg. Eigene Vorlagen sind nach P4
geplant. Dafür ist ein separater Upload mit anschließender Versionsreferenz
vorgesehen. Das aktuelle Feld `template` akzeptiert ausschließlich die vier
genannten Vorlagen und ihre Akzentfarben. Der Rechnungsauftrag bleibt JSON.

### Prüfung der übertragenen Dateien

Vorschau, Original-PDF und XML liefern den HTTP-Header `Content-Digest` mit
`sha-256=:BASE64:`. Der Wert zwischen den Doppelpunkten ist die Base64-Darstellung
der 32 SHA-256-Bytes des jeweiligen Antwortinhalts. Die CLI verlangt diesen
Header vor dem Speichern. Der Wert schützt gegen Übertragungsfehler.
Für das ausgestellte PDF enthält das Feld `sha256` im Belegstatus zusätzlich
die bei der Ausstellung gespeicherte Prüfsumme als Hexadezimalwert.

### Schutz vor überraschenden Änderungen

- Vorschau und Ausstellung verwenden dieselbe normalisierte Eingabe. Über den
  Fingerabdruck der Eingabe, der aufgelösten Konfiguration, des vorgesehenen
  Ausstellungsdatums und der berechneten Werte kann ein Client die Vorschau
  bestätigen. Dafür wird kein Entwurf gespeichert. Die Nummer ist ausgenommen.
  Die Oberfläche sendet den Fingerabdruck bei Freigabe zurück.
  Ändern sich fachliche Daten, Vorlagenauswahl oder Farbe, muss der Client
  erneut eine Vorschau einholen. Ein abweichender Fingerabdruck ergibt HTTP 409.
  Die fachliche Regelrevision `TAX_RULE_REVISION` ist Teil des Fingerabdrucks
  und der gespeicherten Kennung `rules`. Bei Änderungen der Steuer- oder
  Rundungsregeln die Revision erhöhen. Auch bei unveränderten Beträgen ist
  dann eine neue Vorschau für die Bestätigung erforderlich. P3 entspricht
  der ersten Revision `de-1`. Bereits gespeicherte Originale bleiben gültig.
  Die aktuelle Fassung der gewählten Vorlagendateien gilt bei der Ausstellung.
  Allein ein Update dieser Dateien lässt die Freigabe gültig. Direkte
  API-Aufträge ohne Vorschau bleiben möglich.
- Derselbe Idempotenzschlüssel beim selben Aussteller mit
  identischem Request liefert stets denselben Auftrag, auch nach Änderungen der
  Stammdaten. Vor einer erneuten Prüfung der aktuellen Konfiguration auf Wiederholung
  prüfen. Abweichender Inhalt oder anderes Ziel unter demselben Schlüssel ergibt 409.
- Fehler mit stabilem Code, verständlichem deutschem Text, Feldpfad und Vorgangs-ID
  ausgeben. 401 bei fehlender Authentifizierung, 403 bei fehlendem Recht,
  404 bei fremden oder unbekannten Belegen, 422 bei inhaltlich ungültiger Eingabe.
  Positionsindizes beginnen in `field` bei null. Bei `invalid_lines` bezeichnet
  `body.lines.1.tax_category` die Steuerkategorie der zweiten Position.
  Rundet sich diese Position auf null Cent, verweist `body.lines.1` auf
  das Zusammenspiel aus Menge und Einzelpreis.
- Bei aktiver Archivierung folgen neue Belege der Statusfolge `archive_pending → issued`. Das Ereignis
  `validated`, der Archivauftrag, der Idempotenznachweis, die Nummer und das
  geprüfte Original werden zusammen gespeichert. Bei ausstehender Archivierung
  liefert der Dienst 202 mit `Location` und `Retry-After`. Der Abruf von PDF
  und XML bleibt bis zur Archivbestätigung gesperrt. Ein Storno
  durchläuft dieselbe Folge als neuer Beleg. Die Sicht auf den Originalbeleg
  zeigt den Bezug, seine Datei bleibt identisch. Kein DELETE für ausgestellte Belege.
- Vor dem Speichern verbraucht eine fehlgeschlagene Dokumentprüfung keine Nummer.
  Bei HTTP 422 (`issuance_failed`) die Ursache prüfen. Bei HTTP 503
  (`validator_unavailable` oder `issuance_busy`) nach `Retry-After` denselben
  Auftrag erneut senden. Dafür gibt es keinen automatischen Hintergrundauftrag.
  `reserved` und `failed` bleiben für [P3-Altbestände](entwicklung.md#umstieg-von-p3) lesbar.

## Übergaben zwischen Modulen

| Vertragsname | Verantwortung | Übergabe |
| --- | --- | --- |
| `InvoiceRequest` | API | Eingabe ohne Datenbank- oder HTTP-Objekte |
| `IssuerSnapshot` | Stammdaten | Versionsgebundener Aussteller, Referenzen auf gesicherte Assets und Steuerprofil |
| `CalculatedInvoice` | Fachkern | Positionen, Steuergruppen und Endbeträge in Cent |
| `IssuanceSnapshot` | Anwendungsfall | Zusammengeführte Ausgabe mit Datum, Nummer, Typ, Vorlage und Referenzen |
| `InvoiceView` | API | Bezüge, Summen, Bearbeitungsstatus und SHA-256 |

## Archivwahl je Unternehmenskonto

`GET /v1/issuer/archive` und `PUT /v1/issuer/archive` erfordern `archive:manage`.
Der Schlüssel legt das Konto fest. Der Standard bei GET ist
`{"mode":"local","version":1,"locked":false,"s3_available":false}`.
Bei PUT die gelesene Archivversion mitsenden, etwa
`{"mode":"disabled","version":1}`. Jede Änderung erhöht die Archivversion
unabhängig von der Profilversion. Bei HTTP 409 den aktuellen Stand lesen.
`archive_changed` bezeichnet einen Versionskonflikt, `archive_locked` die
endgültige Sperre, `archive_unavailable` eine fehlende S3-Konfiguration oder fehlgeschlagene Bucket-Prüfung.
Die [S3-Anleitung](archiv.md) beschreibt `s3_available`, Sperrfrist und Wiederanlauf.

Die erste erfolgreich gespeicherte Rechnung bindet Modus und Ziel atomar,
auch während `archive_pending`. Vorschauen und fehlgeschlagene Prüfungen
ändern die Einstellung nicht. Bei `disabled` bleibt die Archivierung beim
Client. Rechnung und Storno erreichen direkt `issued`. Der Dienst liefert
die gespeicherte PDF nach Hashprüfung und das daraus extrahierte XML.
Ein abweichendes Archivziel sperrt den Zugriff auf das Original mit HTTP 503.
