# PDF- und Bildanlagen zu einer Rechnung

Eine Rechnung über eine Reise kann einen Hotelbeleg und ein Foto des
Fahrscheins enthalten. Alle Anlagen erscheinen in Vorschau und Rechnung als
sichtbare Seiten. Die ausgegebenen Dateien stehen zusätzlich im ZUGFeRD-XML
zum Einzelabruf bereit.

## Darstellung und Dateiinhalte

| Eingabe | Datei im XML und beim Download |
| --- | --- |
| PDF | Originalbytes der statischen PDF-Datei |
| JPG, JPEG, PNG | Standardmäßig exakt die hochgeladenen Bytes einschließlich Bildmetadaten |
| JPG, JPEG, PNG mit `strip_metadata: true` | Neu kodiertes Bild ohne EXIF und andere Bildmetadaten. JPEG wird verlustbehaftet neu kodiert. |
| HEIC, HEIF | Immer ein ausgerichtetes JPEG mit der Endung `.jpg` ohne Quellmetadaten. Die HEIC- oder HEIF-Datei wird nicht in den Beleg übernommen und nicht zum Download angeboten. |

**Die einzige eingebettete Datei im Rechnungs-PDF ist `factur-x.xml`.**
Bei HEIC und HEIF versucht der Dienst die JPEG-Kodierung mit den
Qualitätsstufen 95, 90 und 85. Falls nötig, verkleinert er die Auflösung und
versucht diese Stufen erneut. Überschreitet die gesamte Gruppe nach der
Konvertierung das eingestellte Limit, wird sie abgewiesen.

