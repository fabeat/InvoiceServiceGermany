# Schnittstellen der ersten Version

Der [OpenAPI-Vertrag](../schemas/openapi.v1.json) beschreibt den implementierten
Stand P2/P3. Die geplanten Änderungen stehen im [P4-Plan](p4.md). Sie ändern
die geltenden Verträge erst mit Umsetzung und Abnahme.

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

## Gestaltung

`template.id` wählt `classic`, `modern` oder `minimal`. Optional setzt
`template.accent` eine der fest hinterlegten Akzentfarben `teal` (Petrol),
`navy` (Marineblau) oder `berry` (Beere). Ein fehlender Wert oder `null` erhält
die Standardfarben der jeweiligen Vorlage. Beide Varianten haben denselben
Auftrags-Hash wie bisher. Die Farbe ist Teil der Eingabe und damit des
Prüffingerabdrucks und der gespeicherten Rechnung. Das Vollstorno übernimmt
die ursprüngliche Gestaltung. Andere Werte, Dateipfade und Typst-Quelltext
werden als Vorlagenangaben abgewiesen.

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
| `GET /invoices/{id}/pdf`, `GET /invoices/{id}/xml` | `invoice:read` | Bestätigtes Original bzw. exakt eingebettetes XML |
| `POST /invoices/{id}/cancellations` | `invoice:cancel` | Separater Stornobeleg mit Grund und Originalbezug, eigener Idempotenzschlüssel |

Für eine Korrektur nach Vollstorno referenziert ein neuer Auftrag über
`replaces_invoice_id` den ursprünglichen Beleg. Eigene Vorlagen sind nach P4
geplant. Dafür ist ein separater Upload mit anschließender Versionsreferenz
vorgesehen. Das aktuelle Feld `template` akzeptiert ausschließlich die drei
genannten Vorlagen und ihre Akzentfarben. Der Rechnungsauftrag bleibt JSON.

### Schutz vor überraschenden Änderungen

- Vorschau und Ausstellung verwenden dieselbe normalisierte Eingabe. Über den
  Fingerabdruck der Eingabe, der aufgelösten Konfiguration, des vorgesehenen
  Ausstellungsdatums und der berechneten Werte kann ein Client die Vorschau
  bestätigen. Dafür wird kein Entwurf gespeichert. Die Nummer ist ausgenommen.
  Die Oberfläche sendet den Fingerabdruck bei Freigabe zurück.
  Bei Änderung vor Ausstellung HTTP 409 und erneute Vorschau. Direkte API-Aufträge
  ohne Vorschau bleiben möglich.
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
- Statusfolge `reserved → archive_pending → issued`. Die erfolgreiche Prüfung wird als Ereignis `validated` protokolliert.
  Gescheiterte Schritte behalten Ursache und Wiederaufnahmepunkt. Ein Storno
  durchläuft dieselbe Folge als neuer Beleg. Die Sicht auf den Originalbeleg
  zeigt den Bezug, seine Datei bleibt identisch. Kein DELETE für ausgestellte Belege.

## Übergaben zwischen Modulen

| Vertragsname | Verantwortung | Übergabe |
| --- | --- | --- |
| `InvoiceRequest` | API | Eingabe ohne Datenbank- oder HTTP-Objekte |
| `IssuerSnapshot` | Stammdaten | Versionsgebundener Aussteller, Referenzen auf gesicherte Assets und Steuerprofil |
| `CalculatedInvoice` | Fachkern | Positionen, Steuergruppen und Endbeträge in Cent |
| `IssuanceSnapshot` | Anwendungsfall | Zusammengeführte Ausgabe mit Datum, Nummer, Typ, Vorlage und Referenzen |
| `InvoiceView` | API | Bezüge, Summen, Bearbeitungsstatus und SHA-256 |

## Geplante Änderungen an Vorschau und Belegabruf

P4.1 verwendet bei der ersten Bestätigung die dann aktuelle Fassung der
gewählten Vorlage. Ein reines Vorlagenupdate verlangt keine neue Freigabe.
Änderungen an Eingabe, Stammdaten, Steuerregeln oder Ausstellungsdatum bleiben
durch die Vorschauprüfung abgesichert. Direkte API-Aufträge ohne Vorschau
bleiben möglich.

Die atomare Ausstellung ersetzt die bisherige Vorabreservierung. Wiederholungen
liefern das gesicherte Original ohne erneutes Rendern. Bei aktiviertem Archiv
bleibt der Abruf bis zur Archivbestätigung gesperrt. Bei `disabled` bleiben
Belegdaten, PDF und XML ohne Archivauftrag abrufbar. Die konkreten Verträge
und Statuswerte werden mit der Umsetzung angepasst. Die vollständigen
Abnahmekriterien stehen im [P4-Plan](p4.md).
