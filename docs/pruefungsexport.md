# P6.1 – Prüfungsexport für Ausgangsrechnungen

**Entwurf vom 19. Dezember 2026. Die Produktentscheidungen stehen noch aus.**
Die folgenden Angaben beschreiben eine geplante Funktion. Verfügbar sind
der [Buchhaltungsexport](buchhaltung.md) und die [lokale Bestandsprüfung](archiv.md#lokalen-bestand-prüfen).

## Zweck und Grenzen

Ein Unternehmen soll seine Ausgangsrechnungen für einen konkreten Prüfungsauftrag
vollständig, nachvollziehbar und unabhängig vom laufenden Dienst auswerten können.
Die zuständige Person prüft das Paket vor der Weitergabe. Der Dienst übermittelt
keine Daten an Behörden. Buchungen, Zahlungseingänge und Eingangsrechnungen
aus anderen Systemen muss der Betreiber bei Bedarf gesondert bereitstellen.

| Maßstab | Folgerung für die Umsetzung |
| --- | --- |
| [§ 147 Abs. 6 AO](https://www.gesetze-im-internet.de/ao_1977/__147.html) und [GoBD Rz. 159, 164–167](https://ao.bundesfinanzministerium.de/ao/2026/Anhaenge/BMF-Schreiben-und-gleichlautende-Laendererlasse/Anhang-33/inhalt.html) | P6.1 unterstützt die Datenüberlassung (Z3). Prüfungsumfang und Vorgaben der Behörde bestimmen die Auswahl. Unmittelbarer und mittelbarer Datenzugriff (Z1 und Z2) bleiben gesondert zu beurteilen. |
| [GoBD Rz. 128–129 und 176](https://ao.bundesfinanzministerium.de/ao/2026/Anhaenge/BMF-Schreiben-und-gleichlautende-Laendererlasse/Anhang-33/inhalt.html) | Einzelwerte, Struktur, Zeichensatz und Verknüpfungen maschinell auswertbar erhalten. Import ohne Installation unserer Software ermöglichen. |
| [GoBD Rz. 172](https://ao.bundesfinanzministerium.de/ao/2026/Anhaenge/BMF-Schreiben-und-gleichlautende-Laendererlasse/Anhang-33/inhalt.html) | Fremde Konten und sachfremde Informationen ausschließen. Besonders bei Kanzleien Freitexte, Bezüge und Anlagen vor der Übergabe auf geschützte Inhalte prüfen. |
| [BMF, Änderung vom 14. Juli 2025, Rz. 119](https://www.bundesfinanzministerium.de/Content/DE/Downloads/BMF_Schreiben/Weitere_Steuerthemen/Abgabenordnung/2025-07-14-GoBD-2-aenderung.pdf?__blob=publicationFile&v=4#page=2) | Der Dienst liefert das ausgestellte Hybridoriginal und das unverändert extrahierte XML zusammen. So bleiben auch zusätzliche Angaben und sichtbare Anlagen im PDF erhalten. Das ist eine Produktentscheidung. |
| [Anlage zu den GoBD, Abschnitte 1 und 4](https://ao.bundesfinanzministerium.de/ao/2026/Anhaenge/BMF-Schreiben-und-gleichlautende-Laendererlasse/Anhang-33/inhalt.html) | Der XML-Beschreibungsstandard ist eine freiwillige Importhilfe. Vor einer Kompatibilitätszusage den Import mit der konkreten Zielsoftware prüfen. |

Vor der Freigabe den aktuellen Stand möglicher Schnittstellenvorgaben nach
[§ 147b AO](https://www.gesetze-im-internet.de/ao_1977/__147b.html) und deren
Anwendungsbereich prüfen. Das Paket allein belegt keine GoBD-Konformität.

## Offene Entscheidungen und Empfehlungen

1. **Berechtigung.** Betreiber-CLI und separates API-Recht `audit:export`.
   UI nur mit ausdrücklicher Berechtigung je Unternehmen. Bestehende
   API-Schlüssel und Rollen erhalten das neue Recht nicht automatisch.
2. **Auswahl.** Ein Unternehmen, frei wählbare inklusive Datumsgrenzen nach
   Ausstellungsdatum. Für Bezüge außerhalb des Zeitraums nur die notwendigen
   Referenzen ausweisen. Keine stillschweigende Erweiterung des Zeitraums.
3. **Nachweistiefe.** Ereignisse und Archivstatus vor dem Export vollständig
   im Dienst prüfen. In der Übergabe nur die vereinbarten Nachweisfelder
   ausgeben. Für eine offline nachrechenbare Ereigniskette wäre ein gesondertes
   internes Paket mit zusätzlichen, teils vertraulichen Daten erforderlich.
4. **Übergabe.** Zunächst lokal zu prüfendes ZIP mit offenen Formaten und
   separat übermittelbarer Prüfsumme. Sichere Übertragung und Empfängerfreigabe
   festlegen. Keine dauerhafte Ablage erzeugter ZIPs im Dienst.

Für alle Varianten gilt, dass der Betreiber vor der Freigabe den konkreten
Prüfungsumfang abgleichen muss. Ein Zeitfilter kann geschützte Angaben innerhalb
eines Belegs nicht trennen. Beide Originalformate können Anlagen enthalten.
Bei einem Konflikt die Weitergabe zurückstellen und das Vorgehen gesondert
klären. Originale im Archiv bleiben unverändert.

## Vorgeschlagenes Paket

| Inhalt | Fachliche Bedeutung |
| --- | --- |
| `belege.csv` | Eine Zeile je Beleg mit stabiler ID, Nummer, Art, Ausstellungsdatum, Fälligkeit, Leistungszeitraum, Ausstellerversion, Empfänger, Referenz, Währung und vorzeichenrichtigen Summen. |
| `positionen.csv` | Beleg-ID und Positionsnummer, Bezeichnung, Beschreibung, Menge als exakte Dezimalzahl, Einheit, Einzelnetto, Positionsnetto, Steuerkategorie und Steuersatz. |
| `aussteller.csv` | Verwendete historische Profilstände aus dem jeweiligen Belegstand. Keine heutigen Stammdaten in alte Belege übernehmen. |
| `bezuege.csv` | Gerichtete Verbindungen von Vollstorno und Neuausstellung zum jeweiligen Original. Externe Ziele als solche kennzeichnen und mit Nummer und Datum verknüpfen. |
| `nachweise.csv` | Je Beleg dokumentierte Prüfungen und Ergebnis, Archivmodus und zulässige Ereignis- und Archivnachweise. Bei deaktiviertem Archiv nur die Prüfung der Dienstkopie bestätigen. |
| `Rechnungen/*.pdf`, `XML/*.xml` | Bytegleiche Originale und das jeweils darin enthaltene XML. Anlagen verbleiben in den ausgelieferten Formaten. |
| `struktur.json`, `README.txt` | Herkunft, Datenmodell, Dateinamen, Formate, Spalten, Einheiten, Wertebereiche, Leerwerte, Schlüssel, Verknüpfungen und Importanleitung. |
| `manifest.json` | Vertragsversion, Unternehmen, Auswahl, Erstellungszeit mit Zeitzone, Anzahlen, Summen, Dateipfade und SHA-256 aller Nutzdateien. ZIP-Prüfsumme getrennt aufbewahren. |

Zeitangaben und Geldbeträge verlustfrei ausgeben. Vorschlag für die Tabellen
sind UTF-8, Semikolon als Feldtrenner, doppelte Anführungszeichen für Text,
ISO-Daten und ganze Cent. Den Umgang mit Zeilenumbrüchen und Formelpräfixen
reversibel dokumentieren und durch Importtests absichern. Mengen und
Einzelpreise bleiben positiv. Bei Stornos sind Positions- und Belegsummen
negativ. Keine fiktiven Steuerbeträge je Position ergänzen.

**Beispiel für die empfohlene Zeitraumregel.** Eine Rechnung vom 31. März
über 119 EUR wird am 1. April vollständig storniert. Der Aprilexport
enthält nur das Storno mit −11.900 Cent brutto. Der Bezug nennt die
März-Rechnung. Es werden nur PDF und XML des April-Stornos beigefügt.
Eine spätere Neuausstellung ist ein eigener Beleg mit Bezug zum ersetzten Beleg.

## Umsetzung und Abnahme

1. Vertrag und synthetisches Beispiel vor der Implementierung festschreiben.
   Schema, Beispieldateien und Abnahmetests gemeinsam versionieren.
   Das bestehende P5-ZIP bleibt unverändert.
2. Kontogebundene Auswahl und fachliche Prüfung in
   [persistence/exports.py](../src/invoices/persistence/exports.py) wiederverwenden.
   Für alle Tabellen denselben Datenstand verwenden. Rechnungen, Stornos
   und Neuausstellungen auch über Jahresgrenzen und Profilwechsel testen.
   Offene Aufträge und fehlende oder beschädigte Originale verhindern eine
   Teilausgabe. Fehlgeschlagene Altaufträge ohne Original getrennt erklären.
3. [Originalabruf](../src/invoices/originals.py) und
   [Hybridprüfung](../src/invoices/hybrid_reader.py) gemeinsam nutzen.
   Bei gebundenem Archiv nie auf eine Datenbankkopie ausweichen. Lokal,
   deaktiviert, S3 und verschlüsseltes S3 mit synthetischen Daten prüfen.
4. [Ereignisprüfung](../src/invoices/audit.py) auf die gewählten Modi erweitern.
   Die Berechnung in [ledger.py](../src/invoices/ledger.py) verwendet auch
   die gespeicherten Originalbytes des Belegstands und des Logos. Bei S3
   [Quittungsdaten wie bei der Ausstellung](../src/invoices/jobs.py) einbeziehen.
   Keine Zugangsdaten, API-Schlüssel, Speicherpfade oder SMTP-Konfiguration ausgeben.
5. Exportverlauf vom [P5-Verlauf](buchhaltung.md#fehler-und-verlauf) unterscheidbar
   machen. Prüfen, dass abgebrochene Abrufe keine temporären Pakete hinterlassen.
   Mandantentrennung, Rechteentzug und große Bestände unabhängig von der
   Seitengröße der Belegübersicht testen.
6. Offline-Prüfer ohne Datenbank, Dienst oder Netzwerk testen. Unzulässige
   ZIP-Pfade, Duplikate, zusätzliche oder fehlende Dateien, falsche Summen,
   defekte Referenzen und abweichendes XML ablehnen. Prüfsummen im Paket
   zeigen interne Konsistenz. Einen kompletten Austausch des Pakets erkennt
   der Empfänger erst mit einem unabhängig geschützten Vergleichswert.
   Den Tabellenimport unabhängig vom Prüfwerkzeug nachweisen.
