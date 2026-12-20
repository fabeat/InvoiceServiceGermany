# Buchhaltungsexport je Unternehmen

## Plan und Abnahme für P5

1. **Auswahl.** Das vorhandene Leserecht reicht aus. Nur Belege des angemeldeten
   Unternehmens nach ihrem Ausstellungsdatum auswählen. Unterstützt werden
   Kalendermonat (`2026-03`), Quartal (`2026-Q1`) und Kalenderjahr (`2026`).
   Laufende Zeiträume als Zwischenstand mit Berliner Stichtag im Dateinamen
   und genauem Erstellungszeitpunkt im Manifest kennzeichnen. Keine zukünftigen
   Zeiträume. Leere Zeiträume ergeben eine CSV mit Kopfzeile und Nullsummen.
2. **Format.** Die gemeinsame Auswahl und Originalprüfung sind unabhängig vom
   Ausgabeformat. Erste Ausgabe ist ein unverschlüsseltes ZIP mit unveränderten
   Original-PDFs einschließlich Anlagen, CSV und Manifest mit Prüfsummen.
   Auf Wunsch das im PDF enthaltene Original-XML separat aufnehmen.
   Eine Zeile je Beleg und Steuersatz mit Nummer, Art, Datum, Leistungszeitraum, Empfänger,
   Referenzen, Netto, Steuersatz, Steuer, Brutto und PDF-Pfad.
3. **Vollständigkeit.** Eine Rechnung vom März über 119 EUR bleibt im März.
   Ihr Vollstorno vom April erscheint im April mit −119 EUR und Originalbezug.
   Eine Neuausstellung verweist auf den ersetzten Beleg.
   Kein ZIP bei offenen Archivierungen oder fehlenden bzw. ungeprüften
   Originalen. Betroffene Belegnummern und Gründe gemeinsam melden.
   Nach dem Abruf die temporäre Datei verwerfen. Pro Unternehmen nur Verlauf
   mit Zeitpunkt, Akteurkennung, Zeitraum, Optionen, Anzahl, Ergebnis und bei
   Erfolg ZIP-Prüfsumme speichern. Wiederholungen sind neue Abrufe.
4. **Integration.** Abruf durch REST-API, CLI und offiziellen LLM-Skill.
   OpenAPI mit Beispielen aus dem Quellcode erzeugen. Externe Dienste dürfen
   den Abruf automatisieren. Kein interner Zeitplan und kein E-Mail-Versand.
5. **Oberfläche.** Für Leser und Bearbeiter die Auswahl, Zusammenfassung,
   XML-Option, Dateidownload, Fehlerliste und Verlauf zugänglich machen.
6. **Prüfung.** Monats- und Jahresgrenzen, Schaltjahr, Zwischenstand, Stornos
   über Perioden hinweg, Summen, große Bestände, defekte Originale, alle
   Archivmodi und Kontotrennung abdecken. Dokumentiertes Beispiel mit
   synthetischen Belegen und unabhängige Durchsicht vor der Freigabe.

