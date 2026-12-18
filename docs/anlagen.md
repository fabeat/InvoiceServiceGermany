# PDF-Anlagen zu einer Rechnung

Eine Rechnung über eine Reise kann die Fahrkarten und den Hotelbeleg enthalten.
Wer das Rechnungs-PDF öffnet oder druckt, sieht alle Seiten. Buchhaltungssoftware
kann die hochgeladenen Dateien bytegenau aus der E-Rechnung übernehmen.

## Entscheidung für zwei Darstellungen

| Wo | Inhalt | Zweck |
| --- | --- | --- |
| Sichtbare Rechnungsseiten | Anlagenverzeichnis und je Quellseite ein proportional eingepasstes Bild auf einer eigenen Seite | Lesen, Prüfen und Drucken mit durchgehender Seitennummerierung |
| ZUGFeRD-XML | Je Anlage einmal das vollständige Original als Base64 in BT-125 | Automatische Verarbeitung und unveränderter Einzelabruf |

**Die einzige eingebettete Datei im Rechnungs-PDF ist `factur-x.xml`.**
`Reisekosten.pdf` wird weder als weiterer PDF-Dateianhang eingebettet noch
separat per E-Mail verschickt. Diese dritte Kopie würde die Datei vergrößern
und eine weitere Zuordnung erfordern. Die [FeRD-FAQ zu rechnungsbegründenden
Unterlagen](https://www.ferd-net.de/standards/zugferd-faq) beschreibt die
Einbettung im XML für EN 16931 und die optionale zusätzliche PDF-Einbettung.

Die sichtbare Darstellung ist eine Rastergrafik mit höchstens 150 dpi und
1.800 Pixeln an der längsten Seite. Textsuche, Vektoren und Metadaten der
Quelldatei bleiben im Original erhalten. Die Seitenbilder übernehmen keine
interaktiven Elemente. Wer die Originale bekommt, erhält auch darin enthaltene
Metadaten und gegebenenfalls unsichtbare Inhalte. Vor der Freigabe prüfen, ob
alle Informationen für den Empfänger bestimmt sind. Eine optische Abdeckung
allein entfernt vertrauliche Daten aus einer PDF-Datei unter Umständen nicht.

Die Rechnung selbst muss die Leistung nachvollziehbar beschreiben. Für die
Position eignet sich etwa „Reisekosten zum Vor-Ort-Termin in Berlin am
12.11.2026, Einzelbelege siehe Anlage 1“. Die strukturierten Rechnungsfelder
müssen die umsatzsteuerlichen Pflichtangaben enthalten. Die Anlage ergänzt
diese Angaben. Siehe [BMF, FAQ zur E-Rechnung, Frage 7a](https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html).

## Bedienung

Unter **Neue Rechnung** PDFs auswählen oder in die Ablagefläche ziehen.
Jede Anlage hat eine optionale Beschreibung. Auch im JSON-Modus werden die
Dateien über die PDF-Auswahl verwaltet. Das JSON-Eingabefeld der Oberfläche
enthält deshalb kein `attachments`. Das Formular lässt sich wechseln, ohne
die Dateien erneut auszuwählen. Eine geänderte Auswahl oder Beschreibung
erfordert eine neue Vorschau. Nach dem Neuladen müssen Dateien neu gewählt
werden. Bei einem unklaren Ausstellungsstatus zuerst den Auftrag prüfen.

Für den Einzelabruf in der Belegansicht **Original herunterladen** wählen.
Ein üblicher PDF-Betrachter zeigt in seiner Dateiliste nur die XML-Datei.

## API

Ohne Anlagen bleiben die JSON-Aufrufe unverändert. Mit Anlagen erwarten
`POST /v1/invoices/preview` und `POST /v1/invoices` ein
`multipart/form-data` mit einem UTF-8-Feld `invoice` für das vollständige
Rechnungs-JSON und je ID einem Dateifeld mit `Content-Type: application/pdf`.
In [examples/invoice.json](../examples/invoice.json) dieses Feld auf oberster
Ebene ergänzen und als `reise.json` speichern.

```json
{
  "attachments": [
    {
      "id": "reise",
      "filename": "Reisekosten.pdf",
      "description": "Bahnfahrt und Übernachtung in Berlin"
    }
  ]
}
```

Die Reihenfolge im JSON bestimmt die Anlagennummern. IDs sind eindeutig,
bestehen aus 1 bis 40 ASCII-Buchstaben, Ziffern, Bindestrichen oder Unterstrichen
und dürfen nicht `invoice` lauten. Dateinamen mit Endung `.pdf` haben höchstens
120 Zeichen und dürfen weder Pfade enthalten noch sich allein durch Groß- und
Kleinschreibung unterscheiden. Der übermittelte Dateiname muss exakt passen.
Beschreibungen können entfallen oder bis zu 160 Zeichen haben. Zusätzliche,
fehlende und doppelte Felder sind unzulässig.

Die folgenden Beispiele verwenden eine geschützte curl-Konfigurationsdatei
`$AUTH` mit dem Header `X-API-Key`. Die Zielpfade müssen frei und privat sein.

```sh
umask 077
curl --fail --config "$AUTH" --dump-header vorschau.headers --output vorschau.pdf \
  -F 'invoice=<reise.json;type=application/json' \
  -F 'reise=@Reisekosten.pdf;type=application/pdf' \
  "$INVOICE_URL/v1/invoices/preview"
```

Alle Seiten prüfen. Für die bestätigte Ausstellung den Wert von
`X-Preview-Fingerprint` aus der Antwort als `FINGERPRINT` und eine neue,
vorab gesicherte Idempotenzkennung als `KEY` verwenden. Bei einer Wiederholung
denselben Schlüssel, Fingerabdruck, JSON-Inhalt und dieselben Dateien verwenden.

```sh
curl --fail --config "$AUTH" \
  -H "X-Preview-Fingerprint: $FINGERPRINT" -H "Idempotency-Key: $KEY" \
  -F 'invoice=<reise.json;type=application/json' \
  -F 'reise=@Reisekosten.pdf;type=application/pdf' \
  "$INVOICE_URL/v1/invoices"
```

Die Antwort und die Belegliste enthalten die Anlagenmetadaten. Bei HTTP 202
den Status über `Location` bis zur Freigabe verfolgen. Mit `invoice:read`
und der Beleg-ID des eigenen Unternehmens ist ab `issued` der Abruf möglich.

```sh
curl --fail --config "$AUTH" --output abgerufene-anlage.pdf \
  "$INVOICE_URL/v1/invoices/$INVOICE_ID/attachments/reise"
cmp Reisekosten.pdf abgerufene-anlage.pdf
```

## CLI

```sh
invoices preview reise.json --attachment reise=Reisekosten.pdf --output entwurf.pdf
```

Erst nach Prüfung und Freigabe ausstellen.

```sh
invoices issue reise.json --attachment reise=Reisekosten.pdf \
  --fingerprint "$FINGERPRINT" --idempotency-key "$KEY" --confirm
```

`--attachment ID=PFAD` ist wiederholbar. Ohne `attachments` im JSON erzeugt
die CLI die Metadaten in Argumentreihenfolge aus Kennungen und Dateinamen.
Bei expliziten Metadaten müssen IDs und Namen zu den Dateien passen.

## Prüfungen und Grenzen

- Bis zu fünf PDFs, zusammen höchstens 5 MiB und 20 Seiten. Das JSON bleibt
  auf 256 KiB begrenzt. Für den Multipart-Rahmen stehen zusätzlich 32 KiB zur
  Verfügung. Am Reverse Proxy mindestens 6 MiB für die beiden Upload-Wege
  zulassen. Das fertige Rechnungs-PDF mit Anlagen darf höchstens 12 MiB haben.
  Größen von Datenbankpaketen, temporärem Speicher und E-Mail-Nachrichten
  einschließlich Transportkodierung bei der Einrichtung berücksichtigen.
- Nur statische, unverschlüsselte PDFs verwenden. Die Strukturprüfung weist
  unter anderem Formulare, Annotationen einschließlich Links, aktive Aktionen
  und eingebettete Dateien zurück. Auch formal lesbare PDFs können deshalb
  ungeeignet sein. Ein lokaler Unterprozess prüft mit pypdf und rendert
  mit PDFium. Laufzeit und Rastergröße sind begrenzt. Zusätzliche
  Betriebssystemlimits sind plattformabhängig. Das ist keine Garantie für
  Schadsoftwarefreiheit. Den Dienst mit minimalen Rechten und begrenzten
  Ressourcen betreiben.
- Vorschauen bleiben flüchtig. Temporäre Rasterdaten werden nach Verarbeitung
  verworfen. Die Freigabe und der Idempotenznachweis berücksichtigen die
  SHA-256-Werte der Originale in Reihenfolge. Eine ausgetauschte Datei macht
  die alte Freigabe ungültig. Bei ungültigen Anlagen wird keine Nummer verbraucht.
- Der Dienst erzeugt pro Anlage eine BG-24 unter
  `ApplicableHeaderTradeAgreement/AdditionalReferencedDocument` mit
  `TypeCode` 916, `IssuerAssignedID` (BT-122), optional `Name` (BT-123) und
  `AttachmentBinaryObject` (BT-125) mit `filename` und `mimeCode="application/pdf"`.
  Das in `factur-x` 7.10 enthaltene Schematron zählt für CII-SR-475 und
  CII-SR-476 über alle Anlagen. Bei genau diesen beiden alten Prüfausdrücken
  wird die Kardinalität pro Anlage nach der [Korrektur in EN-16931-Prüfregeln
  1.3.17](https://github.com/ConnectingEurope/eInvoicing-EN16931/issues/508)
  nachgeprüft. Ältere Fremdvalidatoren können bei mehreren Anlagen warnen.
  XSD, übrige Schematron-Regeln, Hybridprüfung und PDF/A-3b-Prüfung bleiben aktiv.
- Die Datenbank hält im Rechnungsdatenstand nur Metadaten zu den Anlagen.
  Das unveränderliche Rechnungs-PDF enthält das vollständige XML. Der
  Einzelabruf prüft Unternehmenszuordnung, Freigabe und PDF-Prüfsumme und
  dekodiert die Datei daraus. Es gibt keinen separaten Anlagenspeicher.
  Bei deaktiviertem Archiv sichert der Client das vollständige Rechnungs-PDF.
  Ein Vollstorno verweist auf das Original. Seine Anlagen bleiben dort abrufbar
  und werden nicht erneut in den Stornobeleg übernommen.
