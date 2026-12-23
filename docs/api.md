# API-Referenz

<!-- Automatisch erzeugt mit just export. Änderungen an Routen und Modellen vornehmen. -->

Invoice Service Germany · 0.1.0-dev

Deutsche Ausgangsrechnungen als ZUGFeRD-PDF erstellen, prüfen und abrufen.

Jeder Aufruf unter `/v1` benötigt einen `X-API-Key`. Ein Unternehmensschlüssel gilt für
ein Unternehmen. Plattformschlüssel gelten nur unter `/v1/issuers`. Dort bezeichnet
`{external_id}` ein Unternehmen der eigenen Plattform. Das je Aufruf angegebene
Recht ist zusätzlich erforderlich. API-Schlüssel nur über eine geschützte
Verbindung übertragen. Die Browseranmeldung ersetzt den Schlüssel nicht.

1. Mit `POST /v1/invoices/preview` eine Vorschau ohne Speicherung erzeugen und `X-Preview-Fingerprint` aufheben.
   Nur `?persist=true` legt zusätzlich einen neuen Entwurf mit Anlagen an. Das erfordert `draft:manage`.
   Zum Auflisten `GET /v1/drafts` nutzen.
2. Dieselben Daten an `POST /v1/invoices` senden. Den Fingerabdruck zur Bestätigung
   und einen neuen `Idempotency-Key` für den verbindlichen Auftrag mitsenden.
3. Bei HTTP 202 nach `Retry-After` Sekunden die Adresse aus `Location` abfragen.
   Sobald `status` den Wert `issued` hat, PDF und XML abrufen.

Bei einem Verbindungsabbruch denselben Auftrag mit unveränderten Daten, Dateien
und Schlüsseln wiederholen. Einen neuen Schlüssel nur für einen neuen Auftrag wählen.
Beträge sind ganze Eurocent, Mengen Dezimalzeichenfolgen mit Punkt. Das
Rechnungsdatum bestimmt der Dienst nach der Zeitzone Europe/Berlin.

JSON ist auf 256 KiB begrenzt. Für Anlagen `multipart/form-data` verwenden.
Das Feld `invoice` enthält den JSON-Auftrag mit `attachments`. Zu jeder Anlagen-ID
gehört ein gleichnamiges Dateifeld mit passendem Dateinamen und Medientyp.
Bis zu fünf Dateien und 20 Seiten sind möglich. Insgesamt gelten standardmäßig 10 MiB vor und nach der Konvertierung. Die Installation kann mit MAX_ATTACHMENT_MIB eine Grenze von 5 bis 20 MiB setzen.
PDF, JPEG, PNG, HEIC und HEIF werden unterstützt. HEIC und HEIF werden zu JPEG.

Fehler liefern `code`, `message`, gegebenenfalls `field` und eine `request_id`
für Rückfragen. Bei HTTP 409 den aktuellen Stand prüfen und bei geänderten
Vorschaudaten erneut eine Vorschau anfordern. Bei HTTP 503 einen vorhandenen
`Retry-After`-Hinweis beachten.

**Achtung:** Interaktive Aufrufe führen echte Aktionen im verbundenen Dienst aus.
Zum Ausprobieren ein separates Testunternehmen verwenden.

## Übersicht

