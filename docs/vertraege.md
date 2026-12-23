# Schnittstellen der ersten Version

Die [generierte API-Referenz](api.md#übersicht) beschreibt Endpunkte, Rechte,
Header, Beispiele und Modelle. Der [OpenAPI-Vertrag](../schemas/openapi.v1.json)
und die JSON-Schemas unter [schemas](../schemas/) sind maschinenlesbar.
Die folgenden Hinweise erklären die Übergaben und den fachlichen Ablauf.

[CLI und LLM-Skill](cli.md) verwenden dieselbe REST-API und dieselben Rechte.
Die CLI verlangt für die Ausstellung eine bestätigte Vorschau und übergibt den
Fingerabdruck mit `X-Preview-Fingerprint`.

## Zahlungsdaten des Ausstellers

Das [Beispielprofil mit Bankverbindung](../examples/issuer-payment.json)
zeigt die optionalen Angaben. Sie gelten für genau ein Unternehmen.
Bei `PATCH /v1/issuer` oder `PATCH /v1/issuers/{external_id}` bleiben
ausgelassene Felder erhalten. Die Version des Profils steht im Header
`X-Issuer-Version`. Das Zahlungsziel `payment_terms_days` lässt sich
unabhängig von der Bankverbindung festlegen.

Eine deutsche `iban` kann allein stehen. `bic` und `bank_name` sind
unabhängig voneinander optional und setzen eine IBAN im gespeicherten
Profil voraus. Der Dienst prüft die IBAN-Prüfziffer und das Format der
[BIC](https://www.swift.com/standards/data-standards/bic-business-identifier-code).
Er fragt kein Bankenverzeichnis ab. Die BIC wird in Großbuchstaben
gespeichert. Im ZUGFeRD-XML steht die IBAN in BT-84 und die BIC in BT-86.
Das verwendete EN-16931-Profil hat kein Feld für den Banknamen. Er erscheint
deshalb ausschließlich im PDF.

Zum Entfernen der gesamten Bankverbindung gemeinsam
`{"iban":null,"bic":null,"bank_name":null}` senden.
Die Änderung gilt für neue Rechnungen. Vor der Bestätigung eine neue
Vorschau abrufen. Ausgestellte Belege und ihre archivierten Dateien
bleiben unverändert.

## Gründungsmodus und Entwürfe

Ein [Profil ohne Steuerkennung](../examples/founding-issuer.json) ist zulässig.
Bei der Registrierung über eine Plattform zusätzlich `external_id` mitsenden.
Ohne `tax_number` und `vat_id` liefert das Ausstellerprofil `founding_mode: true`.
Das Feld entfällt bei vollständigen Steuerangaben. Beim Ändern des Profils
entfernt `null` die jeweilige Kennung. Fehlende Felder bleiben unverändert.

Ab der ersten Nummernvergabe muss mindestens eine Kennung erhalten
bleiben. Ein Versuch, beide zu entfernen, führt zu HTTP 409 mit
`tax_identifier_required`. Ein Wechsel in einer einzigen Profiländerung
ist jederzeit möglich, etwa mit `{"tax_number":null,"vat_id":"DE123456788"}`.
Frühere Originale behalten ihre Angaben.

Der Dienst akzeptiert bei Neueingabe eine Steuernummer im
[Landesformat](https://www.elster.de/eportal/helpGlobal?themaGlobal=wo_ist_meine_steuernummer_bop)
mit Gruppen aus 2/3/5, 3/3/5 oder 3/4/4 Ziffern sowie 10 oder 13 Ziffern
ohne Schrägstriche. Bei neuen oder geänderten Steuernummern werden
Leerzeichen entfernt. Die persönliche Steuer-ID ist dafür ungeeignet.
Eine deutsche USt-IdNr. beginnt mit `DE` und enthält neun Ziffern. Die Formatprüfung bestätigt
weder die Vergabe noch die Zuordnung zum Unternehmen. Sind beide Kennungen
vorhanden, stehen beide auf dem PDF und im XML (Steuernummer als FC,
USt-IdNr. als VA).

Ohne Kennung bleibt die Neuausstellung für alle Beträge und beide
Steuerkategorien mit HTTP 409 und `tax_identifier_missing` gesperrt.
Es gibt keine Nummernvergabe, Festschreibung des Archivs oder
Versandbeauftragung. Wiederholungen bereits angenommener Aufträge bleiben
abrufbar. Ein Vollstorno nutzt weiter die Daten des Originals.

### Vorschau mit oder ohne Speicherung

Für eine Integration mit eigener Entwurfsverwaltung genügt
`POST /v1/invoices/preview?persist=false` mit `invoice:preview`.
Ohne Parameter gilt ebenfalls `false`. Der Dienst speichert dabei weder
Rechnungseingaben noch Dateien als Entwurf. Die Vorschau-PDF bleibt immer
flüchtig. Ein Plattformzugriff erzeugt wie gewohnt einen Zugriffsvermerk.

Mit `?persist=true` legt eine erfolgreiche Vorschau zusätzlich einen **neuen**
Entwurf an. Die PDF-Antwort enthält dann `X-Draft-Id` und `X-Draft-Version`.
Dafür ist zusätzlich `draft:manage` erforderlich. Der Parameter darf nur
einmal vorkommen. Nach Verbindungsabbruch zuerst die Liste prüfen, da ein
erneuter Aufruf einen weiteren Entwurf anlegen kann. Für Änderungen an
einem bestehenden Entwurf die ID und Version verwenden.

### Entwürfe verwalten

Die folgenden Aufrufe erfordern `draft:manage`. Bei einem Plattformschlüssel
`/v1` durch `/v1/issuers/{external_id}` ersetzen. Die Liste enthält nur ID,
Version, Kundenname und Änderungszeitpunkt je Eintrag. Der nächste Abruf
verwendet `offset=25`, danach `offset=50` und so weiter.

| Aufruf | Bedeutung |
| --- | --- |
| `POST /v1/drafts` | Im Feld `invoice` den [Auftrag](../examples/invoice.json) senden. Antwort mit ID, Version 1 und Eingaben. |
| `GET /v1/drafts?offset=0` | Bis zu 25 Einträge in absteigender Reihenfolge der Bearbeitung sowie die Gesamtzahl. |
| `GET /v1/drafts/{draft_id}` | Aktuellen Stand samt `version`, `invoice` und gegebenenfalls `files` laden. |
| `POST /v1/drafts/{draft_id}` | Mit `version` und vollständigem `invoice` den gelesenen Stand ersetzen. |
| `POST /v1/drafts/{draft_id}/delete` | Den Stand mit passender `version` verwerfen. |

Mit Dateien gilt wie für die [Vorschau](anlagen.md) `multipart/form-data`.
Das Textfeld `invoice` enthält beim Speichern den vollständigen Entwurfsauftrag
`{"invoice":{...}}`, beim Ersetzen zusätzlich `"version":1` auf der äußeren
Ebene. Jedes Element von `invoice.attachments` hat ein gleichnamig zur ID
benanntes Dateifeld. Bei jedem Ersetzen alle gewünschten Anlagen mitsenden.
Eine Aktualisierung ohne Anlagen entfernt bisherige Dateien.

In den Antworten zu Speichern, Laden und Ersetzen enthält `files` die
Base64-kodierten Dateiinhalte je Anlagen-ID. Reihenfolge, Beschreibungen
und Dateinamen stehen in `invoice.attachments`. Für die nächste Vorschau
oder Änderung die Dateien dekodieren und als Dateifelder senden.
HEIC/HEIF werden zu JPEG. Die gewählte Metadatenentfernung erfolgt vor der
Speicherung und muss für die bereinigten Dateien nicht wiederholt werden.
Nach solchen Änderungen für die gespeicherten Dateien eine neue Vorschau
anfordern, da der Fingerabdruck auch die Quelldateien bindet.

Die Entwurfsdaten einschließlich der Dateien liegen in der Datenbank und ihren Sicherungen. Ohne
ausdrückliche Löschung oder Übernahme bei der Ausstellung laufen sie nicht
automatisch ab. Vorschau-PDF, Freigabe, Steuersummen und das Ausstellungsdatum
sind kein Teil des Entwurfs.
Ausgelassene Vorgaben wie die Vorlage werden beim Erstellen einer neuen
Vorschau aus dem aktuellen Profil übernommen.

Zum Ausstellen den vollständigen Auftrag wie gewohnt prüfen und mit den
gewünschten Anlagen senden. Die optionalen Header `X-Draft-Id` und
`X-Draft-Version` verknüpfen die Ausstellung mit dem geladenen Entwurf.
Sie erfordern zusätzlich zu `invoice:issue` das Recht `draft:manage`. Es
gelten die zuletzt übermittelten, gegebenenfalls bearbeiteten Daten. Die
Nummernvergabe und das Entfernen des Entwurfs sind eine Transaktion.
Ohne Header bleibt der Entwurf bestehen. Bei veralteter Version folgt
HTTP 409, bei fremdem oder entferntem Entwurf HTTP 404. Bei unklarer
Antwort den identischen Auftrag samt beiden Headern und demselben
Idempotenzschlüssel wiederholen.

## Beispielauftrag für Vorschau und Ausstellung

Der [synthetische Auftrag](../examples/invoice.json) ergibt bei 19 % mit
32 Stunden zu 100,00 € netto 320000 Cent netto, 60800 Cent Steuer und
380800 Cent brutto. Der Schlüssel oder die UI-Berechtigung bestimmt den
Aussteller. `external_reference` dient der Zuordnung beim Client und ersetzt
keinen Idempotenznachweis. Endgültige Nummer und Summen bestimmt der Dienst.

### Kontakte

Im Ausstellerprofil und unter `customer.contact` ist `contact` optional.
Ein Kontakt enthält mindestens eines der Felder `name`, `email` und `phone`.
Ein Profil-Patch ersetzt den ganzen Kontakt. `{"contact": null}` entfernt ihn.

Der [Beispielauftrag](../examples/invoice-contacts.json) zeigt einen Tagessatz
und beide Kontakte. Für den Aussteller gilt je Auftrag

- Ohne `seller_contact` oder mit `null` gilt der Profilkontakt. Der Entwurf
  übernimmt bei erneuter Vorschau den dann aktuellen Profilkontakt.
- Ein Objekt ersetzt den Profilkontakt vollständig. Bei
  `{"seller_contact": {"email": "projekt@example.org"}}` erscheint nur diese E-Mail.
- `{"seller_contact": "none"}` blendet den Profilkontakt auf diesem Beleg aus.

Beide Kontakte werden in PDF und CII (`DefinedTradeContact`) übernommen.
Der Versand bleibt separat über `email_to` gesteuert. Ausgestellte Belege
und ihre Stornos behalten die Kontakte der ursprünglichen Rechnung.

### Positionen

`lines[].unit` gibt die Einheit an.

| Code | Einheit | Beispielmenge |
| --- | --- | --- |
| `C62` | Stück | `"3"` |
| `MIN` | Minuten | `"45"` |
| `HUR` | Stunden | `"1.5"` |
| `DAY` | Tage | `"0.5"` |
| `WEE` | Wochen | `"2"` |
| `MON` | Monate | `"3"` |
| `ANN` | Jahre | `"1"` |
| `KMT` | Kilometer | `"32.5"` |
| `LS` | ganze Pauschalen | `"2"` |

Für einen halben Tag zu einem Tagessatz von 800 €
netto verwendet die Position `"quantity": "0.5"`, `"unit": "DAY"` und
`"unit_net_cents": 80000`. Der Nettobetrag beträgt 400 €. Die Menge ist
unabhängig vom Leistungszeitraum und wird nicht in Stunden umgerechnet.

Für Pauschalen sind ganze Mengen von 1 bis 999999 möglich, auch als
`"2.00"`. Der Einzelpreis ist der Nettopreis **je Pauschale**. Für
einen Gesamtpreis wie „Reisekosten gemäß Anlage“ setzen Sie die Menge auf
`"1"`. Im PDF entfällt dann die Ziffer, im XML bleibt sie erhalten.
Eine Anlage wird bei Bedarf
getrennt über den [Multipart-Auftrag](anlagen.md) ergänzt.

```json
{"description":"Reisekosten gemäß Anlage","unit":"LS","quantity":"1","unit_net_cents":12500,"tax_category":"standard"}
```

`lines[].details` ergänzt die Pflichtbezeichnung `lines[].description` um
bis zu acht Textzeilen. Einen Zeilenumbruch in JSON als `\n` schreiben.
Die [Feldgrenzen](api.md#modell-LineDetails) gelten vor dem Entfernen von
Leerraum an den Rändern. Reiner Leerraum, Tabulatoren und U+FEFF sind unzulässig.
Weglassen und `null` erhalten den bisherigen Auftrags-Hash. Im PDF steht die
Beschreibung unter der Bezeichnung, im XML unter `SpecifiedTradeProduct` als
`Description`. Nicht zuverlässig darstellbare Zeichen ergeben HTTP 422 mit
`unsupported_glyph` vor der Nummernvergabe.

Für [PDF- und Bildanlagen](anlagen.md#api) übertragen Vorschau und Ausstellung
das JSON im Multipart-Feld `invoice` sowie je Anlagen-ID ein Dateifeld.
Originalnamen, Reihenfolge und Quellbytes müssen bei der Wiederholung gleich
bleiben. Ohne Dateien genügt JSON. Grenzen, Konvertierung und vollständige
Aufrufe stehen in der [Anlagenanleitung](anlagen.md).

### Positionsrabatt

`lines[].discount_percent` ist ein optionaler Dezimaltext mit Punkt und
bis zu zwei Nachkommastellen von `"0.01"` bis `"99.99"`. Ohne Rabatt das
Feld weglassen oder `null` senden. Die Angabe gilt für den gesamten
Positionswert vor Steuer. Der Dienst rundet zuerst Menge mal Einzelpreis
und anschließend den Rabatt auf diesen Wert kaufmännisch auf Cent.
Rabatt und verbleibender Nettobetrag müssen jeweils mindestens einen Cent
betragen. Andernfalls meldet die Vorschau oder Ausstellung HTTP 422 mit
`invalid_lines` am Rabattfeld. Die Steuer wird je Satz auf die Summe
der rabattierten Nettobeträge berechnet.

Im [Beispiel](../examples/discounts.json) ergeben drei Monate zu je 200 €
abzüglich 12,5 % Rabatt 525 € netto. Zwei Anfahrten zu je 50 € ergeben
weitere 100 €. Bei 19 % Umsatzsteuer sind das insgesamt 743,75 € brutto.
Im XML bleibt der Einzelpreis erhalten. Der Nachlass steht mit Basis,
Prozentsatz, Betrag und Grund in `SpecifiedTradeAllowanceCharge` der
jeweiligen Position. Ein Vollstorno übernimmt diese Angaben.

## Rechnungspräfix

Jedes Unternehmen hat ein eigenes `profile.invoice_prefix`. Die Vorgabe
`RE` gilt auch für vorhandene Profile ohne dieses Feld. Das Präfix beginnt
mit einem Großbuchstaben von A bis Z und hat insgesamt 1 bis 12 Zeichen.
Danach sind auch Ziffern und einzelne Bindestriche zwischen Buchstaben oder
Ziffern zulässig. Leerzeichen, Kleinbuchstaben und `null` sind ungültig.

`GET /v1/issuer` liefert neben dem Profil die aktuelle Version und
`invoice_prefix_locked`. Vor der ersten Vergabe ändert ein Aufruf wie
dieser das Präfix für den Aussteller des API-Schlüssels.

```http
PATCH /v1/issuer
X-Issuer-Version: 1
Content-Type: application/json

{"invoice_prefix":"FG-RE"}
```

Die erste Nummer für 2026 lautet dann `FG-RE-2026-000001`. Zum Jahreswechsel
beginnt nur der Zähler neu. Rechnungen, Stornos und Neuausstellungen nutzen
dieselbe Folge. Vorschauen und vor dem Commit abgebrochene Ausstellungen
verbrauchen keine Nummer und sperren das Präfix nicht.

Ab der ersten gespeicherten Vergabe gilt `invoice_prefix_locked: true`, auch
bei ausstehender Archivierung. Ein anderes Präfix führt zu HTTP 409 mit
`invoice_prefix_locked`. Dabei wird der gesamte Änderungsauftrag abgelehnt.
Für andere Profiländerungen das Feld weglassen oder unverändert mitsenden.
Nach einer parallelen Ausstellung den Sperrstatus erneut abrufen, da die
Nummernvergabe die Profilversion nicht erhöht.

## Steuersätze

Die Pflichtangabe `lines[].tax_category` bleibt mit dem Profil identisch.
Für `standard` bestimmt der Dienst den Satz in dieser Reihenfolge.

1. `lines[].tax_rate` überschreibt die Vorgabe für genau diese Position.
2. Fehlt der Wert oder ist er `null`, gilt `profile.default_tax_rate`.
3. Ohne Profilvorgabe verwendet der Dienst den Regelsatz von 19 %.

Mit `PATCH /v1/issuer` und der aktuellen `X-Issuer-Version` ändert
`{"default_tax_rate":"7.8"}` den Standard. Ein Patch ohne dieses Feld lässt
ihn bestehen. `{"default_tax_rate":null}` entfernt ihn. Beim Wechsel zu
`small_business` eine bestehende Vorgabe im selben Patch entfernen.
Für Kleinunternehmer sind Sätze im Profil und in den Positionen gesperrt.

| Wert in JSON | Bedeutung |
| --- | --- |
| `"standard"` | Regelsatz von 19 % |
| `"reduced"` | Ermäßigter Satz von 7 % |
| `"7.8"`, `"5.5"` | Feste Sätze, etwa für dafür geeignete land- und forstwirtschaftliche Umsätze |
| `"8.25"` | Beispiel für einen selbst angegebenen festen Prozentsatz |

Der Leistungszeitraum ändert den Steuersatz nicht. Eigene Sätze sind
Dezimaltexte von `"0.01"` bis `"100"` mit höchstens zwei Nachkommastellen
und Punkt. Für abweichende Sätze wie `"16"` oder `"5"` den gewünschten
Wert direkt angeben. Die Wahl der passenden
Besteuerung und die zeitliche Gültigkeit liegen beim Aussteller. Siehe
[§ 12 UStG](https://www.gesetze-im-internet.de/ustg_1980/__12.html),
[§ 24 UStG](https://www.gesetze-im-internet.de/ustg_1980/__24.html) und
[§ 28 UStG](https://www.gesetze-im-internet.de/ustg_1980/__28.html).
Die Auswahl eines Satzes bildet keine weiteren Besonderheiten eines
Besteuerungsverfahrens ab. Steuerbefreiungen, Nullsteuersatz und Reverse
Charge lassen sich nicht durch die Eingabe von null Prozent ersetzen.

Die eingebundene Factur-X-Prüfung 7.10 rundet für einen Zweig der Regel
`BR-CO-17` den Prozentsatz auf eine ganze Zahl. Bei einem Satz unter 0,5 %
und mindestens 50 Cent Steuer je Gruppe lehnt der Dienst die Vorschau und
Ausstellung deshalb vor der Nummernvergabe mit HTTP 422 (`invalid_lines`) ab.
Der Fehler verweist auf die erste Position der betroffenen Gruppe.

Bei extrem hohen Rechnungssummen kann die Summenprüfung von Factur-X 7.10
auch centgenau berechnete Beträge zurückweisen. Ein reproduzierbarer Fall
sind zehn Positionen mit jeweils 999 999 Einheiten zu je 9.999.999,99 €.
Die Vorschau kann gelingen, während die XML-Prüfung bei der Ausstellung
mit `BR-CO-10` scheitert. Der Dienst gibt dann kein Original aus.

Bei gemischten Sätzen steht der Prozentsatz im PDF neben dem Nettobetrag
jeder Position. Bei einem einheitlichen Satz steht er im Summenblock.
Im eingebetteten XML trägt jede Position ihren Steuersatz. Die
[Buchhaltungs-CSV](buchhaltung.md) enthält eine Zeile je Beleg und Satz.

### Beispiel mit zwei Steuergruppen

Beim [Beispielauftrag](../examples/invoice-mixed.json) übernimmt die erste
Position die Profilvorgabe. Mit `default_tax_rate` gleich `"7.8"` ergeben
sich folgende Summen.

| Satz | Positionen | Netto | Steuer | Brutto |
| --- | --- | ---: | ---: | ---: |
| 7,8 % | 1 und 3 | 1.500,00 € | 117,00 € | 1.617,00 € |
| 5,5 % | 2 | 200,00 € | 11,00 € | 211,00 € |
| Gesamt | 1 bis 3 | 1.700,00 € | 128,00 € | 1.828,00 € |

Mit dem unveränderten [Beispielprofil](../examples/issuer.json) gilt für
Position 1 stattdessen der Regelsatz. Dann ergeben sich 240,00 € Steuer
und 1.940,00 € brutto. Der Dienst rundet zunächst jedes Positionsnetto,
fasst gleiche Prozentsätze zusammen und rundet die Steuer je Gruppe
kaufmännisch auf Cent. Auch `"7.80"` und `"7.8"` bilden eine Gruppe.

Die Vorschau bindet die Profilversion und die Steuerregeln. Vor dem Update
erstellte Vorschauen müssen wegen der neuen Regelversion `de-3` erneuert werden.
Bereits ausgestellte Originale, Nummern und Wiederholungen mit identischem
Auftrag und Schlüssel bleiben erhalten. Ein Vollstorno übernimmt die
ursprüngliche Steueraufteilung.

## Gestaltung

Der [Vorlagenvergleich](vorlagen.md) zeigt alle vier Entwürfe mit und
ohne Logo sowie einen CLI-Aufruf für eine abweichende Gestaltung.

Die [Profiländerung](api.md#operation-15) ersetzt `default_template` vollständig.
Dafür sind `issuer:write` und die aktuelle Profilversion in
`X-Issuer-Version` nötig. Fehlt das Feld im Patch, bleibt es erhalten.
`{"default_template": null}` setzt Klassisch mit Vorlagenfarben zurück.
Bestehende Profile ohne das Feld benötigen keine Migration. Die Vorgabe gehört
zur jeweiligen Profilversion.

- Ohne `template` gilt die Profilvorgabe. Ein mitgesendetes Objekt ersetzt sie
  für diesen Beleg. Die IDs sind `classic`, `modern`, `minimal` und `plain`.
- `accent` akzeptiert `#RRGGBB` sowie `teal` (Petrol), `navy` (Marineblau)
  und `berry` (Beere). Ohne Wert gelten die Vorlagenfarben. Helle Akzente
  bleiben auf Linien sichtbar, Schrift wird bei Bedarf für mehr Kontrast
  abgedunkelt.

Bei Wiederholung den ursprünglichen Auftrag unverändert senden, einschließlich
eines zuvor ausgelassenen `template`. Ausgestellte Belege und ihr Vollstorno
behalten die ursprüngliche Gestaltung.

## API

Alle geschützten Routen unter `/v1` verwenden den Header `X-API-Key`. Ein
Unternehmensschlüssel gehört genau einem Aussteller. Ein [Plattformschlüssel](plattformen.md)
berechtigt zu den vergebenen Aktionen bei den Unternehmen seiner Plattform.
Die Kennung im Pfad wählt dort den Aussteller. Der Dienst prüft die Zugehörigkeit.
Schlüssel und Aussteller werden per Betreiber-CLI oder Plattformverwaltung gepflegt.
Die [Referenz](api.md#übersicht) nennt Rechte, Antworten und Header je Route.

1. Mit [POST /v1/invoices/preview](api.md#operation-6) eine flüchtige PDF
   mit Entwurfsvermerk erzeugen. `X-Preview-Fingerprint` bindet die Eingabe,
   aufgelöste Konfiguration, Ausstellungsdatum und berechneten Werte einschließlich
   Anlagen. Die Nummer ist ausgenommen. Nur mit `persist=true` wird zusätzlich ein Entwurf gespeichert.
2. Mit [POST /v1/invoices](api.md#operation-5) und `Idempotency-Key` ausstellen.
   Optional den bestätigten Fingerabdruck als `X-Preview-Fingerprint` senden.
   Eine fachliche Änderung verlangt eine neue Vorschau. Ein Update der
   Vorlagendateien allein ändert die Freigabe nicht. Direkte API-Aufträge
   ohne Vorschau bleiben möglich.
3. Bei HTTP 202 `Location` und gegebenenfalls `Retry-After` beachten.
   PDF und XML sind erst nach Archivbestätigung abrufbar. Nach verlorener
   Antwort denselben Schlüssel, Inhalt, Zielbeleg und gegebenenfalls
   Fingerabdruck wiederholen. Der gespeicherte Auftrag wird vor der Prüfung
   aktueller Stammdaten gefunden. Abweichender Inhalt oder anderes Ziel
   ergibt HTTP 409. Bei unklarem Ausgang keinen neuen Auftrag auslösen.

`Content-Digest` enthält für Vorschau, PDF, XML und Anlagen
`sha-256=:BASE64:` mit den Base64-kodierten SHA-256-Bytes des
Antwortinhalts. Die CLI prüft den Header vor dem Speichern. `sha256` im
Belegstatus enthält zusätzlich die bei der Ausstellung gespeicherte
PDF-Prüfsumme als Hexadezimalwert.

Fehler enthalten Code, deutschen Text, Vorgangs-ID und gegebenenfalls einen
Feldpfad. HTTP 401 bedeutet fehlende oder ungültige Anmeldung, 403 fehlendes Recht, 404
unbekannten oder fremden Beleg und 422 eine ungültige Eingabe. Feldindizes
beginnen bei null. `body.lines.1.tax_category` bezeichnet die Steuerkategorie
der zweiten Position. Bei HTTP 503 mit `validator_unavailable` oder
`issuance_busy` nach `Retry-After` denselben Auftrag wiederholen. Die
Ausstellung wird hierfür nicht automatisch wiederholt. `reserved` und
`failed` bleiben für [P3-Altbestände](entwicklung.md#umstieg-von-p3) lesbar.

Ein Vollstorno ist ein neuer Beleg mit eigener Nummer, Grund und Originalbezug.
Die [Stornoroute](api.md#operation-9) verlangt einen eigenen Idempotenzschlüssel.
Eine korrigierte Neuausstellung referenziert die stornierte Rechnung über
`replaces_invoice_id`. Das Original bleibt unverändert. `email_to` bei
Ausstellung oder Storno erfordert zusätzlich `invoice:send` und gehört zum
idempotenten Auftrag. `email_to` und `replaces_invoice_id` sind vom
Vorschaufingerabdruck ausgenommen und separat zu prüfen. Die
[Versandanleitung](versand.md) beschreibt Einrichtung und getrennten Versandstatus.

## Übergaben zwischen Modulen

| Vertragsname | Verantwortung | Übergabe |
| --- | --- | --- |
| `InvoiceRequest` | API | Eingabe ohne Datenbank- oder HTTP-Objekte |
| `IssuerSnapshot` | Stammdaten | Versionsgebundener Aussteller, gesicherte Assets und Steuerprofil |
| `CalculatedInvoice` | Fachkern | Positionen, Steuergruppen und Endbeträge in Cent |
| `IssuanceSnapshot` | Anwendungsfall | Ausgabe mit Datum, Nummer, Typ, Vorlage und Referenzen |
| `InvoiceView` | API | Bezüge, Summen, Bearbeitungsstatus und SHA-256 |

Der Fachkern berechnet die Werte mit Dezimalarithmetik und kaufmännischer
Rundung. `TAX_RULE_REVISION` fließt in den Vorschaufingerabdruck und in
`rules` ein. Bei geänderten Steuer- oder Rundungsregeln die Revision erhöhen.
Gespeicherte Originale bleiben gültig.

Der Anwendungsfall liest eine mögliche Nummer und erstellt und prüft PDF und
XML außerhalb der Schreibtransaktion. Vor dem Commit sperrt er den Aussteller
und prüft Idempotenz, Profilversion, Bezüge und Nummer erneut. Bei einer
zwischenzeitlichen Vergabe wird das ungesicherte Ergebnis verworfen und mit
einer neuen Nummer geprüft. Nummer, Datenstand, Original, Hash, Idempotenz
und gegebenenfalls Archivauftrag werden gemeinsam gespeichert. Ein Fehler vor
dem Commit verbraucht keine Nummer. Für Altbestände gilt der
[Umstieg von P3](entwicklung.md#umstieg-von-p3).

Beim Vollstorno wird das Original gegen doppelte Gegenbuchung gesperrt. Die
gespeicherten Werte werden je Steuergruppe exakt neutralisiert. Die API weist
negative Gegenbeträge aus. Im CII-XML verwendet Typ 381 positive Beträge.
Belegtyp und Vorzeichen werden an der validierten Referenz geprüft. Der Archivauftrag
läuft mit zeitlich begrenzter exklusiver Übernahme. Nach einem Timeout wird
die vorhandene Version mit dem Inhalt abgeglichen. Der
[Betriebshinweis zum Wiederanlauf](entwicklung.md#archiv-und-wiederanlauf)
beschreibt die Wiederholungen und Grenzen der lokalen Sicherung.

## Archivwahl je Unternehmenskonto

Die [Archiv-Endpunkte](api.md#archivierung) erfordern `archive:manage`.
Der Schlüssel legt das Konto fest. Bei PUT die zuletzt gelesene Archivversion
mitsenden. Die Archivversion steigt unabhängig von der Profilversion.
Bei HTTP 409 den aktuellen Stand lesen. `archive_changed` bezeichnet einen
Versionskonflikt, `archive_locked` die endgültige Sperre und
`archive_unavailable` eine fehlende S3-Konfiguration oder fehlgeschlagene
Bucket-Prüfung. Die [S3-Anleitung](archiv.md) beschreibt `s3_available`,
Sperrfrist und Wiederanlauf.

Bei GET zeigt `s3_encrypted: true` den Schutz des angebotenen oder gebundenen
S3-Ziels an. Fehlt das Feld, ist keine clientseitige Verschlüsselung ausgewiesen.
`s3_available` beschreibt die Konfiguration. Die Bucket-Prüfung erfolgt bei der Wahl.
Bei PUT mit `mode: "s3"` kann der Client `s3_encrypted: true` verlangen oder
mit `false` ausdrücklich ein unverschlüsseltes Ziel erwarten. Eine Abweichung
ergibt HTTP 409 mit `archive_changed`. Bei der ersten Auswahl gilt ohne Angabe
die Betreiberkonfiguration. Bei anderen Modi führt ein boolescher Wert zu HTTP 422.

**Direkter Wechsel vor der ersten Rechnung.** Hat der Betreiber für ein
bislang verschlüsseltes S3-Ziel die clientseitige Verschlüsselung entfernt,
bleibt die bisherige Auswahl geschützt. GET meldet `s3_encrypted: true`,
`s3_available: false` und `s3_plaintext_available: true`. Die Ausstellung
bleibt blockiert. Für einen gewollten Wechsel sendet der Client ausdrücklich
`false` zusammen mit der aktuellen Version, beispielsweise bei Version 2.

```json
{"mode": "s3", "version": 2, "s3_encrypted": false}
```

Eine fehlende Angabe, `null` oder `true` gibt diesen Wechsel nicht frei.
Fehlende oder ausgetauschte Schlüssel bei aktivierter Verschlüsselung bieten
keine solche Wechselmöglichkeit. Die Bucket-Prüfung bleibt verpflichtend.

Die erste erfolgreich gespeicherte Rechnung bindet Modus und Ziel atomar,
auch während `archive_pending`. Vorschauen und fehlgeschlagene Prüfungen
ändern die Einstellung nicht. Bei `disabled` bleibt die Archivierung beim
Client. Rechnung und Storno erreichen direkt `issued`. Der Dienst liefert
die gespeicherte PDF nach Hashprüfung und das daraus extrahierte XML.
Ein abweichendes Archivziel sperrt den Zugriff auf das Original mit HTTP 503.