Der periodische Export ist getrennt vom umfassenden
[Prüfungsexport](freigabe.md#export-und-wiederherstellung).

## Abruf

In der **Belegübersicht** auf **Buchhaltung** klicken. Monat, Quartal oder
Jahr wählen und mit **Zeitraum anzeigen** bestätigen. Die Übersicht zeigt
die Anzahl der Rechnungen, Vollstornos und Summen nach Stornos. Bei Bedarf
die separate XML-Ausgabe aktivieren. Vor dem Download den Zeitraum auf der
Schaltfläche prüfen. Der Download liest die Belege neu ein. Zwischen Anzeige
und Abruf ausgestellte Belege können daher hinzukommen. Maßgeblich für die
Datei ist ihr Manifest.

Mit eingerichtetem [CLI-Zugang](cli.md#verbindung-und-rechte) und einem
neuen Zielpfad sind dieselben Schritte im Terminal möglich.

```bash
invoices export summary --period 2026-Q1
invoices export accounting --period 2026-Q1 --output buchhaltung-2026-Q1.zip
invoices export accounting --period 2026-03 --include-xml --output maerz-mit-xml.zip
invoices export history --limit 25
```

Der Client prüft den ZIP-Digest, die gewählten Optionen, das Dateiverzeichnis
und die SHA-256-Werte der Nutzdateien, bevor er den Zielpfad anlegt. Er
überschreibt keine vorhandene Datei. Die CLI verwendet den angegebenen
Dateinamen. Bei laufenden Zeiträumen den Stichtag auch in den eigenen
Zielnamen aufnehmen. Die HTTP-Antwort schlägt beispielsweise
`Buchhaltung_2026-Q1_Zwischenstand_2026-03-15.zip` vor.

### REST

Alle drei GET-Routen erfordern `invoice:read`. Das Unternehmen steht durch
den API-Schlüssel fest. Die [Beispieloptionen](../examples/accounting.json)
als Query-Parameter senden.

| Aufgabe | Beispiel |
| --- | --- |
| [Summen vorab prüfen](api.md#operation-3) | `/v1/exports/accounting/summary?period=2026-Q1` |
| [ZIP abrufen](api.md#operation-1) | `/v1/exports/accounting?period=2026-Q1&include_xml=true` |
| [Verlauf abrufen](api.md#operation-2) | `/v1/exports/accounting/history?limit=25` |

Für die nächste Seite `next_cursor` als `cursor` senden. Ohne weitere Seite
ist der Wert `null`. Der Verlauf liefert standardmäßig 25 Einträge, die
Belegliste unter `/v1/invoices` liefert 50. Beide erlauben höchstens 100
je Seite. Die Oberfläche zeigt jeweils 25. Ein Export umfasst alle
ausgewählten Belege, unabhängig von Seiten und Suchfiltern.

## Inhalt und Auswertung

| ZIP-Pfad | Inhalt |
| --- | --- |
| `Rechnungen/RE-2026-000001.pdf` | Unverändertes Original mit eingebettetem ZUGFeRD-XML und Anlagen |
| `XML/RE-2026-000001.xml` | Nur mit XML-Option. Enthält auch die eingebetteten Anlagendaten |
| `Rechnungsuebersicht.csv` | UTF-8 mit BOM, Semikolon, Dezimalkomma, Beträge in Euro |
| `manifest.json` | [Schema v1](../schemas/accounting-manifest.v1.json) mit Konto, Zeitpunkt, Zeitraum, Zwischenstand, XML-Option, Anzahlen, Cent-Summen und SHA-256 pro Nutzdatei |

Die Pfade enthalten die vollständige Belegnummer. Bei einem eigenen
[Rechnungspräfix](vertraege.md#rechnungspräfix) lautet ein Pfad zum Beispiel
`Rechnungen/FG-RE-2026-000001.pdf`. Für den Import den PDF-Pfad aus der CSV
verwenden, da das Präfix selbst Bindestriche enthalten kann.

Die CSV ist nach Ausstellungsdatum und Belegfolge sortiert. Belegart und
Bezugsbeleg unterscheiden Storno und Neuausstellung. Der Steuersatz ist in
Prozent mit Dezimalkomma angegeben. Pro Beleg steht eine Zeile für jeden
unterschiedlichen Steuersatz in der CSV. Netto, Steuer und Brutto beziehen
sich jeweils auf diese Gruppe. Beim Vollstorno stehen die Beträge mit
umgekehrtem Vorzeichen in der CSV. Die Belegnummer und der PDF-Pfad
können sich daher wiederholen. PDF und optionales XML kommen je Beleg
nur einmal im ZIP vor. Die Anzahl im Manifest zählt Belege. Für die
[Beispielrechnung](vertraege.md#beispiel-mit-zwei-steuergruppen) mit
Profilvorgabe 7,8 % entstehen zwei CSV-Zeilen und eine Rechnung.

Freie Textfelder mit möglichem Formelanfang erhalten für
Tabellenprogramme ein vorangestelltes Apostroph. Die Originaldaten bleiben
im ZUGFeRD-Beleg erhalten. Das Manifest enthält keine Prüfsumme über sich
selbst. Die Prüfsumme des gesamten ZIP steht im HTTP-Header `Content-Digest`
als Base64 und im Verlauf als Hexwert.

## Fehler und Verlauf

Ein nicht abgeschlossener Auftrag (`reserved` oder `archive_pending`) blockiert
den Zeitraum. Fehlgeschlagene Altaufträge ohne ausgestellten Beleg zählen
nicht mit. Bereits in der Übersicht werden bekannte Status- und Datenfehler
gemeldet. Mit **Alle Originale prüfen** lassen sich auch bei einer noch laufenden
Archivierung weitere fehlende oder beschädigte Originale erkennen. Die
Prüfung erzeugt weder ein ZIP noch einen Verlaufseintrag. Vor der Ausgabe
vergleicht der Dienst die gespeicherten Positionsbeträge, die Sätze und Steuergruppen
und die Summen mit der Berechnung aus den damaligen Beleg- und Ausstellerdaten.
Vollstornos müssen mit dem Original übereinstimmen, auch wenn dieses außerhalb
des gewählten Zeitraums liegt. Neuausstellungen dürfen andere Beträge haben.

Beim Download prüft der Dienst die Originale über denselben Weg
wie beim Einzelabruf, auch bei deaktiviertem Archiv und verschlüsseltem S3.
Auch ohne separate XML-Datei prüfen Vorprüfung und Download PDF-Struktur,
Seiten, Zuordnung und Metadaten von `factur-x.xml`, XML-Schema, Profil,
Ausstellerkennung, Belegnummer, Ausstellungsdatum und Belegart.
Die Angaben zu Empfänger, Leistungszeitraum, externer Referenz, Steuer und
Summen müssen mit dem eingebetteten XML übereinstimmen. Bei Vollstornos
wird zusätzlich die Nummer des Originalbelegs geprüft. Die Beträge stehen
im Storno-XML positiv und im Buchhaltungsexport negativ. Bei einer Abweichung
bricht der Export ohne ZIP-Datei ab. Der gespeicherte Stornobezug
bestimmt die erwartete XML-Belegart auch bei fehlerhaftem Belegstand.
Rechnungen und Neuausstellungen verwenden `380`, Vollstornos `381`.
Die vollständige fachliche Validierung und PDF/A-Prüfung
erfolgen bei der Ausstellung. Die reine Summenabfrage liest keine Dateien.
Liegen gleichzeitig ein Datenfehler und ein Fehler am Original vor, können
für dieselbe Nummer mehrere Gründe erscheinen. Sofern die Prüfsumme vorliegt,
wird das ausgestellte Original auch bei beschädigten Belegdaten gelesen.
Der Verlauf zählt pro Beleg einmal.
Bei HTTP 409 mit `export_blocked` nennt `issues` die Belegnummern und Gründe.
Nach der Behebung erneut abrufen. Eine fehlende Archivdatei wird nicht
durch eine ungeprüfte Kopie ersetzt.

Der Verlauf ist nach dem Start der Belegauswahl sortiert, der jüngste Start
steht oben. Bei identischen Zeitpunkten steht die höhere ID zuerst. Der
Cursor bezieht sich auf den jeweiligen Eintrag im eigenen Unternehmen.
Der Verlauf enthält pro Versuch Zeitraum, Zeitpunkt, pseudonyme Kennung
(`ui:` mit Hash der Anmeldeidentität oder `api:` mit Schlüssel-Digest),
XML-Option, Beleganzahl, Ergebnis und gegebenenfalls ZIP-Prüfsumme.
`created` bedeutet, dass der Server das ZIP vollständig erstellt hat.
Der Empfang beim Client ist damit nicht bestätigt. Bei `failed` fehlt die
ZIP-Prüfsumme. Die Zusammenfassung und ungültige Anfragen erzeugen keinen
Eintrag. Bei Datenbankausfall kann die Aufzeichnung selbst fehlschlagen.

**Die ZIP-Datei ist auch bei verschlüsseltem S3 unverschlüsselt.**
Nur über geschützte Verbindungen abrufen und an einem geschützten Ort ablegen.
Der Server benötigt privaten temporären Speicher für das vollständige ZIP
und die CSV. Er verarbeitet die Originale nacheinander und schließt die
temporären Dateien auch bei einem Verbindungsabbruch. Bei großen Beständen
Speicherplatz und Zeitlimits von Proxy und Client berücksichtigen. Für den
Abruf eines Jahres mit vielen Anlagen bei Bedarf einzelne Monate wählen.