- **Archivierung**
  - [GET /v1/issuer/archive](#operation-21) · Archivwahl abrufen
  - [PUT /v1/issuer/archive](#operation-22) · Archiv für das Unternehmen auswählen
  - [GET /v1/issuers/{external_id}/archive](#operation-30) · Archivwahl abrufen
  - [PUT /v1/issuers/{external_id}/archive](#operation-31) · Archiv für das Unternehmen auswählen
- **Aussteller**
  - [GET /v1/issuer](#operation-19) · Ausstellerprofil lesen
  - [PATCH /v1/issuer](#operation-20) · Ausstellerprofil ändern
  - [PUT /v1/issuer/logo](#operation-23) · Firmenlogo ersetzen
  - [GET /v1/issuers/{external_id}](#operation-28) · Ausstellerprofil lesen
  - [PATCH /v1/issuers/{external_id}](#operation-29) · Ausstellerprofil ändern
  - [PUT /v1/issuers/{external_id}/logo](#operation-50) · Firmenlogo ersetzen
- **Buchhaltung**
  - [GET /v1/exports/accounting](#operation-6) · Buchhaltungs-ZIP herunterladen
  - [GET /v1/exports/accounting/history](#operation-7) · Exportverlauf anzeigen
  - [GET /v1/exports/accounting/summary](#operation-8) · Zeitraum zusammenfassen
  - [GET /v1/issuers/{external_id}/exports/accounting](#operation-37) · Buchhaltungs-ZIP herunterladen
  - [GET /v1/issuers/{external_id}/exports/accounting/history](#operation-38) · Exportverlauf anzeigen
  - [GET /v1/issuers/{external_id}/exports/accounting/summary](#operation-39) · Zeitraum zusammenfassen
- **Dokumente**
  - [GET /v1/invoices/{invoice_id}/attachments/{attachment_id}](#operation-13) · Einzelne Anlage herunterladen
  - [GET /v1/invoices/{invoice_id}/pdf](#operation-17) · Originalrechnung als PDF abrufen
  - [GET /v1/invoices/{invoice_id}/xml](#operation-18) · Eingebettetes Rechnungs-XML abrufen
  - [GET /v1/issuers/{external_id}/invoices/{invoice_id}/attachments/{attachment_id}](#operation-44) · Einzelne Anlage herunterladen
  - [GET /v1/issuers/{external_id}/invoices/{invoice_id}/pdf](#operation-48) · Originalrechnung als PDF abrufen
  - [GET /v1/issuers/{external_id}/invoices/{invoice_id}/xml](#operation-49) · Eingebettetes Rechnungs-XML abrufen
- **Entwürfe**
  - [GET /v1/drafts](#operation-1) · Entwürfe auflisten
  - [POST /v1/drafts](#operation-2) · Entwurf speichern
  - [GET /v1/drafts/{draft_id}](#operation-3) · Entwurf lesen
  - [POST /v1/drafts/{draft_id}](#operation-4) · Entwurf ändern
  - [POST /v1/drafts/{draft_id}/delete](#operation-5) · Entwurf verwerfen
  - [GET /v1/issuers/{external_id}/drafts](#operation-32) · Entwürfe auflisten
  - [POST /v1/issuers/{external_id}/drafts](#operation-33) · Entwurf speichern
  - [GET /v1/issuers/{external_id}/drafts/{draft_id}](#operation-34) · Entwurf lesen
  - [POST /v1/issuers/{external_id}/drafts/{draft_id}](#operation-35) · Entwurf ändern
  - [POST /v1/issuers/{external_id}/drafts/{draft_id}/delete](#operation-36) · Entwurf verwerfen
- **Plattform**
  - [GET /v1/issuers](#operation-26) · Unternehmen auflisten
  - [POST /v1/issuers](#operation-27) · Unternehmen anlegen
- **Rechnungen**
  - [GET /v1/invoices](#operation-9) · Rechnungen und Stornos auflisten
  - [POST /v1/invoices](#operation-10) · Rechnung verbindlich ausstellen
  - [POST /v1/invoices/preview](#operation-11) · PDF-Vorschau erstellen
  - [GET /v1/invoices/{invoice_id}](#operation-12) · Belegstatus und Summen abrufen
  - [POST /v1/invoices/{invoice_id}/cancellations](#operation-14) · Rechnung vollständig stornieren
  - [GET /v1/issuers/{external_id}/invoices](#operation-40) · Rechnungen und Stornos auflisten
  - [POST /v1/issuers/{external_id}/invoices](#operation-41) · Rechnung verbindlich ausstellen
  - [POST /v1/issuers/{external_id}/invoices/preview](#operation-42) · PDF-Vorschau erstellen
  - [GET /v1/issuers/{external_id}/invoices/{invoice_id}](#operation-43) · Belegstatus und Summen abrufen
  - [POST /v1/issuers/{external_id}/invoices/{invoice_id}/cancellations](#operation-45) · Rechnung vollständig stornieren
- **Versand**
  - [GET /v1/invoices/{invoice_id}/deliveries](#operation-15) · Versandverlauf abrufen
  - [POST /v1/invoices/{invoice_id}/deliveries](#operation-16) · E-Mail-Versand beauftragen
  - [GET /v1/issuer/smtp](#operation-24) · SMTP-Einstellungen lesen
  - [PUT /v1/issuer/smtp](#operation-25) · SMTP-Einstellungen ändern
  - [GET /v1/issuers/{external_id}/invoices/{invoice_id}/deliveries](#operation-46) · Versandverlauf abrufen
  - [POST /v1/issuers/{external_id}/invoices/{invoice_id}/deliveries](#operation-47) · E-Mail-Versand beauftragen
  - [GET /v1/issuers/{external_id}/smtp](#operation-51) · SMTP-Einstellungen lesen
  - [PUT /v1/issuers/{external_id}/smtp](#operation-52) · SMTP-Einstellungen ändern
- **Modelle**
  - [`Accent`](#modell-Accent) · [`ArchiveChange`](#modell-ArchiveChange) · [`ArchiveMode`](#modell-ArchiveMode) · [`ArchiveView`](#modell-ArchiveView) · [`Attachment`](#modell-Attachment) · [`AttemptView`](#modell-AttemptView) · [`BIC`](#modell-BIC) · [`BankName`](#modell-BankName) · [`Cancellation`](#modell-Cancellation) · [`Company`](#modell-Company) · [`Contact`](#modell-Contact) · [`ContactLabel`](#modell-ContactLabel) · [`Customer`](#modell-Customer) · [`DeliveryStatus`](#modell-DeliveryStatus) · [`DeliveryView`](#modell-DeliveryView) · [`DiscountPercent`](#modell-DiscountPercent) · [`DraftInput`](#modell-DraftInput) · [`DraftPage`](#modell-DraftPage) · [`DraftSummary`](#modell-DraftSummary) · [`DraftUpdate`](#modell-DraftUpdate) · [`DraftVersion`](#modell-DraftVersion) · [`DraftView`](#modell-DraftView) · [`Error`](#modell-Error) · [`ExportError`](#modell-ExportError) · [`ExportHistory`](#modell-ExportHistory) · [`ExportHistoryItem`](#modell-ExportHistoryItem) · [`ExportIssue`](#modell-ExportIssue) · [`ExportSummary`](#modell-ExportSummary) · [`InvoiceLine`](#modell-InvoiceLine) · [`InvoicePage`](#modell-InvoicePage) · [`InvoiceRequest`](#modell-InvoiceRequest) · [`InvoiceView`](#modell-InvoiceView) · [`IssueRequest`](#modell-IssueRequest) · [`Issuer`](#modell-Issuer) · [`IssuerPatch`](#modell-IssuerPatch) · [`IssuerView`](#modell-IssuerView) · [`Label`](#modell-Label) · [`LineDetails`](#modell-LineDetails) · [`MailMode`](#modell-MailMode) · [`Mailbox`](#modell-Mailbox) · [`Registration`](#modell-Registration) · [`SMTPChange`](#modell-SMTPChange) · [`SMTPServer`](#modell-SMTPServer) · [`SMTPView`](#modell-SMTPView) · [`SendRequest`](#modell-SendRequest) · [`ServicePeriod`](#modell-ServicePeriod) · [`TaxCategory`](#modell-TaxCategory) · [`TaxRate`](#modell-TaxRate) · [`Template`](#modell-Template) · [`Version`](#modell-Version)

## Archivierung

<a id="operation-21"></a>

### GET `/v1/issuer/archive`

**Archivwahl abrufen**

**Berechtigung** `archive:manage`

Liefert den Archivmodus, seine eigene Versionsnummer und die Sperre des Unternehmens. Neue Konten beginnen mit dem lokalen Archiv.

**Anmeldung** `X-API-Key` (Header)

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ArchiveView`](#modell-ArchiveView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1.0` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-22"></a>

### PUT `/v1/issuer/archive`

**Archiv für das Unternehmen auswählen**

**Berechtigung** `archive:manage`

Die aktuelle Archivversion mitsenden. Nach der ersten verbindlich gespeicherten Rechnung ist die Wahl gesperrt. S3 erfordert geprüften Object Lock im Compliance-Modus. Ein Wechsel von verschlüsseltem S3 auf S3 ohne clientseitige Verschlüsselung erfordert vor der ersten Rechnung ausdrücklich s3_encrypted: false. Bei disabled übernimmt der Client die Archivierung.

**Anmeldung** `X-API-Key` (Header)

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`ArchiveChange`](#modell-ArchiveChange) | – | – |

Beispiel für `application/json`

```json
{
  "mode": "local",
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ArchiveView`](#modell-ArchiveView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1.0` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-30"></a>

### GET `/v1/issuers/{external_id}/archive`

**Archivwahl abrufen**

**Berechtigung** `archive:manage`

Liefert den Archivmodus, seine eigene Versionsnummer und die Sperre des Unternehmens. Neue Konten beginnen mit dem lokalen Archiv.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ArchiveView`](#modell-ArchiveView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-31"></a>

### PUT `/v1/issuers/{external_id}/archive`

**Archiv für das Unternehmen auswählen**

**Berechtigung** `archive:manage`

Die aktuelle Archivversion mitsenden. Nach der ersten verbindlich gespeicherten Rechnung ist die Wahl gesperrt. S3 erfordert geprüften Object Lock im Compliance-Modus. Ein Wechsel von verschlüsseltem S3 auf S3 ohne clientseitige Verschlüsselung erfordert vor der ersten Rechnung ausdrücklich s3_encrypted: false. Bei disabled übernimmt der Client die Archivierung.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`ArchiveChange`](#modell-ArchiveChange) | – | – |

Beispiel für `application/json`

```json
{
  "mode": "local",
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ArchiveView`](#modell-ArchiveView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Aussteller

<a id="operation-19"></a>

### GET `/v1/issuer`

**Ausstellerprofil lesen**

**Berechtigung** `issuer:read`

Liefert das Profil des ausgewählten Unternehmens, die Versionsnummer, die Präfixsperre und den Logo-Status. Diese Version für Profil- und Logoänderungen verwenden.

**Anmeldung** `X-API-Key` (Header)

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`IssuerView`](#modell-IssuerView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-20"></a>

### PATCH `/v1/issuer`

**Ausstellerprofil ändern**

**Berechtigung** `issuer:write`

Mindestens ein Feld angeben. Fehlende Felder bleiben unverändert. Bei Name, Straße, Ort, Postleitzahl, Steuernummer, USt-IdNr., IBAN, BIC und Bankname entfernt der Dienst umgebenden Leerraum vor der Prüfung. Mit null lassen sich Steuernummer, USt-IdNr., IBAN, BIC, Bankname, Standardsteuersatz und Gestaltungsvorgabe entfernen. BIC und Bankname erfordern eine IBAN im resultierenden Profil. invoice_prefix lässt sich nur vor der ersten Nummernvergabe ändern. default_template ersetzt die gesamte Gestaltungsvorgabe. Bereits ausgestellte Belege bleiben unverändert.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `X-Issuer-Version` | Header | `integer` | Ja | Aktuelle Profilversion aus GET /v1/issuer. Bei HTTP 409 das Profil erneut laden. | Minimum `1` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`IssuerPatch`](#modell-IssuerPatch) | – | – |

Beispiel für `application/json`

```json
{
  "default_template": {
    "accent": "#203C68",
    "id": "modern"
  },
  "invoice_prefix": "FG-RE",
  "payment_terms_days": 14
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`IssuerView`](#modell-IssuerView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-23"></a>

### PUT `/v1/issuer/logo`

**Firmenlogo ersetzen**

**Berechtigung** `issuer:write`

Eine PNG-Datei als unveränderte Binärdaten senden. Grenzen sind 256 KiB Eingabe, 1024 × 1024 Pixel und 60 KiB nach Normalisierung. Profil und Logo teilen sich eine Versionsnummer.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `X-Issuer-Version` | Header | `integer` | Ja | Aktuelle Profilversion aus GET /v1/issuer. Bei HTTP 409 das Profil erneut laden. | Minimum `1` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `image/png` | `string` (`binary`) | PNG als Binärdaten ohne Base64-Kodierung. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`IssuerView`](#modell-IssuerView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-28"></a>

### GET `/v1/issuers/{external_id}`

**Ausstellerprofil lesen**

**Berechtigung** `issuer:read`

Liefert das Profil des ausgewählten Unternehmens, die Versionsnummer, die Präfixsperre und den Logo-Status. Diese Version für Profil- und Logoänderungen verwenden.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`IssuerView`](#modell-IssuerView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-29"></a>

### PATCH `/v1/issuers/{external_id}`

**Ausstellerprofil ändern**

**Berechtigung** `issuer:write`

Mindestens ein Feld angeben. Fehlende Felder bleiben unverändert. Bei Name, Straße, Ort, Postleitzahl, Steuernummer, USt-IdNr., IBAN, BIC und Bankname entfernt der Dienst umgebenden Leerraum vor der Prüfung. Mit null lassen sich Steuernummer, USt-IdNr., IBAN, BIC, Bankname, Standardsteuersatz und Gestaltungsvorgabe entfernen. BIC und Bankname erfordern eine IBAN im resultierenden Profil. invoice_prefix lässt sich nur vor der ersten Nummernvergabe ändern. default_template ersetzt die gesamte Gestaltungsvorgabe. Bereits ausgestellte Belege bleiben unverändert.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `X-Issuer-Version` | Header | `integer` | Ja | Aktuelle Profilversion aus GET /v1/issuers/{external_id}. Bei HTTP 409 das Profil erneut laden. | Minimum `1` |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`IssuerPatch`](#modell-IssuerPatch) | – | – |

Beispiel für `application/json`

```json
{
  "default_template": {
    "accent": "#203C68",
    "id": "modern"
  },
  "invoice_prefix": "FG-RE",
  "payment_terms_days": 14
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`IssuerView`](#modell-IssuerView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-50"></a>

### PUT `/v1/issuers/{external_id}/logo`

**Firmenlogo ersetzen**

**Berechtigung** `issuer:write`

Eine PNG-Datei als unveränderte Binärdaten senden. Grenzen sind 256 KiB Eingabe, 1024 × 1024 Pixel und 60 KiB nach Normalisierung. Profil und Logo teilen sich eine Versionsnummer.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `X-Issuer-Version` | Header | `integer` | Ja | Aktuelle Profilversion aus GET /v1/issuers/{external_id}. Bei HTTP 409 das Profil erneut laden. | Minimum `1` |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `image/png` | `string` (`binary`) | PNG als Binärdaten ohne Base64-Kodierung. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`IssuerView`](#modell-IssuerView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Buchhaltung

<a id="operation-6"></a>

### GET `/v1/exports/accounting`

**Buchhaltungs-ZIP herunterladen**

**Berechtigung** `invoice:read`

Mit `GET /v1/exports/accounting?period=2026-Q1&include_xml=true` ein ZIP inklusive XML abrufen. Unverschlüsseltes ZIP mit Original-PDFs, CSV und Prüfsummenmanifest. Laufende Perioden sind Zwischenstände. Bei fehlenden Originalen erfolgt kein Download. Der Verlauf dokumentiert die Erstellung unabhängig vom Empfang.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `include_xml` | Abfrage | `boolean` | Nein | Eingebettetes Original-XML zusätzlich als eigene Datei je Beleg aufnehmen. | Standard `false` |
| `period` | Abfrage | `string` | Ja | Monat (2026-03), Quartal (2026-Q1) oder Jahr (2026) nach Ausstellungsdatum in Europe/Berlin. Keine zukünftigen Zeiträume. | Muster `^[1-9][0-9]{3}(-(0[1-9]\|1[0-2]\|Q[1-4]))?$` · Beispiel `"2026-Q1"` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Vollständig erstelltes, unverschlüsseltes ZIP. | `application/zip` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Dateiname mit Zeitraum und gegebenenfalls Stichtag.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Unvollständiger Bestand. Betroffene Belegnummern und Gründe stehen in issues. | `application/json` | [`ExportError`](#modell-ExportError) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-7"></a>

### GET `/v1/exports/accounting/history`

**Exportverlauf anzeigen**

**Berechtigung** `invoice:read`

Neueste Versuche zuerst. Für ältere Einträge next_cursor als cursor senden. Die ZIP-Dateien selbst werden verworfen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `cursor` | Abfrage | `integer` oder `null` | Nein | Fortsetzungswert aus next_cursor. | Minimum `1` · Maximum `9223372036854775807` |
| `limit` | Abfrage | `integer` | Nein | Höchstzahl der Versuche je Seite. | Minimum `1` · Maximum `100` · Standard `25` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ExportHistory`](#modell-ExportHistory) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-8"></a>

### GET `/v1/exports/accounting/summary`

**Zeitraum zusammenfassen**

**Berechtigung** `invoice:read`

Zeigt die Beleganzahl und vorzeichenrichtige Summen in Cent, ohne einen Export zu speichern. Die Originaldateien werden beim Download geprüft.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `period` | Abfrage | `string` | Ja | Monat (2026-03), Quartal (2026-Q1) oder Jahr (2026) nach Ausstellungsdatum in Europe/Berlin. Keine zukünftigen Zeiträume. | Muster `^[1-9][0-9]{3}(-(0[1-9]\|1[0-2]\|Q[1-4]))?$` · Beispiel `"2026-Q1"` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ExportSummary`](#modell-ExportSummary) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Unvollständiger Bestand. Betroffene Belegnummern und Gründe stehen in issues. | `application/json` | [`ExportError`](#modell-ExportError) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-37"></a>

### GET `/v1/issuers/{external_id}/exports/accounting`

**Buchhaltungs-ZIP herunterladen**

**Berechtigung** `invoice:read`

Mit `GET /v1/issuers/{external_id}/exports/accounting?period=2026-Q1&include_xml=true` ein ZIP inklusive XML abrufen. Unverschlüsseltes ZIP mit Original-PDFs, CSV und Prüfsummenmanifest. Laufende Perioden sind Zwischenstände. Bei fehlenden Originalen erfolgt kein Download. Der Verlauf dokumentiert die Erstellung unabhängig vom Empfang.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `include_xml` | Abfrage | `boolean` | Nein | Eingebettetes Original-XML zusätzlich als eigene Datei je Beleg aufnehmen. | Standard `false` |
| `period` | Abfrage | `string` | Ja | Monat (2026-03), Quartal (2026-Q1) oder Jahr (2026) nach Ausstellungsdatum in Europe/Berlin. Keine zukünftigen Zeiträume. | Muster `^[1-9][0-9]{3}(-(0[1-9]\|1[0-2]\|Q[1-4]))?$` · Beispiel `"2026-Q1"` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Vollständig erstelltes, unverschlüsseltes ZIP. | `application/zip` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Dateiname mit Zeitraum und gegebenenfalls Stichtag.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Unvollständiger Bestand. Betroffene Belegnummern und Gründe stehen in issues. | `application/json` | [`ExportError`](#modell-ExportError) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-38"></a>

### GET `/v1/issuers/{external_id}/exports/accounting/history`

**Exportverlauf anzeigen**

**Berechtigung** `invoice:read`

Neueste Versuche zuerst. Für ältere Einträge next_cursor als cursor senden. Die ZIP-Dateien selbst werden verworfen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `cursor` | Abfrage | `integer` oder `null` | Nein | Fortsetzungswert aus next_cursor. | Minimum `1` · Maximum `9223372036854775807` |
| `limit` | Abfrage | `integer` | Nein | Höchstzahl der Versuche je Seite. | Minimum `1` · Maximum `100` · Standard `25` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ExportHistory`](#modell-ExportHistory) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-39"></a>

### GET `/v1/issuers/{external_id}/exports/accounting/summary`

**Zeitraum zusammenfassen**

**Berechtigung** `invoice:read`

Zeigt die Beleganzahl und vorzeichenrichtige Summen in Cent, ohne einen Export zu speichern. Die Originaldateien werden beim Download geprüft.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `period` | Abfrage | `string` | Ja | Monat (2026-03), Quartal (2026-Q1) oder Jahr (2026) nach Ausstellungsdatum in Europe/Berlin. Keine zukünftigen Zeiträume. | Muster `^[1-9][0-9]{3}(-(0[1-9]\|1[0-2]\|Q[1-4]))?$` · Beispiel `"2026-Q1"` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`ExportSummary`](#modell-ExportSummary) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Unvollständiger Bestand. Betroffene Belegnummern und Gründe stehen in issues. | `application/json` | [`ExportError`](#modell-ExportError) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Dokumente

<a id="operation-13"></a>

### GET `/v1/invoices/{invoice_id}/attachments/{attachment_id}`

**Einzelne Anlage herunterladen**

**Berechtigung** `invoice:read`

Liest die im XML des Originals eingebettete Anlage anhand ihrer ID. HEIC und HEIF werden als konvertiertes JPEG zurückgegeben.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `attachment_id` | Pfad | `string` | Ja | Kennung aus attachments des Belegs, kein Dateiname. | – |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Binärdaten der eingebetteten Anlage. | `application/pdf` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit filename* in UTF-8. Nach der Konvertierung kann die Dateiendung .jpg sein.) |
| `200` | Binärdaten der eingebetteten Anlage. | `image/jpeg` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit filename* in UTF-8. Nach der Konvertierung kann die Dateiendung .jpg sein.) |
| `200` | Binärdaten der eingebetteten Anlage. | `image/png` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit filename* in UTF-8. Nach der Konvertierung kann die Dateiendung .jpg sein.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-17"></a>

### GET `/v1/invoices/{invoice_id}/pdf`

**Originalrechnung als PDF abrufen**

**Berechtigung** `invoice:read`

Liefert das gespeicherte ZUGFeRD-Original mit eingebettetem XML. Das gilt auch für Stornobelege.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Gespeichertes Original als PDF. | `application/pdf` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit Rechnungsnummer und der Endung .pdf.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-18"></a>

### GET `/v1/invoices/{invoice_id}/xml`

**Eingebettetes Rechnungs-XML abrufen**

**Berechtigung** `invoice:read`

Liefert die unveränderten Bytes der im PDF eingebetteten factur-x.xml einschließlich möglicher Anlagen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Gespeichertes Original als XML. | `application/xml` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit Rechnungsnummer und der Endung .xml.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-44"></a>

### GET `/v1/issuers/{external_id}/invoices/{invoice_id}/attachments/{attachment_id}`

**Einzelne Anlage herunterladen**

**Berechtigung** `invoice:read`

Liest die im XML des Originals eingebettete Anlage anhand ihrer ID. HEIC und HEIF werden als konvertiertes JPEG zurückgegeben.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `attachment_id` | Pfad | `string` | Ja | Kennung aus attachments des Belegs, kein Dateiname. | – |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Binärdaten der eingebetteten Anlage. | `application/pdf` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit filename* in UTF-8. Nach der Konvertierung kann die Dateiendung .jpg sein.) |
| `200` | Binärdaten der eingebetteten Anlage. | `image/jpeg` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit filename* in UTF-8. Nach der Konvertierung kann die Dateiendung .jpg sein.) |
| `200` | Binärdaten der eingebetteten Anlage. | `image/png` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit filename* in UTF-8. Nach der Konvertierung kann die Dateiendung .jpg sein.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-48"></a>

### GET `/v1/issuers/{external_id}/invoices/{invoice_id}/pdf`

**Originalrechnung als PDF abrufen**

**Berechtigung** `invoice:read`

Liefert das gespeicherte ZUGFeRD-Original mit eingebettetem XML. Das gilt auch für Stornobelege.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Gespeichertes Original als PDF. | `application/pdf` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit Rechnungsnummer und der Endung .pdf.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-49"></a>

### GET `/v1/issuers/{external_id}/invoices/{invoice_id}/xml`

**Eingebettetes Rechnungs-XML abrufen**

**Berechtigung** `invoice:read`

Liefert die unveränderten Bytes der im PDF eingebetteten factur-x.xml einschließlich möglicher Anlagen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Gespeichertes Original als XML. | `application/xml` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Download mit Rechnungsnummer und der Endung .xml.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Entwürfe

<a id="operation-1"></a>

### GET `/v1/drafts`

**Entwürfe auflisten**

**Berechtigung** `draft:manage`

Zeigt bis zu 25 Entwürfe des Unternehmens, zuletzt bearbeitete zuerst.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `offset` | Abfrage | `integer` | Nein | Anzahl zu überspringender Entwürfe. | Minimum `0` · Maximum `2147483647` · Standard `0` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`DraftPage`](#modell-DraftPage) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-2"></a>

### POST `/v1/drafts`

**Entwurf speichern**

**Berechtigung** `draft:manage`

Speichert Eingaben und Anlagen ohne Nummer oder Freigabe. Die Vorschau bleibt flüchtig.

Bei Anlagen enthält das Multipart-Textfeld `invoice` den vollständigen JSON-Auftrag nach `DraftInput` einschließlich der Hülle `invoice`. Zu jeder ID in `invoice.attachments` gehört ein Dateifeld. Die Antwort enthält die Dateien nach Konvertierung und gewählter Metadatenentfernung als Base64 in `files`.

**Anmeldung** `X-API-Key` (Header)

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`DraftInput`](#modell-DraftInput) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"invoice\": {\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "invoice": {
    "currency": "EUR",
    "customer": {
      "capacity": "business",
      "city": "Berlin",
      "country": "DE",
      "name": "Musterfirma GmbH",
      "postal_code": "10115",
      "street": "Beispielweg 5"
    },
    "external_reference": "projekt-2026-11",
    "lines": [
      {
        "description": "Softwareentwicklung",
        "details": "Konzeption und Umsetzung",
        "quantity": "2.5",
        "tax_category": "standard",
        "unit": "HUR",
        "unit_net_cents": 10000
      }
    ],
    "schema_version": "1",
    "service_period": {
      "end": "2026-11-30",
      "start": "2026-11-01"
    }
  }
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `201` | Erfolgreich verarbeitet. | `application/json` | [`DraftView`](#modell-DraftView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-3"></a>

### GET `/v1/drafts/{draft_id}`

**Entwurf lesen**

**Berechtigung** `draft:manage`

Liefert den aktuellen Stand. Vor Ausstellung mit dem aktuellen Profil erneut prüfen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `draft_id` | Pfad | `string` (`uuid`) | Ja | Kennung des Entwurfs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`DraftView`](#modell-DraftView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-4"></a>

### POST `/v1/drafts/{draft_id}`

**Entwurf ändern**

**Berechtigung** `draft:manage`

Ersetzt den gelesenen Stand einschließlich aller Dateien. Ohne Anlagen werden vorhandene Dateien entfernt. Bei Versionskonflikt den Entwurf erneut laden.

Bei Anlagen enthält das Multipart-Textfeld `invoice` den vollständigen JSON-Auftrag nach `DraftUpdate` einschließlich der Hülle `invoice`. Zu jeder ID in `invoice.attachments` gehört ein Dateifeld. Die Antwort enthält die Dateien nach Konvertierung und gewählter Metadatenentfernung als Base64 in `files`.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `draft_id` | Pfad | `string` (`uuid`) | Ja | Kennung des Entwurfs im ausgewählten Unternehmen. | – |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`DraftUpdate`](#modell-DraftUpdate) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"invoice\": {\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}, \"version\": 1}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "invoice": {
    "currency": "EUR",
    "customer": {
      "capacity": "business",
      "city": "Berlin",
      "country": "DE",
      "name": "Musterfirma GmbH",
      "postal_code": "10115",
      "street": "Beispielweg 5"
    },
    "external_reference": "projekt-2026-11",
    "lines": [
      {
        "description": "Softwareentwicklung",
        "details": "Konzeption und Umsetzung",
        "quantity": "2.5",
        "tax_category": "standard",
        "unit": "HUR",
        "unit_net_cents": 10000
      }
    ],
    "schema_version": "1",
    "service_period": {
      "end": "2026-11-30",
      "start": "2026-11-01"
    }
  },
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`DraftView`](#modell-DraftView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-5"></a>

### POST `/v1/drafts/{draft_id}/delete`

**Entwurf verwerfen**

**Berechtigung** `draft:manage`

Entfernt nur den angegebenen Bearbeitungsstand eines noch vorhandenen Entwurfs.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `draft_id` | Pfad | `string` (`uuid`) | Ja | Kennung des Entwurfs im ausgewählten Unternehmen. | – |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`DraftVersion`](#modell-DraftVersion) | – | – |

Beispiel für `application/json`

```json
{
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | `object` | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-32"></a>

### GET `/v1/issuers/{external_id}/drafts`

**Entwürfe auflisten**

**Berechtigung** `draft:manage`

Zeigt bis zu 25 Entwürfe des Unternehmens, zuletzt bearbeitete zuerst.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `offset` | Abfrage | `integer` | Nein | Anzahl zu überspringender Entwürfe. | Minimum `0` · Maximum `2147483647` · Standard `0` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`DraftPage`](#modell-DraftPage) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-33"></a>

### POST `/v1/issuers/{external_id}/drafts`

**Entwurf speichern**

**Berechtigung** `draft:manage`

Speichert Eingaben und Anlagen ohne Nummer oder Freigabe. Die Vorschau bleibt flüchtig.

Bei Anlagen enthält das Multipart-Textfeld `invoice` den vollständigen JSON-Auftrag nach `DraftInput` einschließlich der Hülle `invoice`. Zu jeder ID in `invoice.attachments` gehört ein Dateifeld. Die Antwort enthält die Dateien nach Konvertierung und gewählter Metadatenentfernung als Base64 in `files`.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`DraftInput`](#modell-DraftInput) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"invoice\": {\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "invoice": {
    "currency": "EUR",
    "customer": {
      "capacity": "business",
      "city": "Berlin",
      "country": "DE",
      "name": "Musterfirma GmbH",
      "postal_code": "10115",
      "street": "Beispielweg 5"
    },
    "external_reference": "projekt-2026-11",
    "lines": [
      {
        "description": "Softwareentwicklung",
        "details": "Konzeption und Umsetzung",
        "quantity": "2.5",
        "tax_category": "standard",
        "unit": "HUR",
        "unit_net_cents": 10000
      }
    ],
    "schema_version": "1",
    "service_period": {
      "end": "2026-11-30",
      "start": "2026-11-01"
    }
  }
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `201` | Erfolgreich verarbeitet. | `application/json` | [`DraftView`](#modell-DraftView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-34"></a>

### GET `/v1/issuers/{external_id}/drafts/{draft_id}`

**Entwurf lesen**

**Berechtigung** `draft:manage`

Liefert den aktuellen Stand. Vor Ausstellung mit dem aktuellen Profil erneut prüfen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `draft_id` | Pfad | `string` (`uuid`) | Ja | Kennung des Entwurfs im ausgewählten Unternehmen. | – |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`DraftView`](#modell-DraftView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-35"></a>

### POST `/v1/issuers/{external_id}/drafts/{draft_id}`

**Entwurf ändern**

**Berechtigung** `draft:manage`

Ersetzt den gelesenen Stand einschließlich aller Dateien. Ohne Anlagen werden vorhandene Dateien entfernt. Bei Versionskonflikt den Entwurf erneut laden.

Bei Anlagen enthält das Multipart-Textfeld `invoice` den vollständigen JSON-Auftrag nach `DraftUpdate` einschließlich der Hülle `invoice`. Zu jeder ID in `invoice.attachments` gehört ein Dateifeld. Die Antwort enthält die Dateien nach Konvertierung und gewählter Metadatenentfernung als Base64 in `files`.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `draft_id` | Pfad | `string` (`uuid`) | Ja | Kennung des Entwurfs im ausgewählten Unternehmen. | – |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`DraftUpdate`](#modell-DraftUpdate) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"invoice\": {\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}, \"version\": 1}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "invoice": {
    "currency": "EUR",
    "customer": {
      "capacity": "business",
      "city": "Berlin",
      "country": "DE",
      "name": "Musterfirma GmbH",
      "postal_code": "10115",
      "street": "Beispielweg 5"
    },
    "external_reference": "projekt-2026-11",
    "lines": [
      {
        "description": "Softwareentwicklung",
        "details": "Konzeption und Umsetzung",
        "quantity": "2.5",
        "tax_category": "standard",
        "unit": "HUR",
        "unit_net_cents": 10000
      }
    ],
    "schema_version": "1",
    "service_period": {
      "end": "2026-11-30",
      "start": "2026-11-01"
    }
  },
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`DraftView`](#modell-DraftView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-36"></a>

### POST `/v1/issuers/{external_id}/drafts/{draft_id}/delete`

**Entwurf verwerfen**

**Berechtigung** `draft:manage`

Entfernt nur den angegebenen Bearbeitungsstand eines noch vorhandenen Entwurfs.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `draft_id` | Pfad | `string` (`uuid`) | Ja | Kennung des Entwurfs im ausgewählten Unternehmen. | – |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`DraftVersion`](#modell-DraftVersion) | – | – |

Beispiel für `application/json`

```json
{
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | `object` | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Plattform

<a id="operation-26"></a>

### GET `/v1/issuers`

**Unternehmen auflisten**

**Berechtigung** `issuer:read`

Nur für Plattformschlüssel. Liefert ausschließlich die Unternehmen der eigenen Plattform.

**Anmeldung** `X-API-Key` (Header)

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | Liste von [`Company`](#modell-Company) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1.0` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-27"></a>

### POST `/v1/issuers`

**Unternehmen anlegen**

**Berechtigung** `issuer:create`

Nur für Plattformschlüssel. Legt ein neues Unternehmen mit einer innerhalb der Plattform eindeutigen Kennung an. Bestehende Unternehmen werden nicht übernommen.

**Anmeldung** `X-API-Key` (Header)

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`Registration`](#modell-Registration) | – | – |

Beispiel für `application/json`

```json
{
  "city": "Hamburg",
  "country": "DE",
  "external_id": "firm_123",
  "invoice_prefix": "KM",
  "name": "Beispielkanzlei",
  "postal_code": "20095",
  "street": "Musterweg 1",
  "tax_category": "standard",
  "tax_number": "22/123/45678"
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `201` | Unternehmen angelegt. | `application/json` | [`Company`](#modell-Company) | `Location` (`string` · Relative Adresse des neuen Ausstellerprofils auf dieser Plattform.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1.0` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Rechnungen

<a id="operation-9"></a>

### GET `/v1/invoices`

**Rechnungen und Stornos auflisten**

**Berechtigung** `invoice:read`

Zeigt die Belege des Unternehmens in absteigender Reihenfolge. Filter lassen sich kombinieren. Für die nächste Seite next_cursor als cursor senden und die Filter beibehalten.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `cursor` | Abfrage | `integer` oder `null` | Nein | Fortsetzungswert aus next_cursor der vorherigen Seite. | Minimum `1` · Maximum `9223372036854775807` |
| `end` | Abfrage | `string` (`date`) oder `null` | Nein | Letztes Ausstellungsdatum einschließlich, im Format JJJJ-MM-TT. | – |
| `limit` | Abfrage | `integer` | Nein | Höchstzahl der Belege je Seite. | Minimum `1` · Maximum `100` · Standard `50` |
| `number` | Abfrage | `string` oder `null` | Nein | Vollständige Rechnungs- oder Stornonummer. | – |
| `reference` | Abfrage | `string` oder `null` | Nein | Exakte externe Referenz des Auftrags. | – |
| `start` | Abfrage | `string` (`date`) oder `null` | Nein | Erstes Ausstellungsdatum einschließlich, im Format JJJJ-MM-TT. | – |
| `status` | Abfrage | `string` oder `null` | Nein | Bearbeitungsstatus. reserved und failed kommen bei älteren Belegen vor. | Erlaubt `"reserved"`, `"archive_pending"`, `"issued"`, `"failed"` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`InvoicePage`](#modell-InvoicePage) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-10"></a>

### POST `/v1/invoices`

**Rechnung verbindlich ausstellen**

**Berechtigung** `invoice:issue`

Erzeugt eine nummerierte Rechnung und prüft das ZUGFeRD-PDF. Bei aktivem Archiv ist das Original erst nach dessen Bestätigung abrufbar. Ohne template gilt die Gestaltung des Ausstellers. Für email_to ist zusätzlich invoice:send erforderlich. Im Gründungsmodus ohne Steuerkennung ist die Ausstellung gesperrt (HTTP 409). Ein gespeicherter Entwurf kann mit X-Draft-Id und X-Draft-Version bei erfolgreicher Nummernvergabe entfernt werden. Dafür ist draft:manage erforderlich. Die vollständigen Rechnungsdaten sind weiterhin zu übermitteln.

### Multipart-Beispiel

Das Textfeld `invoice` enthält JSON nach `IssueRequest`. Die Anlagen-ID
`beleg` benennt das Dateifeld. Der Dateiname `Beleg.png` und der Medientyp
`image/png` müssen zur Datei passen. Nur mit einem Testzugang ausführen.
`INVOICE_URL` bezeichnet die Adresse des Testdienstes. `AUTH` muss auf eine
geschützte curl-Konfigurationsdatei mit dem Header `X-API-Key` verweisen.
Einen absoluten Pfad verwenden. Die Befehle arbeiten in einem neuen privaten
Testordner.

```sh
umask 077
WORKDIR=$(mktemp -d)
cd "$WORKDIR"
python3 - <<'PY'
import base64
from pathlib import Path

image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgaGgAAAGEAQFWjyAjAAAAAElFTkSuQmCC")
Path("Beleg.png").write_bytes(image)
PY
cat > invoice.json <<'JSON'
{
  "schema_version": "1",
  "external_reference": "projekt-2026-11",
  "customer": {
    "name": "Musterfirma GmbH",
    "street": "Beispielweg 5",
    "postal_code": "10115",
    "city": "Berlin",
    "country": "DE",
    "capacity": "business"
  },
  "currency": "EUR",
  "service_period": {
    "start": "2026-11-01",
    "end": "2026-11-30"
  },
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "unit": "HUR",
      "unit_net_cents": 10000,
      "tax_category": "standard"
    }
  ],
  "attachments": [
    {
      "id": "beleg",
      "filename": "Beleg.png",
      "description": "Beispielanlage"
    }
  ]
}
JSON
```

Die Vorschau lässt sich so abrufen.

```sh
: "${INVOICE_URL:?INVOICE_URL setzen}" "${AUTH:?AUTH setzen}"
curl --fail --config "$AUTH" --dump-header preview.headers --output preview.pdf \
  -F 'invoice=<invoice.json;type=application/json' \
  -F 'beleg=@Beleg.png;type=image/png' \
  "$INVOICE_URL/v1/invoices/preview"
```

Die Vorschau prüfen. Die folgende Ausstellung nur nach ausdrücklicher Freigabe
ausführen. `KEY` muss eine vorab gesicherte neue Idempotenzkennung enthalten.
Bei einer Wiederholung denselben Schlüssel und dieselben Daten verwenden.

```sh
: "${KEY:?KEY setzen}"
FINGERPRINT=$(awk 'tolower($1) == "x-preview-fingerprint:" {gsub(/\r/, "", $2); print $2}' preview.headers)
test -n "$FINGERPRINT" || exit 1
printf 'Nach Prüfung AUSSTELLEN eingeben: '
read -r CONFIRM
test "$CONFIRM" = "AUSSTELLEN" || exit 1
curl --fail --config "$AUTH" \
  -H "Idempotency-Key: $KEY" \
  -H "X-Preview-Fingerprint: $FINGERPRINT" \
  -F 'invoice=<invoice.json;type=application/json' \
  -F 'beleg=@Beleg.png;type=image/png' \
  "$INVOICE_URL/v1/invoices"
```

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `Idempotency-Key` | Header | `string` | Ja | Eindeutiger Schlüssel je Auftrag. Bei Wiederholung denselben Wert und unveränderte Daten senden. | Mindestlänge `1` · Höchstlänge `128` · Muster `^[!-~]+$` |
| `X-Draft-Id` | Header | `string` (`uuid`) oder `null` | Nein | Optionaler Entwurf, der mit der Nummernvergabe entfernt wird. Erfordert draft:manage und X-Draft-Version. | – |
| `X-Draft-Version` | Header | `integer` oder `null` | Nein | Zuletzt gelesene Version des Entwurfs. Nur zusammen mit X-Draft-Id. | Minimum `1` · Maximum `2147483647` |
| `X-Preview-Fingerprint` | Header | `string` oder `null` | Nein | Optionaler Fingerabdruck der bestätigten Vorschau. Bei Abweichung folgt HTTP 409. | Muster `^[a-f0-9]{64}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`IssueRequest`](#modell-IssueRequest) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "currency": "EUR",
  "customer": {
    "capacity": "business",
    "city": "Berlin",
    "country": "DE",
    "name": "Musterfirma GmbH",
    "postal_code": "10115",
    "street": "Beispielweg 5"
  },
  "external_reference": "projekt-2026-11",
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "tax_category": "standard",
      "unit": "HUR",
      "unit_net_cents": 10000
    }
  ],
  "schema_version": "1",
  "service_period": {
    "end": "2026-11-30",
    "start": "2026-11-01"
  }
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Beleg ausgestellt und abrufbar. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.) |
| `202` | Auftrag angenommen. Bearbeitung oder Archivierung läuft noch. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.)<br>`Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `500` | Das Dokument konnte nicht gerendert werden. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Vorübergehend nicht verfügbar. Den unveränderten Auftrag mit demselben Schlüssel wiederholen. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-11"></a>

### POST `/v1/invoices/preview`

**PDF-Vorschau erstellen**

**Berechtigung** `invoice:preview`

Erzeugt eine flüchtige PDF-Vorschau ohne Nummer. Nur bei persist=true speichert der Dienst nach erfolgreicher Prüfung zusätzlich einen neuen Entwurf mit Anlagen. Dafür ist draft:manage erforderlich. Jeder erfolgreiche Aufruf mit persist=true legt einen eigenen Entwurf an. Den Fingerabdruck für eine spätere Freigabe aufbewahren. Anlagen im Multipart-Format bei der Ausstellung unverändert erneut mitsenden.

### Multipart-Beispiel

Das Textfeld `invoice` enthält JSON nach `InvoiceRequest`. Die Anlagen-ID
`beleg` benennt das Dateifeld. Der Dateiname `Beleg.png` und der Medientyp
`image/png` müssen zur Datei passen. Nur mit einem Testzugang ausführen.
`INVOICE_URL` bezeichnet die Adresse des Testdienstes. `AUTH` muss auf eine
geschützte curl-Konfigurationsdatei mit dem Header `X-API-Key` verweisen.
Einen absoluten Pfad verwenden. Die Befehle arbeiten in einem neuen privaten
Testordner.

```sh
umask 077
WORKDIR=$(mktemp -d)
cd "$WORKDIR"
python3 - <<'PY'
import base64
from pathlib import Path

image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgaGgAAAGEAQFWjyAjAAAAAElFTkSuQmCC")
Path("Beleg.png").write_bytes(image)
PY
cat > invoice.json <<'JSON'
{
  "schema_version": "1",
  "external_reference": "projekt-2026-11",
  "customer": {
    "name": "Musterfirma GmbH",
    "street": "Beispielweg 5",
    "postal_code": "10115",
    "city": "Berlin",
    "country": "DE",
    "capacity": "business"
  },
  "currency": "EUR",
  "service_period": {
    "start": "2026-11-01",
    "end": "2026-11-30"
  },
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "unit": "HUR",
      "unit_net_cents": 10000,
      "tax_category": "standard"
    }
  ],
  "attachments": [
    {
      "id": "beleg",
      "filename": "Beleg.png",
      "description": "Beispielanlage"
    }
  ]
}
JSON
```

Die Vorschau lässt sich so abrufen.

```sh
: "${INVOICE_URL:?INVOICE_URL setzen}" "${AUTH:?AUTH setzen}"
curl --fail --config "$AUTH" --dump-header preview.headers --output preview.pdf \
  -F 'invoice=<invoice.json;type=application/json' \
  -F 'beleg=@Beleg.png;type=image/png' \
  "$INVOICE_URL/v1/invoices/preview"
```

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `X-Preview-Fingerprint` | Header | `string` oder `null` | Nein | Optionaler Fingerabdruck der bestätigten Vorschau. Bei Abweichung folgt HTTP 409. | Muster `^[a-f0-9]{64}$` |
| `persist` | Abfrage | `string` | Nein | Nur true speichert zusätzlich die Eingaben mit Anlagen als neuen Entwurf. | Standard `"false"` · Erlaubt `"true"`, `"false"` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`InvoiceRequest`](#modell-InvoiceRequest) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "currency": "EUR",
  "customer": {
    "capacity": "business",
    "city": "Berlin",
    "country": "DE",
    "name": "Musterfirma GmbH",
    "postal_code": "10115",
    "street": "Beispielweg 5"
  },
  "external_reference": "projekt-2026-11",
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "tax_category": "standard",
      "unit": "HUR",
      "unit_net_cents": 10000
    }
  ],
  "schema_version": "1",
  "service_period": {
    "end": "2026-11-30",
    "start": "2026-11-01"
  }
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | PDF-Entwurf mit Freigabefingerabdruck. | `application/pdf` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Vorschau zur Anzeige im Browser mit festem Dateinamen.)<br>`X-Draft-Id` (`string` (`uuid`) · ID des neuen Entwurfs, nur bei persist=true.)<br>`X-Draft-Version` (`integer` · Minimum `1` · Version des neuen Entwurfs, nur bei persist=true.)<br>`X-Preview-Fingerprint` (`string` · Muster `^[a-f0-9]{64}$` · Prüfwert für die unveränderte Freigabe dieser Vorschau.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `500` | Das Dokument konnte nicht gerendert werden. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-12"></a>

### GET `/v1/invoices/{invoice_id}`

**Belegstatus und Summen abrufen**

**Berechtigung** `invoice:read`

Liefert Nummer, Status, Beträge, Bezüge zu anderen Belegen und Anlagen. Für den Download auf issued warten. Die Prüfsumme bezieht sich auf das gespeicherte PDF.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-14"></a>

### POST `/v1/invoices/{invoice_id}/cancellations`

**Rechnung vollständig stornieren**

**Berechtigung** `invoice:cancel`

Erstellt einen eigenen Gegenbeleg mit Bezug auf die ausgestellte Rechnung. Der Grund ist erforderlich. Das Original bleibt erhalten. Die API weist negative Summen aus. Für email_to ist zusätzlich invoice:send erforderlich.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `Idempotency-Key` | Header | `string` | Ja | Eindeutiger Schlüssel je Auftrag. Bei Wiederholung denselben Wert und unveränderte Daten senden. | Mindestlänge `1` · Höchstlänge `128` · Muster `^[!-~]+$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`Cancellation`](#modell-Cancellation) | – | – |

Beispiel für `application/json`

```json
{
  "reason": "Auftrag aufgehoben"
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Beleg ausgestellt und abrufbar. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.) |
| `202` | Auftrag angenommen. Bearbeitung oder Archivierung läuft noch. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.)<br>`Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `500` | Das Dokument konnte nicht gerendert werden. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Vorübergehend nicht verfügbar. Den unveränderten Auftrag mit demselben Schlüssel wiederholen. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-40"></a>

### GET `/v1/issuers/{external_id}/invoices`

**Rechnungen und Stornos auflisten**

**Berechtigung** `invoice:read`

Zeigt die Belege des Unternehmens in absteigender Reihenfolge. Filter lassen sich kombinieren. Für die nächste Seite next_cursor als cursor senden und die Filter beibehalten.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `cursor` | Abfrage | `integer` oder `null` | Nein | Fortsetzungswert aus next_cursor der vorherigen Seite. | Minimum `1` · Maximum `9223372036854775807` |
| `end` | Abfrage | `string` (`date`) oder `null` | Nein | Letztes Ausstellungsdatum einschließlich, im Format JJJJ-MM-TT. | – |
| `limit` | Abfrage | `integer` | Nein | Höchstzahl der Belege je Seite. | Minimum `1` · Maximum `100` · Standard `50` |
| `number` | Abfrage | `string` oder `null` | Nein | Vollständige Rechnungs- oder Stornonummer. | – |
| `reference` | Abfrage | `string` oder `null` | Nein | Exakte externe Referenz des Auftrags. | – |
| `start` | Abfrage | `string` (`date`) oder `null` | Nein | Erstes Ausstellungsdatum einschließlich, im Format JJJJ-MM-TT. | – |
| `status` | Abfrage | `string` oder `null` | Nein | Bearbeitungsstatus. reserved und failed kommen bei älteren Belegen vor. | Erlaubt `"reserved"`, `"archive_pending"`, `"issued"`, `"failed"` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`InvoicePage`](#modell-InvoicePage) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-41"></a>

### POST `/v1/issuers/{external_id}/invoices`

**Rechnung verbindlich ausstellen**

**Berechtigung** `invoice:issue`

Erzeugt eine nummerierte Rechnung und prüft das ZUGFeRD-PDF. Bei aktivem Archiv ist das Original erst nach dessen Bestätigung abrufbar. Ohne template gilt die Gestaltung des Ausstellers. Für email_to ist zusätzlich invoice:send erforderlich. Im Gründungsmodus ohne Steuerkennung ist die Ausstellung gesperrt (HTTP 409). Ein gespeicherter Entwurf kann mit X-Draft-Id und X-Draft-Version bei erfolgreicher Nummernvergabe entfernt werden. Dafür ist draft:manage erforderlich. Die vollständigen Rechnungsdaten sind weiterhin zu übermitteln.

### Multipart-Beispiel

Das Textfeld `invoice` enthält JSON nach `IssueRequest`. Die Anlagen-ID
`beleg` benennt das Dateifeld. Der Dateiname `Beleg.png` und der Medientyp
`image/png` müssen zur Datei passen. Nur mit einem Testzugang ausführen.
`INVOICE_URL` bezeichnet die Adresse des Testdienstes. `AUTH` muss auf eine
geschützte curl-Konfigurationsdatei mit dem Header `X-API-Key` verweisen.
Einen absoluten Pfad verwenden. Die Befehle arbeiten in einem neuen privaten
Testordner.

```sh
umask 077
WORKDIR=$(mktemp -d)
cd "$WORKDIR"
python3 - <<'PY'
import base64
from pathlib import Path

image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgaGgAAAGEAQFWjyAjAAAAAElFTkSuQmCC")
Path("Beleg.png").write_bytes(image)
PY
cat > invoice.json <<'JSON'
{
  "schema_version": "1",
  "external_reference": "projekt-2026-11",
  "customer": {
    "name": "Musterfirma GmbH",
    "street": "Beispielweg 5",
    "postal_code": "10115",
    "city": "Berlin",
    "country": "DE",
    "capacity": "business"
  },
  "currency": "EUR",
  "service_period": {
    "start": "2026-11-01",
    "end": "2026-11-30"
  },
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "unit": "HUR",
      "unit_net_cents": 10000,
      "tax_category": "standard"
    }
  ],
  "attachments": [
    {
      "id": "beleg",
      "filename": "Beleg.png",
      "description": "Beispielanlage"
    }
  ]
}
JSON
```

Die Vorschau lässt sich so abrufen.

```sh
: "${INVOICE_URL:?INVOICE_URL setzen}" "${AUTH:?AUTH setzen}"
curl --fail --config "$AUTH" --dump-header preview.headers --output preview.pdf \
  -F 'invoice=<invoice.json;type=application/json' \
  -F 'beleg=@Beleg.png;type=image/png' \
  "$INVOICE_URL/v1/issuers/firm_123/invoices/preview"
```

Die Vorschau prüfen. Die folgende Ausstellung nur nach ausdrücklicher Freigabe
ausführen. `KEY` muss eine vorab gesicherte neue Idempotenzkennung enthalten.
Bei einer Wiederholung denselben Schlüssel und dieselben Daten verwenden.

```sh
: "${KEY:?KEY setzen}"
FINGERPRINT=$(awk 'tolower($1) == "x-preview-fingerprint:" {gsub(/\r/, "", $2); print $2}' preview.headers)
test -n "$FINGERPRINT" || exit 1
printf 'Nach Prüfung AUSSTELLEN eingeben: '
read -r CONFIRM
test "$CONFIRM" = "AUSSTELLEN" || exit 1
curl --fail --config "$AUTH" \
  -H "Idempotency-Key: $KEY" \
  -H "X-Preview-Fingerprint: $FINGERPRINT" \
  -F 'invoice=<invoice.json;type=application/json' \
  -F 'beleg=@Beleg.png;type=image/png' \
  "$INVOICE_URL/v1/issuers/firm_123/invoices"
```

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `Idempotency-Key` | Header | `string` | Ja | Eindeutiger Schlüssel je Auftrag. Bei Wiederholung denselben Wert und unveränderte Daten senden. | Mindestlänge `1` · Höchstlänge `128` · Muster `^[!-~]+$` |
| `X-Draft-Id` | Header | `string` (`uuid`) oder `null` | Nein | Optionaler Entwurf, der mit der Nummernvergabe entfernt wird. Erfordert draft:manage und X-Draft-Version. | – |
| `X-Draft-Version` | Header | `integer` oder `null` | Nein | Zuletzt gelesene Version des Entwurfs. Nur zusammen mit X-Draft-Id. | Minimum `1` · Maximum `2147483647` |
| `X-Preview-Fingerprint` | Header | `string` oder `null` | Nein | Optionaler Fingerabdruck der bestätigten Vorschau. Bei Abweichung folgt HTTP 409. | Muster `^[a-f0-9]{64}$` |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`IssueRequest`](#modell-IssueRequest) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "currency": "EUR",
  "customer": {
    "capacity": "business",
    "city": "Berlin",
    "country": "DE",
    "name": "Musterfirma GmbH",
    "postal_code": "10115",
    "street": "Beispielweg 5"
  },
  "external_reference": "projekt-2026-11",
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "tax_category": "standard",
      "unit": "HUR",
      "unit_net_cents": 10000
    }
  ],
  "schema_version": "1",
  "service_period": {
    "end": "2026-11-30",
    "start": "2026-11-01"
  }
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Beleg ausgestellt und abrufbar. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.) |
| `202` | Auftrag angenommen. Bearbeitung oder Archivierung läuft noch. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.)<br>`Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `500` | Das Dokument konnte nicht gerendert werden. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Vorübergehend nicht verfügbar. Den unveränderten Auftrag mit demselben Schlüssel wiederholen. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-42"></a>

### POST `/v1/issuers/{external_id}/invoices/preview`

**PDF-Vorschau erstellen**

**Berechtigung** `invoice:preview`

Erzeugt eine flüchtige PDF-Vorschau ohne Nummer. Nur bei persist=true speichert der Dienst nach erfolgreicher Prüfung zusätzlich einen neuen Entwurf mit Anlagen. Dafür ist draft:manage erforderlich. Jeder erfolgreiche Aufruf mit persist=true legt einen eigenen Entwurf an. Den Fingerabdruck für eine spätere Freigabe aufbewahren. Anlagen im Multipart-Format bei der Ausstellung unverändert erneut mitsenden.

### Multipart-Beispiel

Das Textfeld `invoice` enthält JSON nach `InvoiceRequest`. Die Anlagen-ID
`beleg` benennt das Dateifeld. Der Dateiname `Beleg.png` und der Medientyp
`image/png` müssen zur Datei passen. Nur mit einem Testzugang ausführen.
`INVOICE_URL` bezeichnet die Adresse des Testdienstes. `AUTH` muss auf eine
geschützte curl-Konfigurationsdatei mit dem Header `X-API-Key` verweisen.
Einen absoluten Pfad verwenden. Die Befehle arbeiten in einem neuen privaten
Testordner.

```sh
umask 077
WORKDIR=$(mktemp -d)
cd "$WORKDIR"
python3 - <<'PY'
import base64
from pathlib import Path

image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgaGgAAAGEAQFWjyAjAAAAAElFTkSuQmCC")
Path("Beleg.png").write_bytes(image)
PY
cat > invoice.json <<'JSON'
{
  "schema_version": "1",
  "external_reference": "projekt-2026-11",
  "customer": {
    "name": "Musterfirma GmbH",
    "street": "Beispielweg 5",
    "postal_code": "10115",
    "city": "Berlin",
    "country": "DE",
    "capacity": "business"
  },
  "currency": "EUR",
  "service_period": {
    "start": "2026-11-01",
    "end": "2026-11-30"
  },
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "unit": "HUR",
      "unit_net_cents": 10000,
      "tax_category": "standard"
    }
  ],
  "attachments": [
    {
      "id": "beleg",
      "filename": "Beleg.png",
      "description": "Beispielanlage"
    }
  ]
}
JSON
```

Die Vorschau lässt sich so abrufen.

```sh
: "${INVOICE_URL:?INVOICE_URL setzen}" "${AUTH:?AUTH setzen}"
curl --fail --config "$AUTH" --dump-header preview.headers --output preview.pdf \
  -F 'invoice=<invoice.json;type=application/json' \
  -F 'beleg=@Beleg.png;type=image/png' \
  "$INVOICE_URL/v1/issuers/firm_123/invoices/preview"
```

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `X-Preview-Fingerprint` | Header | `string` oder `null` | Nein | Optionaler Fingerabdruck der bestätigten Vorschau. Bei Abweichung folgt HTTP 409. | Muster `^[a-f0-9]{64}$` |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `persist` | Abfrage | `string` | Nein | Nur true speichert zusätzlich die Eingaben mit Anlagen als neuen Entwurf. | Standard `"false"` · Erlaubt `"true"`, `"false"` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`InvoiceRequest`](#modell-InvoiceRequest) | – | – |
| `multipart/form-data` | `object` | – | – |

Felder für `multipart/form-data`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | `string` | Ja | Nein | JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID. | Beispiel `"{\"schema_version\": \"1\", \"external_reference\": \"projekt-2026-11\", \"customer\": {\"name\": \"Musterfirma GmbH\", \"street\": \"Beispielweg 5\", \"postal_code\": \"10115\", \"city\": \"Berlin\", \"country\": \"DE\", \"capacity\": \"business\"}, \"currency\": \"EUR\", \"service_period\": {\"start\": \"2026-11-01\", \"end\": \"2026-11-30\"}, \"lines\": [{\"description\": \"Softwareentwicklung\", \"details\": \"Konzeption und Umsetzung\", \"quantity\": \"2.5\", \"unit\": \"HUR\", \"unit_net_cents\": 10000, \"tax_category\": \"standard\"}], \"attachments\": [{\"id\": \"beleg\", \"filename\": \"Beleg.png\", \"description\": \"Beispielanlage\"}]}"` |

Weitere Felder

`string` (`binary`)

Beispiel für `application/json`

```json
{
  "currency": "EUR",
  "customer": {
    "capacity": "business",
    "city": "Berlin",
    "country": "DE",
    "name": "Musterfirma GmbH",
    "postal_code": "10115",
    "street": "Beispielweg 5"
  },
  "external_reference": "projekt-2026-11",
  "lines": [
    {
      "description": "Softwareentwicklung",
      "details": "Konzeption und Umsetzung",
      "quantity": "2.5",
      "tax_category": "standard",
      "unit": "HUR",
      "unit_net_cents": 10000
    }
  ],
  "schema_version": "1",
  "service_period": {
    "end": "2026-11-30",
    "start": "2026-11-01"
  }
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | PDF-Entwurf mit Freigabefingerabdruck. | `application/pdf` | `string` (`binary`) | `Cache-Control` (`string` · Festwert `"no-store"` · Die Antwort darf nicht zwischengespeichert werden.)<br>`Content-Digest` (`string` · SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.)<br>`Content-Disposition` (`string` · Vorschau zur Anzeige im Browser mit festem Dateinamen.)<br>`X-Draft-Id` (`string` (`uuid`) · ID des neuen Entwurfs, nur bei persist=true.)<br>`X-Draft-Version` (`integer` · Minimum `1` · Version des neuen Entwurfs, nur bei persist=true.)<br>`X-Preview-Fingerprint` (`string` · Muster `^[a-f0-9]{64}$` · Prüfwert für die unveränderte Freigabe dieser Vorschau.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `500` | Das Dokument konnte nicht gerendert werden. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-43"></a>

### GET `/v1/issuers/{external_id}/invoices/{invoice_id}`

**Belegstatus und Summen abrufen**

**Berechtigung** `invoice:read`

Liefert Nummer, Status, Beträge, Bezüge zu anderen Belegen und Anlagen. Für den Download auf issued warten. Die Prüfsumme bezieht sich auf das gespeicherte PDF.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-45"></a>

### POST `/v1/issuers/{external_id}/invoices/{invoice_id}/cancellations`

**Rechnung vollständig stornieren**

**Berechtigung** `invoice:cancel`

Erstellt einen eigenen Gegenbeleg mit Bezug auf die ausgestellte Rechnung. Der Grund ist erforderlich. Das Original bleibt erhalten. Die API weist negative Summen aus. Für email_to ist zusätzlich invoice:send erforderlich.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `Idempotency-Key` | Header | `string` | Ja | Eindeutiger Schlüssel je Auftrag. Bei Wiederholung denselben Wert und unveränderte Daten senden. | Mindestlänge `1` · Höchstlänge `128` · Muster `^[!-~]+$` |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`Cancellation`](#modell-Cancellation) | – | – |

Beispiel für `application/json`

```json
{
  "reason": "Auftrag aufgehoben"
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Beleg ausgestellt und abrufbar. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.) |
| `202` | Auftrag angenommen. Bearbeitung oder Archivierung läuft noch. | `application/json` | [`InvoiceView`](#modell-InvoiceView) | `Location` (`string` · Relative URL für die Statusabfrage.)<br>`Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `500` | Das Dokument konnte nicht gerendert werden. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Vorübergehend nicht verfügbar. Den unveränderten Auftrag mit demselben Schlüssel wiederholen. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Versand

<a id="operation-15"></a>

### GET `/v1/invoices/{invoice_id}/deliveries`

**Versandverlauf abrufen**

**Berechtigung** `invoice:send`

Liefert Aufträge und Versuche für den Beleg. sent bezeichnet die Annahme durch den SMTP-Server. Bei unknown vor erneutem Versand die tatsächliche Annahme klären.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | Liste von [`DeliveryView`](#modell-DeliveryView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-16"></a>

### POST `/v1/invoices/{invoice_id}/deliveries`

**E-Mail-Versand beauftragen**

**Berechtigung** `invoice:send`

Sendet das ausgestellte Original über die konfigurierte SMTP-Verbindung. Bei Wiederholung denselben Schlüssel, Beleg und Empfänger angeben. Für einen weiteren Versand einen neuen Schlüssel wählen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `Idempotency-Key` | Header | `string` | Ja | Eindeutiger Schlüssel je Auftrag. Bei Wiederholung denselben Wert und unveränderte Daten senden. | Mindestlänge `1` · Höchstlänge `128` · Muster `^[!-~]+$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`SendRequest`](#modell-SendRequest) | – | – |

Beispiel für `application/json`

```json
{
  "recipient": "buchhaltung@example.org"
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `202` | Versandauftrag angenommen. Den Verlauf über Location prüfen. | `application/json` | [`DeliveryView`](#modell-DeliveryView) | `Location` (`string` · Relative URL für die Statusabfrage.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-24"></a>

### GET `/v1/issuer/smtp`

**SMTP-Einstellungen lesen**

**Berechtigung** `smtp:manage`

Zeigt den Versandmodus und die Verfügbarkeit des globalen Zugangs. Das gespeicherte Passwort wird nie ausgegeben.

**Anmeldung** `X-API-Key` (Header)

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`SMTPView`](#modell-SMTPView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1.0` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-25"></a>

### PUT `/v1/issuer/smtp`

**SMTP-Einstellungen ändern**

**Berechtigung** `smtp:manage`

Die SMTP-Version im JSON mitsenden. Bei company sind eigene Serverdaten erforderlich. Beim erstmaligen Einrichten oder Wechsel der Verbindung ein Passwort angeben. Der Wechsel zu disabled oder global entfernt den eigenen Zugang.

**Anmeldung** `X-API-Key` (Header)

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`SMTPChange`](#modell-SMTPChange) | – | – |

Beispiel für `application/json`

```json
{
  "mode": "disabled",
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`SMTPView`](#modell-SMTPView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1.0` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-46"></a>

### GET `/v1/issuers/{external_id}/invoices/{invoice_id}/deliveries`

**Versandverlauf abrufen**

**Berechtigung** `invoice:send`

Liefert Aufträge und Versuche für den Beleg. sent bezeichnet die Annahme durch den SMTP-Server. Bei unknown vor erneutem Versand die tatsächliche Annahme klären.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | Liste von [`DeliveryView`](#modell-DeliveryView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-47"></a>

### POST `/v1/issuers/{external_id}/invoices/{invoice_id}/deliveries`

**E-Mail-Versand beauftragen**

**Berechtigung** `invoice:send`

Sendet das ausgestellte Original über die konfigurierte SMTP-Verbindung. Bei Wiederholung denselben Schlüssel, Beleg und Empfänger angeben. Für einen weiteren Versand einen neuen Schlüssel wählen.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `Idempotency-Key` | Header | `string` | Ja | Eindeutiger Schlüssel je Auftrag. Bei Wiederholung denselben Wert und unveränderte Daten senden. | Mindestlänge `1` · Höchstlänge `128` · Muster `^[!-~]+$` |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `invoice_id` | Pfad | `string` (`uuid`) | Ja | ID des Belegs im ausgewählten Unternehmen. | – |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`SendRequest`](#modell-SendRequest) | – | – |

Beispiel für `application/json`

```json
{
  "recipient": "buchhaltung@example.org"
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `202` | Versandauftrag angenommen. Den Verlauf über Location prüfen. | `application/json` | [`DeliveryView`](#modell-DeliveryView) | `Location` (`string` · Relative URL für die Statusabfrage.) |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-51"></a>

### GET `/v1/issuers/{external_id}/smtp`

**SMTP-Einstellungen lesen**

**Berechtigung** `smtp:manage`

Zeigt den Versandmodus und die Verfügbarkeit des globalen Zugangs. Das gespeicherte Passwort wird nie ausgegeben.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`SMTPView`](#modell-SMTPView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

<a id="operation-52"></a>

### PUT `/v1/issuers/{external_id}/smtp`

**SMTP-Einstellungen ändern**

**Berechtigung** `smtp:manage`

Die SMTP-Version im JSON mitsenden. Bei company sind eigene Serverdaten erforderlich. Beim erstmaligen Einrichten oder Wechsel der Verbindung ein Passwort angeben. Der Wechsel zu disabled oder global entfernt den eigenen Zugang.

**Anmeldung** `X-API-Key` (Header)

**Parameter**

| Name | Ort | Typ | Pflicht | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | Pfad | `string` | Ja | Kennung des Unternehmens auf dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |

**Anfragekörper**

Pflicht.

| Medientyp | Schema | Beschreibung | Vorgaben |
| --- | --- | --- | --- |
| `application/json` | [`SMTPChange`](#modell-SMTPChange) | – | – |

Beispiel für `application/json`

```json
{
  "mode": "disabled",
  "version": 1
}
```

**Antworten**

| Status | Bedeutung | Medientyp | Schema | Header |
| --- | --- | --- | --- | --- |
| `200` | Erfolgreich verarbeitet. | `application/json` | [`SMTPView`](#modell-SMTPView) | – |
| `401` | Der API-Schlüssel fehlt oder ist ungültig. | `application/json` | [`Error`](#modell-Error) | – |
| `403` | Dem Schlüssel fehlt eine erforderliche Berechtigung. | `application/json` | [`Error`](#modell-Error) | – |
| `404` | Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden. | `application/json` | [`Error`](#modell-Error) | – |
| `409` | Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand. | `application/json` | [`Error`](#modell-Error) | – |
| `413` | Die Anfrage überschreitet die zulässige Größe. | `application/json` | [`Error`](#modell-Error) | – |
| `422` | Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung. | `application/json` | [`Error`](#modell-Error) | – |
| `503` | Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar. | `application/json` | [`Error`](#modell-Error) | `Retry-After` (`integer` · Minimum `1` · Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.) |

## Modelle

<a id="modell-Accent"></a>

### `Accent`

Typ `string`

Vorgaben Muster `^(?:teal|navy|berry|#[0-9a-fA-F]{6})(?![\s\S])`

<a id="modell-ArchiveChange"></a>

### `ArchiveChange`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `mode` | [`ArchiveMode`](#modell-ArchiveMode) | Ja | Nein | Archivart des Unternehmenskontos. disabled überlässt die Archivierung dem Client, local nutzt lokalen Speicher und s3 den konfigurierten Objektspeicher. | Beispiel `"local"` |
| `s3_encrypted` | `boolean` | Nein | Ja | Bei S3 optional die erwartete clientseitige Verschlüsselung bestätigen. true verlangt ein verschlüsseltes Ziel. false erlaubt vor der ersten Speicherung die ausdrückliche Neuauswahl eines vom Betreiber auf Klartext umgestellten Ziels. Ohne Angabe gilt die Betreiberkonfiguration. Eine bestehende Schlüsselbindung bleibt geschützt. | Beispiel `true` |
| `version` | `integer` | Ja | Nein | Zuletzt gelesene Archivversion für die Prüfung auf gleichzeitige Änderungen. | Minimum `1.0` · Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-ArchiveMode"></a>

### `ArchiveMode`

Typ `string`

Vorgaben Erlaubt `"local"`, `"disabled"`, `"s3"`

<a id="modell-ArchiveView"></a>

### `ArchiveView`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `locked` | `boolean` | Ja | Nein | Zeigt an, ob Archivart und Ziel nach der ersten verbindlichen Ausstellung festgeschrieben sind. | Beispiel `false` |
| `mode` | [`ArchiveMode`](#modell-ArchiveMode) | Ja | Nein | Archivart des Unternehmenskontos. disabled überlässt die Archivierung dem Client, local nutzt lokalen Speicher und s3 den konfigurierten Objektspeicher. | Beispiel `"local"` |
| `s3_available` | `boolean` | Ja | Nein | Zeigt an, ob ein S3-Ziel konfiguriert ist und zu einem bereits festgeschriebenen Ziel passt. | Beispiel `false` |
| `s3_encrypted` | `boolean` | Nein | Nein | Bei true verschlüsselt der Dienst die PDF vor dem S3-Upload. Fehlt das Feld, ist keine clientseitige Verschlüsselung ausgewiesen. Bei s3_plaintext_available kann S3 ausdrücklich ohne clientseitige Verschlüsselung neu gewählt werden. | Standard `false` · Beispiel `true` |
| `s3_plaintext_available` | `boolean` | Nein | Nein | Bei true ist ein Wechsel von verschlüsseltem S3 zu S3 ohne clientseitige Verschlüsselung möglich. Der Wechsel erfordert die ausdrückliche Bestätigung mit s3_encrypted: false. | Standard `false` · Beispiel `true` |
| `version` | `integer` | Ja | Nein | Zuletzt gelesene Archivversion für die Prüfung auf gleichzeitige Änderungen. | Minimum `1.0` · Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-Attachment"></a>

### `Attachment`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `description` | [`Label`](#modell-Label) | Nein | Ja | Optionale Bezeichnung der Anlage für das Anlagenverzeichnis, bis zu 160 Zeichen. | Beispiel `"Übernachtung in Berlin"` |
| `filename` | `string` | Ja | Nein | Dateiname der Anlage ohne Pfad. Bei HEIC und HEIF wird ein JPEG mit der Endung .jpg ausgegeben. | Höchstlänge `120` · Muster im OpenAPI-Vertrag · Beispiel `"Hotel.pdf"` |
| `id` | `string` | Ja | Nein | Eindeutige Anlagenkennung für das zugehörige Dateifeld im Multipart-Auftrag. invoice ist reserviert. | Muster `^[a-zA-Z0-9_-]{1,40}$` · Beispiel `"hotel"` |
| `strip_metadata` | `boolean` | Nein | Nein | Entfernt bei Bildern auf Wunsch Metadaten. Bei HEIC und HEIF entfernt der Dienst die Quellmetadaten immer. Für PDF nicht zulässig. | Standard `false` · Beispiel `true` |

Weitere Felder sind nicht erlaubt.

<a id="modell-AttemptView"></a>

### `AttemptView`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `at` | `integer` | Ja | Nein | Zeitpunkt des Ereignisses in Unix-Sekunden. | Beispiel `1797638400` |
| `error` | `string` | Ja | Ja | Optionale Fehlerkennung für dieses Versandereignis. | Beispiel `"acceptance_unclear"` |
| `status` | [`DeliveryStatus`](#modell-DeliveryStatus) | Ja | Nein | Versandstatus zum Zeitpunkt des Ereignisses. | Beispiel `"sent"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-BIC"></a>

### `BIC`

Typ `string`

Vorgaben Muster im OpenAPI-Vertrag

<a id="modell-BankName"></a>

### `BankName`

Typ `string`

Vorgaben Muster im OpenAPI-Vertrag

<a id="modell-Cancellation"></a>

### `Cancellation`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `email_to` | [`Mailbox`](#modell-Mailbox) | Nein | Ja | Optionale einzelne Empfängeradresse für den Versand des Stornobelegs. Erfordert zusätzlich invoice:send und gehört zum idempotenten Auftrag. | Beispiel `"ziel@example.org"` |
| `reason` | [`Label`](#modell-Label) | Ja | Nein | Begründung für das Vollstorno, die auf dem Stornobeleg erscheint. | Beispiel `"Auftrag aufgehoben"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-Company"></a>

### `Company`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `external_id` | `string` | Ja | Nein | Kennung innerhalb dieser Plattform. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` |
| `issuer_id` | `string` (`uuid`) | Ja | Nein | Interne Ausstellerkennung für die Administration. | – |
| `name` | `string` | Ja | Nein | Aktueller Name des Unternehmens. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-Contact"></a>

### `Contact`

Mindestens eine Angabe ist erforderlich. Ohne Kontakt das gesamte Feld weglassen oder null übergeben.

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `email` | [`Mailbox`](#modell-Mailbox) | Nein | Ja | Kontaktadresse auf dem Beleg. Löst keinen Versand aus. | Beispiel `"anna@example.org"` |
| `name` | [`ContactLabel`](#modell-ContactLabel) | Nein | Ja | Name der Ansprechperson. | Beispiel `"Anna Beispiel"` |
| `phone` | [`ContactLabel`](#modell-ContactLabel) | Nein | Ja | Telefonnummer für Rückfragen. | Beispiel `"+49 30 123456"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-ContactLabel"></a>

### `ContactLabel`

1 bis 160 Zeichen nach Entfernen von Leerraum an den Rändern.

Typ `string`

Vorgaben Mindestlänge `1` · Muster im OpenAPI-Vertrag

<a id="modell-Customer"></a>

### `Customer`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `capacity` | `string` | Ja | Nein | Eigenschaft des Rechnungsempfängers als Unternehmen oder Privatperson. | Erlaubt `"business"`, `"private"` · Beispiel `"business"` |
| `city` | [`Label`](#modell-Label) | Ja | Nein | Ort der Anschrift. | Beispiel `"Berlin"` |
| `contact` | [`Contact`](#modell-Contact) | Nein | Ja | Optionaler Kontakt für Rückfragen, getrennt von Firmenname und Versandadresse. | – |
| `country` | `string` | Ja | Nein | Länderkürzel der Anschrift. Der Dienst unterstützt hier ausschließlich Deutschland. | Festwert `"DE"` · Beispiel `"DE"` |
| `name` | [`Label`](#modell-Label) | Ja | Nein | Name oder Firma des Beteiligten. | Beispiel `"Musterfirma GmbH"` |
| `postal_code` | `string` | Ja | Nein | Fünfstellige deutsche Postleitzahl. | Muster `^[0-9]{5}$` · Beispiel `"10115"` |
| `street` | [`Label`](#modell-Label) | Ja | Nein | Straße und Hausnummer der Anschrift. | Beispiel `"Beispielweg 5"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-DeliveryStatus"></a>

### `DeliveryStatus`

Typ `string`

Vorgaben Erlaubt `"queued"`, `"sending"`, `"retry"`, `"sent"`, `"unknown"`, `"failed"`

<a id="modell-DeliveryView"></a>

### `DeliveryView`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `attempts` | `integer` | Ja | Nein | Anzahl der bisher begonnenen Versandversuche. | Beispiel `1` |
| `created_at` | `integer` | Ja | Nein | Zeitpunkt der Auftragserstellung in Unix-Sekunden. | Beispiel `1797638400` |
| `error` | `string` | Ja | Ja | Optionale Fehlerkennung des Versandauftrags. | Beispiel `"acceptance_unclear"` |
| `history` | Liste von [`AttemptView`](#modell-AttemptView) | Ja | Nein | Chronologischer Verlauf der Versandereignisse. | – |
| `id` | `string` (`uuid`) | Ja | Nein | Eindeutige ID des Versandauftrags. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `next_attempt_at` | `integer` | Ja | Ja | Frühester Zeitpunkt des nächsten Versuchs in Unix-Sekunden, falls eine Wiederholung geplant ist. | Beispiel `1797638460` |
| `recipient` | [`Mailbox`](#modell-Mailbox) | Ja | Nein | Empfängeradresse für diesen Versandauftrag. | Beispiel `"ziel@example.org"` |
| `status` | [`DeliveryStatus`](#modell-DeliveryStatus) | Ja | Nein | Aktueller Versandstatus. unknown bedeutet, dass die Annahme durch den SMTP-Server unklar ist und keine automatische Wiederholung erfolgt. | Beispiel `"queued"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-DiscountPercent"></a>

### `DiscountPercent`

Typ `string`

Vorgaben Muster im OpenAPI-Vertrag

<a id="modell-DraftInput"></a>

### `DraftInput`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | [`InvoiceRequest`](#modell-InvoiceRequest) | Ja | Nein | Bearbeitbare Rechnungsdaten. Bei Anlagen alle Dateien per Multipart mitsenden. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-DraftPage"></a>

### `DraftPage`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `items` | Liste von [`DraftSummary`](#modell-DraftSummary) | Ja | Nein | Entwürfe nach letzter Änderung absteigend. | – |
| `total` | `integer` | Ja | Nein | Anzahl der gespeicherten Entwürfe. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-DraftSummary"></a>

### `DraftSummary`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `customer` | `string` | Ja | Nein | Name des Rechnungsempfängers. | – |
| `id` | `string` (`uuid`) | Ja | Nein | Kennung des Entwurfs im Unternehmen. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `updated_at` | `string` | Ja | Nein | Speicherzeit in UTC. | – |
| `version` | [`Version`](#modell-Version) | Ja | Nein | Zuletzt gelesener Bearbeitungsstand. | Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-DraftUpdate"></a>

### `DraftUpdate`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `invoice` | [`InvoiceRequest`](#modell-InvoiceRequest) | Ja | Nein | Bearbeitbare Rechnungsdaten. Bei Anlagen alle Dateien per Multipart mitsenden. | – |
| `version` | [`Version`](#modell-Version) | Ja | Nein | Zuletzt gelesener Bearbeitungsstand. | Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-DraftVersion"></a>

### `DraftVersion`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `version` | [`Version`](#modell-Version) | Ja | Nein | Zuletzt gelesener Bearbeitungsstand. | Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-DraftView"></a>

### `DraftView`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `files` | `object` | Nein | Nein | Dateiinhalt je Anlagen-ID als Base64. Ohne Anlagen entfällt dieses Feld. | – |
| `id` | `string` (`uuid`) | Ja | Nein | Kennung des Entwurfs im Unternehmen. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `invoice` | [`InvoiceRequest`](#modell-InvoiceRequest) | Ja | Nein | Gespeicherte Eingaben mit den Metadaten der Anlagen. | – |
| `updated_at` | `string` | Ja | Nein | Speicherzeit in UTC. | – |
| `version` | [`Version`](#modell-Version) | Ja | Nein | Zuletzt gelesener Bearbeitungsstand. | Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-Error"></a>

### `Error`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `code` | `string` | Ja | Nein | Stabile Kennung für die Fehlerbehandlung. | Beispiel `"invalid_lines"` |
| `field` | `string` | Ja | Ja | Optionaler Pfad zum betroffenen Eingabefeld. Listenindizes beginnen bei null. | Beispiel `"body.lines.1.tax_category"` |
| `message` | `string` | Ja | Nein | Verständliche Fehlerbeschreibung auf Deutsch. | Beispiel `"Bitte prüfen Sie Steuerkategorie, Steuersatz und Nettobeträge."` |
| `request_id` | `string` | Ja | Nein | Vorgangs-ID zur Zuordnung einer Fehleranfrage. | Beispiel `"00000000000040008000000000000001"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-ExportError"></a>

### `ExportError`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `code` | `string` | Ja | Nein | Stabile Kennung für die Fehlerbehandlung. | Beispiel `"invalid_lines"` |
| `field` | `string` | Ja | Ja | Optionaler Pfad zum betroffenen Eingabefeld. Listenindizes beginnen bei null. | Beispiel `"body.lines.1.tax_category"` |
| `issues` | Liste von [`ExportIssue`](#modell-ExportIssue) | Ja | Nein | Alle betroffenen Belege mit Grund. | – |
| `message` | `string` | Ja | Nein | Verständliche Fehlerbeschreibung auf Deutsch. | Beispiel `"Bitte prüfen Sie Steuerkategorie, Steuersatz und Nettobeträge."` |
| `request_id` | `string` | Ja | Nein | Vorgangs-ID zur Zuordnung einer Fehleranfrage. | Beispiel `"00000000000040008000000000000001"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-ExportHistory"></a>

### `ExportHistory`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `items` | Liste von [`ExportHistoryItem`](#modell-ExportHistoryItem) | Ja | Nein | Exportversuche des Unternehmens, neueste zuerst. | – |
| `next_cursor` | `integer` | Ja | Ja | Für ältere Einträge als cursor senden, sonst null. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-ExportHistoryItem"></a>

### `ExportHistoryItem`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `actor` | `string` | Ja | Nein | Pseudonyme Kennung von UI-Nutzer oder API-Schlüssel. | – |
| `count` | `integer` | Ja | Nein | Anzahl ausgewählter Belege. | Minimum `0.0` |
| `created_at` | `string` (`date-time`) | Ja | Nein | Zeitpunkt der Auswahl mit Zeitzonenversatz. | – |
| `id` | `integer` | Ja | Nein | Laufende Kennung des Exportversuchs. | – |
| `include_xml` | `boolean` | Ja | Nein | Separate XML-Dateien angefordert. | – |
| `period` | `string` | Ja | Nein | Gewählter Zeitraum. | Beispiel `"2026-03"` |
| `result` | `string` | Ja | Nein | Erstellung gelungen oder abgebrochen, unabhängig vom Empfang. | Erlaubt `"created"`, `"failed"` |
| `sha256` | `string` | Ja | Ja | SHA-256 des erstellten ZIP, bei Abbruch null. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-ExportIssue"></a>

### `ExportIssue`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `number` | `string` | Ja | Nein | Betroffene Belegnummer. | Beispiel `"RE-2026-000001"` |
| `reason` | `string` | Ja | Nein | Grund für den Abbruch. | Beispiel `"Die Archivierung läuft noch."` |

Weitere Felder sind nicht erlaubt.

<a id="modell-ExportSummary"></a>

### `ExportSummary`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `cancellation_count` | `integer` | Ja | Nein | Anzahl Vollstornos. | Minimum `0.0` |
| `created_at` | `string` (`date-time`) | Ja | Nein | Zeitpunkt der Auswahl mit Berliner Zeitzonenversatz. | – |
| `gross_cents` | `integer` | Ja | Nein | Brutto in Cent nach Stornos. | – |
| `interim` | `boolean` | Ja | Nein | Der Zeitraum läuft noch. | – |
| `invoice_count` | `integer` | Ja | Nein | Anzahl Rechnungen einschließlich Neuausstellungen. | Minimum `0.0` |
| `net_cents` | `integer` | Ja | Nein | Netto in Cent nach Stornos. | – |
| `period` | `string` | Ja | Nein | Kalendermonat, Quartal oder Jahr. | Muster `^[1-9][0-9]{3}(-(0[1-9]\|1[0-2]\|Q[1-4]))?$` · Beispiel `"2026-Q1"` |
| `tax_cents` | `integer` | Ja | Nein | Steuer in Cent nach Stornos. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-InvoiceLine"></a>

### `InvoiceLine`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `description` | [`Label`](#modell-Label) | Ja | Nein | Pflichtbezeichnung der abgerechneten Leistung, bis zu 160 Zeichen. | Beispiel `"Softwareentwicklung"` |
| `details` | [`LineDetails`](#modell-LineDetails) | Nein | Ja | Optionale Ergänzung zur Bezeichnung, bis zu 500 Zeichen und höchstens acht Eingabezeilen. | Beispiel `"Import von Bestandsdaten\nAbgleich mit dem Kundenportal"` |
| `discount_percent` | [`DiscountPercent`](#modell-DiscountPercent) | Nein | Ja | Optionaler Positionsrabatt von 0.01 bis 99.99 Prozent als Dezimaltext. Rabatt und verbleibender Nettobetrag müssen gerundet jeweils mindestens einen Cent betragen. | Beispiel `"10"`, `"2.5"` |
| `quantity` | `string` | Ja | Nein | Positive Dezimalmenge als Zeichenfolge mit höchstens vier Nachkommastellen und Punkt als Dezimaltrennzeichen. | Höchstlänge `11` · Muster im OpenAPI-Vertrag · Beispiel `"32"` |
| `tax_category` | [`TaxCategory`](#modell-TaxCategory) | Ja | Nein | Steuerkategorie der Position. Sie muss zum Ausstellerprofil passen. | Beispiel `"standard"` |
| `tax_rate` | [`TaxRate`](#modell-TaxRate) | Nein | Ja | Optionaler Steuersatz bei ausgewiesener Umsatzsteuer. Ohne Angabe gilt die Profilvorgabe. standard steht für 19 %, reduced für 7 %. Ein fester Satz ist als Dezimaltext von 0.01 bis 100 mit höchstens zwei Nachkommastellen anzugeben. | Beispiel `"reduced"`, `"5.5"`, `"7.8"` |
| `unit` | `string` | Ja | Nein | Stunden (HUR), Stück (C62), Tage (DAY), ganze Pauschalen (LS), Wochen (WEE), Monate (MON), Jahre (ANN), Kilometer (KMT) oder Minuten (MIN). | Erlaubt `"HUR"`, `"C62"`, `"DAY"`, `"LS"`, `"WEE"`, `"MON"`, `"ANN"`, `"KMT"`, `"MIN"` · Beispiel `"HUR"`, `"DAY"`, `"LS"`, `"MON"` |
| `unit_net_cents` | `integer` | Ja | Nein | Positiver Nettoeinzelpreis in ganzen Eurocent. Der Dienst berechnet die Positions- und Rechnungssummen. | Minimum `1.0` · Maximum `999999999.0` · Beispiel `10000` |

Weitere Felder sind nicht erlaubt.

<a id="modell-InvoicePage"></a>

### `InvoicePage`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `items` | Liste von [`InvoiceView`](#modell-InvoiceView) | Ja | Nein | Belege dieser Seite in absteigender Ausstellungsreihenfolge. | – |
| `next_cursor` | `integer` | Ja | Ja | Cursor für die nächste Seite. Ohne weiteren Eintrag ist der Wert null. | Beispiel `42` |

Weitere Felder sind nicht erlaubt.

<a id="modell-InvoiceRequest"></a>

### `InvoiceRequest`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `attachments` | Liste von [`Attachment`](#modell-Attachment) | Nein | Nein | Bis zu fünf Anlagen in Ausgabereihenfolge. Die Originaldateien sind mit passenden Kennungen im Multipart-Auftrag zu senden. | Max. Einträge `5` |
| `currency` | `string` | Ja | Nein | Währung der Rechnung als Code. Unterstützt wird EUR. | Festwert `"EUR"` · Beispiel `"EUR"` |
| `customer` | [`Customer`](#modell-Customer) | Ja | Nein | Name, Anschrift und Eigenschaft des Rechnungsempfängers. | – |
| `external_reference` | [`Label`](#modell-Label) | Nein | Ja | Optionale Referenz zur Zuordnung beim Client. Sie ersetzt keinen Idempotenzschlüssel. | Beispiel `"example-2026-11"` |
| `lines` | Liste von [`InvoiceLine`](#modell-InvoiceLine) | Ja | Nein | Eine bis 100 Rechnungspositionen in der gewünschten Reihenfolge. | Min. Einträge `1` · Max. Einträge `100` |
| `payment_terms_days` | `integer` | Nein | Ja | Optionale Zahlungsfrist in Kalendertagen ab Rechnungsdatum. Ohne Angabe gilt die Vorgabe des Ausstellers. | Minimum `0.0` · Maximum `365.0` · Beispiel `14` |
| `schema_version` | `string` | Ja | Nein | Version des Auftragsformats. | Festwert `"1"` · Beispiel `"1"` |
| `seller_contact` | [`Contact`](#modell-Contact) oder `string` | Nein | Ja | Ohne Angabe oder bei null gilt der Profilkontakt. Ein Objekt ersetzt ihn vollständig für diesen Beleg. Der Wert none blendet ihn aus. | Festwert `"none"` |
| `service_period` | [`ServicePeriod`](#modell-ServicePeriod) | Ja | Nein | Zeitraum der abgerechneten Leistung. Der Steuersatz ist unabhängig vom Zeitraum. | – |
| `template` | [`Template`](#modell-Template) | Nein | Nein | Optionale Auswahl von Vorlage und Akzent für diesen Beleg. Ohne Angabe gilt die Vorgabe des Ausstellers. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-InvoiceView"></a>

### `InvoiceView`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `attachments` | Liste von [`Attachment`](#modell-Attachment) | Nein | Nein | Metadaten der ausgegebenen Anlagen in ihrer Ausgabereihenfolge. HEIC und HEIF werden als JPEG ausgegeben. | – |
| `cancellation_id` | `string` (`uuid`) | Ja | Ja | ID des ausgestellten Stornobelegs, sofern ein solcher Bezug besteht. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `error` | `string` | Ja | Ja | Optionale Fehlerkennung zum Bearbeitungsstatus. | Beispiel `"archive_failed"` |
| `gross_cents` | `integer` | Ja | Nein | Bruttosumme in ganzen Eurocent. Beim Vollstorno ist der Betrag negativ. | Beispiel `380800` |
| `id` | `string` (`uuid`) | Ja | Nein | Eindeutige ID des Belegs im Unternehmenskonto. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `issue_date` | `string` (`date`) | Ja | Nein | Ausstellungsdatum des Belegs. | Beispiel `"2026-12-19"` |
| `net_cents` | `integer` | Ja | Nein | Nettosumme in ganzen Eurocent. Beim Vollstorno ist der Betrag negativ. | Beispiel `320000` |
| `number` | `string` | Ja | Nein | Für diesen Beleg vergebene Rechnungsnummer. | Beispiel `"RE-2026-000001"` |
| `original_id` | `string` (`uuid`) | Ja | Ja | ID des Originalbelegs, wenn dieser Beleg ein Vollstorno ist. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `reference` | `string` | Ja | Ja | Optionale externe Referenz aus dem Auftrag. | Beispiel `"example-2026-11"` |
| `replaces_invoice_id` | `string` (`uuid`) | Ja | Ja | ID des durch diese Neuausstellung ersetzten Originalbelegs, sofern angegeben. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `rules` | `string` | Ja | Nein | Kennung der verwendeten Vorlage, des Rechnungsformats und der Steuerregeln. | Beispiel `"classic-1:0000000000000000000000000000000000000000000000000000000000000000 / Factur-X 1.09.2 EN16931 / tax de-3"` |
| `sha256` | `string` | Ja | Ja | Gespeicherte SHA-256-Prüfsumme des Original-PDF als Hexadezimalwert, sofern vorhanden. | Beispiel `"0000000000000000000000000000000000000000000000000000000000000000"` |
| `status` | `string` | Ja | Nein | Bearbeitungsstatus des Belegs. Bei aktiver Archivierung folgt auf archive_pending die Freigabe als issued. | Beispiel `"issued"` |
| `tax_cents` | `integer` | Ja | Nein | Steuersumme in ganzen Eurocent. Beim Vollstorno ist der Betrag negativ oder null. | Beispiel `60800` |

Weitere Felder sind nicht erlaubt.

<a id="modell-IssueRequest"></a>

### `IssueRequest`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `attachments` | Liste von [`Attachment`](#modell-Attachment) | Nein | Nein | Bis zu fünf Anlagen in Ausgabereihenfolge. Die Originaldateien sind mit passenden Kennungen im Multipart-Auftrag zu senden. | Max. Einträge `5` |
| `currency` | `string` | Ja | Nein | Währung der Rechnung als Code. Unterstützt wird EUR. | Festwert `"EUR"` · Beispiel `"EUR"` |
| `customer` | [`Customer`](#modell-Customer) | Ja | Nein | Name, Anschrift und Eigenschaft des Rechnungsempfängers. | – |
| `email_to` | [`Mailbox`](#modell-Mailbox) | Nein | Ja | Optionale einzelne Empfängeradresse für den Versand des ausgestellten Originals. Erfordert zusätzlich invoice:send und gehört zum idempotenten Auftrag. | Beispiel `"ziel@example.org"` |
| `external_reference` | [`Label`](#modell-Label) | Nein | Ja | Optionale Referenz zur Zuordnung beim Client. Sie ersetzt keinen Idempotenzschlüssel. | Beispiel `"example-2026-11"` |
| `lines` | Liste von [`InvoiceLine`](#modell-InvoiceLine) | Ja | Nein | Eine bis 100 Rechnungspositionen in der gewünschten Reihenfolge. | Min. Einträge `1` · Max. Einträge `100` |
| `payment_terms_days` | `integer` | Nein | Ja | Optionale Zahlungsfrist in Kalendertagen ab Rechnungsdatum. Ohne Angabe gilt die Vorgabe des Ausstellers. | Minimum `0.0` · Maximum `365.0` · Beispiel `14` |
| `replaces_invoice_id` | `string` (`uuid`) | Nein | Ja | Optionale ID des zuvor vollständig stornierten Originalbelegs, den die neue Rechnung ersetzt. | Beispiel `"00000000-0000-4000-8000-000000000001"` |
| `schema_version` | `string` | Ja | Nein | Version des Auftragsformats. | Festwert `"1"` · Beispiel `"1"` |
| `seller_contact` | [`Contact`](#modell-Contact) oder `string` | Nein | Ja | Ohne Angabe oder bei null gilt der Profilkontakt. Ein Objekt ersetzt ihn vollständig für diesen Beleg. Der Wert none blendet ihn aus. | Festwert `"none"` |
| `service_period` | [`ServicePeriod`](#modell-ServicePeriod) | Ja | Nein | Zeitraum der abgerechneten Leistung. Der Steuersatz ist unabhängig vom Zeitraum. | – |
| `template` | [`Template`](#modell-Template) | Nein | Nein | Optionale Auswahl von Vorlage und Akzent für diesen Beleg. Ohne Angabe gilt die Vorgabe des Ausstellers. | – |

Weitere Felder sind nicht erlaubt.

<a id="modell-Issuer"></a>

### `Issuer`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `bank_name` | [`BankName`](#modell-BankName) | Nein | Ja | Optionaler Bankname zur IBAN im PDF. 1 bis 160 Zeichen nach Entfernen von Leerraum an den Rändern. | Beispiel `"Beispielbank"` |
| `bic` | [`BIC`](#modell-BIC) | Nein | Ja | Optionale BIC zur IBAN mit 8 oder 11 Zeichen. Ausgabe in Großbuchstaben in PDF und XML. | Beispiel `"TESTDEFFXXX"` |
| `city` | [`Label`](#modell-Label) | Ja | Nein | Ort der Anschrift. | Beispiel `"Berlin"` |
| `contact` | [`Contact`](#modell-Contact) | Nein | Ja | Optionaler Kontakt für Rückfragen, getrennt von Firmenname und Versandadresse. | – |
| `country` | `string` | Ja | Nein | Länderkürzel der Anschrift. Der Dienst unterstützt hier ausschließlich Deutschland. | Festwert `"DE"` · Beispiel `"DE"` |
| `default_tax_rate` | [`TaxRate`](#modell-TaxRate) | Nein | Ja | Vorgabe bei ausgewiesener Umsatzsteuer. standard steht für 19 %, reduced für 7 %. Feste Prozentsätze als Dezimaltext mit Punkt von 0.01 bis 100. Ohne Vorgabe gilt standard. | Beispiel `"standard"`, `"reduced"`, `"7.8"` |
| `default_template` | [`Template`](#modell-Template) | Nein | Ja | Vorgabe für Vorlage und Akzentfarbe neuer Rechnungen. Ohne Vorgabe gilt die klassische Vorlage. | – |
| `iban` | `string` | Nein | Ja | Optionale deutsche IBAN des Ausstellers ohne Leerzeichen. | Muster `^DE[0-9]{20}$` |
| `invoice_prefix` | `string` | Nein | Nein | Präfix der Rechnungsnummer, 1 bis 12 Zeichen. Beginnt mit A–Z, danach auch Ziffern und einzelne Bindestriche zwischen Zeichen. Ab der ersten Nummernvergabe dauerhaft gesperrt. | Mindestlänge `1` · Höchstlänge `12` · Standard `"RE"` · Muster `^[A-Z](?:[A-Z0-9]\|-(?=[A-Z0-9])){0,11}(?![\s\S])` · Beispiel `"RE"`, `"FG-RE"` |
| `name` | [`Label`](#modell-Label) | Ja | Nein | Name oder Firma des Beteiligten. | Beispiel `"Musterfirma GmbH"` |
| `payment_terms_days` | `integer` | Nein | Nein | Standardzahlungsziel des Ausstellers in Kalendertagen ab Rechnungsdatum. | Minimum `0.0` · Maximum `365.0` · Standard `14` · Beispiel `14` |
| `postal_code` | `string` | Ja | Nein | Fünfstellige deutsche Postleitzahl. | Muster `^[0-9]{5}$` · Beispiel `"10115"` |
| `street` | [`Label`](#modell-Label) | Ja | Nein | Straße und Hausnummer der Anschrift. | Beispiel `"Beispielweg 5"` |
| `tax_category` | [`TaxCategory`](#modell-TaxCategory) | Ja | Nein | Steuerliche Einordnung des Ausstellers. Sie muss zur Steuerkategorie der Positionen passen. | Beispiel `"standard"` |
| `tax_number` | `string` | Nein | Ja | Steuernummer des Finanzamts. Bei elf Ziffern das Landesformat mit Schrägstrichen verwenden. Keine persönliche Steuer-ID. | Muster `^[0-9][0-9/ ]{8,16}[0-9]$` · Beispiel `"22/123/45678"` |
| `vat_id` | `string` | Nein | Ja | Deutsche Umsatzsteuer-Identifikationsnummer. Ohne beide Kennungen sind nur Entwürfe und Vorschauen möglich. | Muster `^DE[0-9]{9}$` · Beispiel `"DE123456788"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-IssuerPatch"></a>

### `IssuerPatch`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `bank_name` | [`BankName`](#modell-BankName) | Nein | Ja | Bankname zur IBAN im PDF mit 1 bis 160 Zeichen nach Entfernen von Leerraum an den Rändern. null entfernt den Namen. | Beispiel `"Beispielbank"` |
| `bic` | [`BIC`](#modell-BIC) | Nein | Ja | BIC zur IBAN mit 8 oder 11 Zeichen. null entfernt die BIC. | Beispiel `"TESTDEFFXXX"` |
| `city` | `string` | Nein | Nein | Neuer Ort des Ausstellers. Nach Entfernen von Leerraum an den Rändern sind 1 bis 160 Zeichen erlaubt. | Mindestlänge `1` · Muster im OpenAPI-Vertrag · Beispiel `"Hamburg"` |
| `contact` | [`Contact`](#modell-Contact) | Nein | Ja | Profilkontakt vollständig ersetzen oder mit null entfernen. | – |
| `default_tax_rate` | [`TaxRate`](#modell-TaxRate) | Nein | Ja | Vorgabe für neue Positionen bei Regelbesteuerung. standard, reduced oder fester Prozentsatz als Dezimaltext. null entfernt die Vorgabe. | Beispiel `"7.8"` |
| `default_template` | [`Template`](#modell-Template) | Nein | Ja | Neue vollständige Gestaltungsvorgabe für Belege. null setzt die Vorgabe auf Klassisch mit Vorlagenfarben zurück. | – |
| `iban` | `string` | Nein | Ja | Neue deutsche IBAN ohne Leerzeichen oder null zum Entfernen. Die Prüfziffer wird geprüft. | Muster im OpenAPI-Vertrag |
| `invoice_prefix` | `string` | Nein | Nein | Neues Rechnungspräfix vor der ersten Nummernvergabe. Eine spätere Änderung ergibt HTTP 409. | Mindestlänge `1` · Höchstlänge `12` · Muster `^[A-Z](?:[A-Z0-9]\|-(?=[A-Z0-9])){0,11}(?![\s\S])` · Beispiel `"FG-RE"` |
| `name` | `string` | Nein | Nein | Neuer Name oder neue Firma des Ausstellers. Nach Entfernen von Leerraum an den Rändern sind 1 bis 160 Zeichen erlaubt. | Mindestlänge `1` · Muster im OpenAPI-Vertrag · Beispiel `"Beispielstudio GmbH"` |
| `payment_terms_days` | `integer` | Nein | Nein | Neues Standardzahlungsziel in Kalendertagen ab Rechnungsdatum. | Minimum `0.0` · Maximum `365.0` · Beispiel `14` |
| `postal_code` | `string` | Nein | Nein | Neue fünfstellige deutsche Postleitzahl des Ausstellers. | Muster im OpenAPI-Vertrag · Beispiel `"20095"` |
| `street` | `string` | Nein | Nein | Neue Straße und Hausnummer des Ausstellers. Nach Entfernen von Leerraum an den Rändern sind 1 bis 160 Zeichen erlaubt. | Mindestlänge `1` · Muster im OpenAPI-Vertrag · Beispiel `"Musterweg 1"` |
| `tax_category` | [`TaxCategory`](#modell-TaxCategory) | Nein | Nein | Neue steuerliche Einordnung des Ausstellers. | Beispiel `"standard"` |
| `tax_number` | `string` | Nein | Ja | Neue Steuernummer im Landesformat oder mit 10 bzw. 13 Ziffern. Ab der ersten Rechnung muss eine der beiden Steuerkennungen erhalten bleiben. | Muster im OpenAPI-Vertrag · Beispiel `"22/123/45678"` |
| `vat_id` | `string` | Nein | Ja | Neue deutsche USt-IdNr. oder null zum Entfernen. | Muster im OpenAPI-Vertrag · Beispiel `"DE123456788"` |

Vorgaben Min. Felder `1`

Weitere Felder sind nicht erlaubt.

<a id="modell-IssuerView"></a>

### `IssuerView`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `founding_mode` | `boolean` | Nein | Nein | Bei true fehlen beide Steuerkennungen. Die Ausstellung ist gesperrt. | Standard `false` · Beispiel `true` |
| `has_logo` | `boolean` | Ja | Nein | Zeigt an, ob für diese Profilfassung ein geprüfter Logo-Upload vorliegt. | Beispiel `false` |
| `invoice_prefix_locked` | `boolean` | Ja | Nein | Sobald eine Nummer vergeben wurde, bleibt das Präfix auch über den Jahreswechsel gesperrt. | Beispiel `false` |
| `profile` | [`Issuer`](#modell-Issuer) | Ja | Nein | Stammdaten der aktuellen Ausstellerfassung. | – |
| `version` | `integer` | Ja | Nein | Aktuelle Profilversion. Für Änderungen als X-Issuer-Version mitsenden. | Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-Label"></a>

### `Label`

Typ `string`

Vorgaben Mindestlänge `1` · Höchstlänge `160` · Muster im OpenAPI-Vertrag

<a id="modell-LineDetails"></a>

### `LineDetails`

Typ `string`

Vorgaben Mindestlänge `1` · Höchstlänge `500` · Muster im OpenAPI-Vertrag

<a id="modell-MailMode"></a>

### `MailMode`

Typ `string`

Vorgaben Erlaubt `"disabled"`, `"company"`, `"global"`

<a id="modell-Mailbox"></a>

### `Mailbox`

Typ `string`

Vorgaben Höchstlänge `254` · Muster im OpenAPI-Vertrag

<a id="modell-Registration"></a>

### `Registration`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `bank_name` | [`BankName`](#modell-BankName) | Nein | Ja | Optionaler Bankname zur IBAN im PDF. 1 bis 160 Zeichen nach Entfernen von Leerraum an den Rändern. | Beispiel `"Beispielbank"` |
| `bic` | [`BIC`](#modell-BIC) | Nein | Ja | Optionale BIC zur IBAN mit 8 oder 11 Zeichen. Ausgabe in Großbuchstaben in PDF und XML. | Beispiel `"TESTDEFFXXX"` |
| `city` | [`Label`](#modell-Label) | Ja | Nein | Ort der Anschrift. | Beispiel `"Berlin"` |
| `contact` | [`Contact`](#modell-Contact) | Nein | Ja | Optionaler Kontakt für Rückfragen, getrennt von Firmenname und Versandadresse. | – |
| `country` | `string` | Ja | Nein | Länderkürzel der Anschrift. Der Dienst unterstützt hier ausschließlich Deutschland. | Festwert `"DE"` · Beispiel `"DE"` |
| `default_tax_rate` | [`TaxRate`](#modell-TaxRate) | Nein | Ja | Vorgabe bei ausgewiesener Umsatzsteuer. standard steht für 19 %, reduced für 7 %. Feste Prozentsätze als Dezimaltext mit Punkt von 0.01 bis 100. Ohne Vorgabe gilt standard. | Beispiel `"standard"`, `"reduced"`, `"7.8"` |
| `default_template` | [`Template`](#modell-Template) | Nein | Ja | Vorgabe für Vorlage und Akzentfarbe neuer Rechnungen. Ohne Vorgabe gilt die klassische Vorlage. | – |
| `external_id` | `string` | Ja | Nein | Dauerhafte Kennung innerhalb dieser Plattform. Kleinbuchstaben, Ziffern, Bindestrich oder Unterstrich, zuerst Buchstabe oder Ziffer. | Muster `^[a-z0-9][a-z0-9_-]{0,63}$` · Beispiel `"firm_123"` |
| `iban` | `string` | Nein | Ja | Optionale deutsche IBAN des Ausstellers ohne Leerzeichen. | Muster `^DE[0-9]{20}$` |
| `invoice_prefix` | `string` | Nein | Nein | Präfix der Rechnungsnummer, 1 bis 12 Zeichen. Beginnt mit A–Z, danach auch Ziffern und einzelne Bindestriche zwischen Zeichen. Ab der ersten Nummernvergabe dauerhaft gesperrt. | Mindestlänge `1` · Höchstlänge `12` · Standard `"RE"` · Muster `^[A-Z](?:[A-Z0-9]\|-(?=[A-Z0-9])){0,11}(?![\s\S])` · Beispiel `"RE"`, `"FG-RE"` |
| `name` | [`Label`](#modell-Label) | Ja | Nein | Name oder Firma des Beteiligten. | Beispiel `"Musterfirma GmbH"` |
| `payment_terms_days` | `integer` | Nein | Nein | Standardzahlungsziel des Ausstellers in Kalendertagen ab Rechnungsdatum. | Minimum `0.0` · Maximum `365.0` · Standard `14` · Beispiel `14` |
| `postal_code` | `string` | Ja | Nein | Fünfstellige deutsche Postleitzahl. | Muster `^[0-9]{5}$` · Beispiel `"10115"` |
| `street` | [`Label`](#modell-Label) | Ja | Nein | Straße und Hausnummer der Anschrift. | Beispiel `"Beispielweg 5"` |
| `tax_category` | [`TaxCategory`](#modell-TaxCategory) | Ja | Nein | Steuerliche Einordnung des Ausstellers. Sie muss zur Steuerkategorie der Positionen passen. | Beispiel `"standard"` |
| `tax_number` | `string` | Nein | Ja | Steuernummer des Finanzamts. Bei elf Ziffern das Landesformat mit Schrägstrichen verwenden. Keine persönliche Steuer-ID. | Muster `^[0-9][0-9/ ]{8,16}[0-9]$` · Beispiel `"22/123/45678"` |
| `vat_id` | `string` | Nein | Ja | Deutsche Umsatzsteuer-Identifikationsnummer. Ohne beide Kennungen sind nur Entwürfe und Vorschauen möglich. | Muster `^DE[0-9]{9}$` · Beispiel `"DE123456788"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-SMTPChange"></a>

### `SMTPChange`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `mode` | [`MailMode`](#modell-MailMode) | Ja | Nein | Versandart des Unternehmenskontos. company verwendet einen eigenen Server, global die Betreiberkonfiguration, disabled schaltet den Versand aus. | Beispiel `"company"` |
| `password` | `string` (`password`) | Nein | Ja | SMTP-Passwort für den eigenen Zugang. Beim unveränderten Zugang weglassen, um das gespeicherte Passwort beizubehalten. | Mindestlänge `1` · Höchstlänge `1024` · Nur Eingabe |
| `server` | [`SMTPServer`](#modell-SMTPServer) | Nein | Ja | Eigene SMTP-Serverdaten. Nur für die Versandart company angeben. | – |
| `version` | `integer` | Ja | Nein | Zuletzt gelesene Version der Versandeinstellungen für die Prüfung auf gleichzeitige Änderungen. | Minimum `1.0` · Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-SMTPServer"></a>

### `SMTPServer`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `host` | `string` | Ja | Nein | Öffentlicher DNS-Name des SMTP-Servers. | Höchstlänge `253` · Muster im OpenAPI-Vertrag · Beispiel `"smtp.example.org"` |
| `port` | `integer` | Ja | Nein | SMTP-Port. Port 465 benötigt direktes TLS, Port 587 benötigt STARTTLS. | Erlaubt `465`, `587` · Beispiel `587` |
| `security` | `string` | Ja | Nein | Verbindungsschutz für den gewählten SMTP-Port. | Erlaubt `"tls"`, `"starttls"` · Beispiel `"starttls"` |
| `sender` | [`Mailbox`](#modell-Mailbox) | Ja | Nein | Absenderadresse der versandten Rechnungsnachricht. | Beispiel `"rechnung@example.org"` |
| `sender_name` | `string` | Ja | Nein | Anzeigename des Absenders in der Rechnungsnachricht. | Mindestlänge `1` · Höchstlänge `120` · Muster `^[^\x00-\x1f\x7f-\x9f\u2028\u2029]+$` · Beispiel `"Musterfirma GmbH"` |
| `username` | `string` | Ja | Nein | SMTP-Benutzername aus druckbaren ASCII-Zeichen ohne Leerzeichen. | Muster `^[!-~]{1,254}$` · Beispiel `"rechnung@example.org"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-SMTPView"></a>

### `SMTPView`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `global_available` | `boolean` | Ja | Nein | Zeigt an, ob eine formal gültige globale SMTP-Konfiguration vorliegt. | Beispiel `false` |
| `mode` | [`MailMode`](#modell-MailMode) | Ja | Nein | Aktuell gewählte Versandart des Unternehmenskontos. | Beispiel `"disabled"` |
| `password_set` | `boolean` | Ja | Nein | Zeigt an, ob ein eigenes SMTP-Passwort gespeichert ist. | Beispiel `false` |
| `server` | [`SMTPServer`](#modell-SMTPServer) | Ja | Ja | Gespeicherte eigene SMTP-Serverdaten, sofern vorhanden. | – |
| `version` | `integer` | Ja | Nein | Aktuelle Version der Versandeinstellungen. | Beispiel `1` |

Weitere Felder sind nicht erlaubt.

<a id="modell-SendRequest"></a>

### `SendRequest`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `recipient` | [`Mailbox`](#modell-Mailbox) | Ja | Nein | Einzelne Empfängeradresse für den Versand des Originals. | Beispiel `"ziel@example.org"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-ServicePeriod"></a>

### `ServicePeriod`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `end` | `string` (`date`) | Ja | Nein | Letzter Tag des Leistungszeitraums im Format JJJJ-MM-TT. Darf nicht vor dem Beginn liegen. | Beispiel `"2026-11-30"` |
| `start` | `string` (`date`) | Ja | Nein | Erster Tag des Leistungszeitraums im Format JJJJ-MM-TT. | Beispiel `"2026-11-01"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-TaxCategory"></a>

### `TaxCategory`

Typ `string`

Vorgaben Erlaubt `"standard"`, `"small_business"`

<a id="modell-TaxRate"></a>

### `TaxRate`

Typ `string`

Vorgaben Muster im OpenAPI-Vertrag

<a id="modell-Template"></a>

### `Template`

| Feld | Typ | Pflicht | Null | Beschreibung | Vorgaben |
| --- | --- | --- | --- | --- | --- |
| `accent` | [`Accent`](#modell-Accent) | Nein | Ja | Optionale Akzentfarbe als #RRGGBB oder als Farbname teal, navy oder berry. Ohne Angabe gelten die Vorlagenfarben. | Beispiel `"#203C68"` |
| `id` | `string` | Nein | Nein | Standardvorlage für die Darstellung der Rechnung. | Standard `"classic"` · Erlaubt `"classic"`, `"modern"`, `"minimal"`, `"plain"` · Beispiel `"modern"` |

Weitere Felder sind nicht erlaubt.

<a id="modell-Version"></a>

### `Version`

Typ `integer`

Vorgaben Minimum `1.0` · Maximum `2147483647.0`