Die Anlagendateien stehen je einmal als Base64 in BT-125 des XML. Es gibt
keine zusätzlichen PDF-Dateianhänge. Die [FeRD-FAQ zu rechnungsbegründenden
Unterlagen](https://www.ferd-net.de/standards/zugferd-faq) beschreibt die
Einbettung im XML für EN 16931 und die optionale zusätzliche PDF-Einbettung.

Das Anlagenverzeichnis nennt die Dateien in Ausgabereihenfolge. Jede PDF-Quellseite
und jedes Bild erhält eine eigene Seite. Schmalere Ränder auf den Anlagenseiten
lassen mehr Platz für den Inhalt. Die gesamte Quellseite wird unter der
Überschrift ohne Beschnitt und mit unverändertem Seitenverhältnis eingepasst.
Das Seitenbild hat höchstens 1.800 Pixel an der längsten Kante. PDF-Seiten
werden mit höchstens 150 dpi gerendert. Die sichtbaren Seiten übernehmen keine
interaktiven Elemente.

Bei HEIC und HEIF zählt nur die Drehung oder Spiegelung, die dem Hauptbild
zugeordnet ist. Fehlt diese, richtet der Dienst das Bild nach seiner
EXIF-Angabe aus. Eingebettete ICC-Farbprofile werden für die sichtbaren
Seiten und für neu kodierte Anlagen in den sRGB-Farbraum umgerechnet.
Kann der Dienst ein erkanntes Profil nicht verarbeiten, weist er die Anlage
ab. Bei 16-Bit-PNGs wird die Transparenz vor der Reduktion der Farbtiefe
bestimmt. Auf der Rechnungsseite erscheinen transparente Bereiche weiß.
Die PNG-Datei selbst behält ihre Transparenz auch bei Metadatenentfernung.

Bildmetadaten können GPS-Standorte enthalten. Vor der Freigabe prüfen, welche
Dateien und Metadaten der Empfänger erhalten soll. Bei unveränderten Dateien
können auch unsichtbare Inhalte enthalten sein. Eine optische Abdeckung
entfernt vertrauliche Daten aus einer PDF-Datei unter Umständen nicht.

Die Rechnung selbst muss die Leistung nachvollziehbar beschreiben, etwa
„Reisekosten zum Vor-Ort-Termin in Berlin am 12.11.2026, Einzelbelege siehe
Anlage 1“. Die strukturierten Rechnungsfelder müssen die umsatzsteuerlichen
Pflichtangaben enthalten. Die Anlage ergänzt diese Angaben. Siehe
[BMF, FAQ zur E-Rechnung, Frage 7a](https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html).

## Bedienung

Unter **Neue Rechnung** PDF- und Bilddateien auswählen oder in die Ablagefläche
ziehen. Für jede Anlage sind eine Beschreibung, Verschieben nach oben oder
unten und Entfernen möglich. Bei JPG, JPEG und PNG kann **Bildmetadaten
entfernen** ausgewählt werden. Die Oberfläche weist auf mögliche GPS-Daten und
die automatische HEIC- und HEIF-Konvertierung hin.

Auch im JSON-Modus werden Dateien über die Dateiauswahl verwaltet. Das
JSON-Eingabefeld enthält deshalb kein `attachments`. Das Formular lässt sich
wechseln, ohne Dateien erneut auszuwählen. Eine geänderte Auswahl, Reihenfolge,
Beschreibung oder Metadatenoption erfordert eine neue Vorschau. Nach dem
Neuladen müssen ungespeicherte Dateien neu gewählt werden.
Ausdrücklich [gespeicherte Entwürfe](vertraege.md#entwürfe-verwalten)
enthalten die geprüften Anlagen einschließlich Reihenfolge und Beschreibung.
HEIC- und HEIF-Dateien werden bereits beim Speichern konvertiert. Gewählte
Metadatenentfernung erfolgt vor dem Speichern. Bei unklarem Ausstellungsstatus
zuerst den Auftrag prüfen.

Für den Einzelabruf in der Belegansicht **Anlage herunterladen** wählen.
Bei HEIC und HEIF wird die ausgegebene JPG-Datei geladen.

## API

Ohne Anlagen genügt JSON. Mit Anlagen erwarten
`POST /v1/invoices/preview` und `POST /v1/invoices` ein
`multipart/form-data` mit einem UTF-8-Feld `invoice` für das vollständige
Rechnungs-JSON und je ID einem Dateifeld. MIME-Typen sind `application/pdf`
für PDF, `image/jpeg` für JPG und JPEG, `image/png` für PNG,
`image/heic` für HEIC und `image/heif` für HEIF. Immer Originalnamen und
Originalbytes hochladen, auch bei einer Wiederholung. Die Konvertierung
übernimmt der Dienst.

In [examples/invoice.json](../examples/invoice.json) dieses Feld auf oberster
Ebene ergänzen und als `reise.json` speichern.

```json
{
  "attachments": [
    {
      "id": "hotel",
      "filename": "Hotel.pdf",
      "description": "Übernachtung in Berlin"
    },
    {
      "id": "bahn",
      "filename": "Bahn.jpg",
      "description": "Fahrschein",
      "strip_metadata": true
    },
    {
      "id": "foto",
      "filename": "Beleg.heic"
    }
  ]
}
```

Die Reihenfolge im JSON bestimmt die Anlagennummern. IDs sind eindeutig,
bestehen aus 1 bis 40 ASCII-Buchstaben, Ziffern, Bindestrichen oder Unterstrichen
und dürfen nicht `invoice` lauten. Dateinamen haben höchstens 120 Zeichen,
dürfen keine Pfade enthalten und müssen auch nach Konvertierung ohne Beachtung
der Groß- und Kleinschreibung eindeutig sein. Die Oberfläche prüft das bereits
bei der Auswahl mit denselben Unicode-Regeln wie die API. So kollidiert
`Straße.heic` nach der Konvertierung mit `Strasse.jpg`.
Der übermittelte Dateiname muss exakt zu `filename` passen. Beschreibungen sind optional und dürfen höchstens
160 Zeichen haben. `strip_metadata` ist für Bilder optional und standardmäßig
`false`. Bei HEIC und HEIF ist die Entfernung der Quellmetadaten immer aktiv.
Zusätzliche, fehlende und doppelte Felder sind unzulässig.

Die Beispiele verwenden eine geschützte curl-Konfigurationsdatei
`$AUTH` mit dem Header `X-API-Key`. Die Zielpfade müssen frei und privat sein.

```sh
umask 077
curl --fail --config "$AUTH" --dump-header vorschau.headers --output vorschau.pdf \
  -F 'invoice=<reise.json;type=application/json' \
  -F 'hotel=@Hotel.pdf;type=application/pdf' \
  -F 'bahn=@Bahn.jpg;type=image/jpeg' \
  -F 'foto=@Beleg.heic;type=image/heic' \
  "$INVOICE_URL/v1/invoices/preview"
```

Alle Seiten prüfen. Für die bestätigte Ausstellung den Wert von
`X-Preview-Fingerprint` aus der Antwort als `FINGERPRINT` und eine neue,
vorab gesicherte Idempotenzkennung als `KEY` verwenden. Bei einer Wiederholung
denselben Schlüssel, Fingerabdruck, JSON-Inhalt und dieselben Originaldateien
verwenden.

```sh
curl --fail --config "$AUTH" \
  -H "X-Preview-Fingerprint: $FINGERPRINT" -H "Idempotency-Key: $KEY" \
  -F 'invoice=<reise.json;type=application/json' \
  -F 'hotel=@Hotel.pdf;type=application/pdf' \
  -F 'bahn=@Bahn.jpg;type=image/jpeg' \
  -F 'foto=@Beleg.heic;type=image/heic' \
  "$INVOICE_URL/v1/invoices"
```

Die Antwort und die Belegliste enthalten die Anlagenmetadaten. Bei HTTP 202
den Status über `Location` bis zur Freigabe verfolgen. Mit `invoice:read`
und der Beleg-ID des eigenen Unternehmens ist ab `issued` der Abruf möglich.

```sh
curl --fail --config "$AUTH" --output abgerufenes-hotel.pdf \
  "$INVOICE_URL/v1/invoices/$INVOICE_ID/attachments/hotel"
cmp Hotel.pdf abgerufenes-hotel.pdf
curl --fail --config "$AUTH" --output abgerufenes-beleg.jpg \
  "$INVOICE_URL/v1/invoices/$INVOICE_ID/attachments/foto"
```

## CLI

```sh
invoices preview reise.json --attachment hotel=Hotel.pdf \
  --attachment bahn=Bahn.jpg --attachment foto=Beleg.heic --output entwurf.pdf
```

Erst nach Prüfung und Freigabe ausstellen.

```sh
invoices issue reise.json --attachment hotel=Hotel.pdf \
  --attachment bahn=Bahn.jpg --attachment foto=Beleg.heic \
  --fingerprint "$FINGERPRINT" --idempotency-key "$KEY" --confirm
```

`--attachment ID=PFAD` ist wiederholbar. Ohne `attachments` im JSON erzeugt
die CLI die Metadaten in Argumentreihenfolge aus Kennungen und Dateinamen.
Bei expliziten Metadaten müssen IDs und Originalnamen zu den Dateien passen.
Die JSON-Reihenfolge gilt auch bei abweichender Argumentreihenfolge.

## Prüfungen und Grenzen

- Bis zu fünf Dateien und insgesamt 20 Seiten. Standardmäßig sind zusammen
  **10 MiB** vor und nach der Konvertierung möglich, jeweils vor Base64-Kodierung.
  Die Umgebungsvariable `MAX_ATTACHMENT_MIB` erlaubt ganze Werte von 5 bis 20.
  Die Oberfläche zeigt das aktuelle Limit an. Dienst und CLI nach Änderungen
  mit demselben Wert neu starten. Vor einer Absenkung größere Entwürfe sichern
  oder bearbeiten. Der Abruf bereits ausgestellter Originale bleibt unabhängig
  vom aktuellen Uploadlimit.
- Das JSON bleibt auf 256 KiB begrenzt. Für den Multipart-Rahmen stehen
  zusätzlich 32 KiB zur Verfügung. Am Reverse Proxy für Entwürfe, Vorschau und
  Ausstellung mindestens 1 MiB zusätzlich zur Anlagengrenze zulassen.
  Das fertige Rechnungs-PDF darf bei 10 MiB Anlagen höchstens 22 MiB groß
  sein. Die Grenze entspricht dem doppelten Anlagenlimit plus 2 MiB.
  Datenbankpakete, temporären Speicher und E-Mail-Nachrichten einschließlich
  Transportkodierung berücksichtigen.
- Pro Bild gelten höchstens 50 Millionen Pixel und 16.384 Pixel je Kante.
  Animationen und Bildserien werden abgewiesen. AVIF wird nicht unterstützt.
- Nur statische, unverschlüsselte PDFs verwenden. Die Strukturprüfung weist
  unter anderem Formulare, Annotationen einschließlich Links, aktive Aktionen
  und eingebettete Dateien zurück. Strukturangaben zu Überschriften,
  Zeilen- und Spaltenspannen einer getaggten Tabelle sind zulässig.
  Bei einer Ablehnung zeigt die Oberfläche die betroffene Anlagennummer
  und, soweit erkannt, den Grund. Ein lokaler Unterprozess prüft mit pypdf und
  rendert mit PDFium. Laufzeit und Rastergröße sind begrenzt.
  Betriebssystemlimits sind plattformabhängig. Das ist keine Garantie für
  Schadsoftwarefreiheit. Den Dienst mit minimalen Rechten und begrenzten
  Ressourcen betreiben.
- Vorschauen bleiben flüchtig. Der Fingerabdruck bindet auch die hochgeladenen
  Quellbytes und die vorbereiteten Dateien. Die Idempotenzprüfung berücksichtigt
  die Quellbytes. Eine ausgetauschte Datei macht die alte Freigabe ungültig.
  Bei ungültigen Anlagen wird keine Nummer verbraucht. Die Ausgabe wird geprüft.
- Der Dienst erzeugt pro Anlage eine BG-24 unter
  `ApplicableHeaderTradeAgreement/AdditionalReferencedDocument` mit
  `TypeCode` 916, `IssuerAssignedID` (BT-122), optional `Name` (BT-123) und
  `AttachmentBinaryObject` (BT-125) mit `filename` und dem MIME-Typ der
  ausgegebenen Datei. Das in `factur-x` 7.10 enthaltene Schematron zählt für
  CII-SR-475 und CII-SR-476 über alle Anlagen. Bei genau diesen beiden alten
  Prüfausdrücken wird die Kardinalität pro Anlage nach der [Korrektur in
  EN-16931-Prüfregeln 1.3.17](https://github.com/ConnectingEurope/eInvoicing-EN16931/issues/508)
  nachgeprüft. Ältere Fremdvalidatoren können bei mehreren Anlagen warnen.
  XSD, übrige Schematron-Regeln, Hybridprüfung und PDF/A-3b-Prüfung bleiben aktiv.
- Die Datenbank hält im Rechnungsdatenstand nur Metadaten zu den Anlagen.
  Das unveränderliche Rechnungs-PDF enthält das vollständige XML. Der
  Einzelabruf prüft Unternehmenszuordnung, Freigabe und PDF-Prüfsumme und
  dekodiert die Datei daraus. Es gibt keinen separaten Anlagenspeicher.
  Bei deaktiviertem Archiv sichert der Client das vollständige Rechnungs-PDF.
  Ein Vollstorno verweist auf das Original. Seine Anlagen bleiben dort
  abrufbar und werden nicht erneut in den Stornobeleg übernommen.
