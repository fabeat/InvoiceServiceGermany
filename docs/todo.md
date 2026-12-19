# Offene Aufgaben

## 1. P5 – Buchhaltungsexport je Unternehmen

[Abgestimmter Umfang und Abnahme](buchhaltung.md)

- [x] P5.1 Vertrag, Kalendergrenzen, Ausstellerfilter und Belegbezüge.
- [x] P5.2 Austauschbares Ausgabeformat mit ZIP, CSV, Manifest und optionalem XML.
- [x] P5.3 Originalprüfung, vollständige Fehlerliste und Exportverlauf.
- [x] P5.4 REST, generierte Referenz, CLI und LLM-Skill.
- [x] P5.5 Deutsche Oberfläche mit Zusammenfassung, Download und Verlauf.
- [x] P5.6 Integration, Abdeckung, Stichproben und unabhängige Durchsicht.

### P5 – Korrekturen aus der Durchsicht

- [x] Bei gleichzeitig laufenden Exporten nach Auswahlzeit und eindeutiger
  Kennung sortieren und den Cursor an diese Reihenfolge binden.
- [x] Bei einer offenen Archivierung auch über die Oberfläche alle weiteren
  Originale prüfen und die vollständige Liste der Probleme anzeigen.
- [x] Steuer und Positionsbeträge auf Widersprüche im gespeicherten
  Belegstand prüfen. Bei Abweichungen die Ausgabe blockieren.
- [x] Beim Vollstorno auch die stornierten Beträge und Positionen mit dem
  ursprünglichen Beleg vergleichen, selbst über Zeiträume hinweg.

- [x] PDF und ZUGFeRD-XML auch ohne separate XML-Ausgabe prüfen.
- [x] Bei einem defekten Belegstand zusätzlich prüfbare Dateifehler melden.

Später separat entscheiden über DATEV XML Online, DATEV-Buchungsstapel,
ZIP-Verschlüsselung und automatische Erstellung oder Zustellung.

## 2. Betriebs- und Prüfungsnachweise

- [x] Lokalen Dateizugriff härten und [Bestandsprüfung](archiv.md#lokalen-bestand-prüfen)
  mit Ereigniskette und Vergleich zu einem früheren Bericht bereitstellen.

- [ ] Den periodischen Buchhaltungsexport und den umfassenderen
  [Prüfungsexport](freigabe.md#export-und-wiederherstellung) auf eine
  gemeinsame, kontogebundene Belegauswahl und Integritätsprüfung stützen.
- [ ] Geschützte Ereignisnachweise, Verfahrensdokumentation, Aufbewahrung
  und unabhängige Bestandsprüfung gemäß [Freigabecheckliste](freigabe.md) abschließen.
- [ ] Wiederherstellung einschließlich Schlüsselversionen und Altbeständen
  praktisch nachweisen. Anbieterbedingungen und SMTP-Betrieb separat prüfen.
- [ ] Abgrenzung des Verschlüsselungsschutzes für die Originalkopie in der
  Datenbank, Sicherungen und exportierte Dateien im Betrieb festlegen.

## 3. Veröffentlichung

- [ ] Lizenzprüfung, Versionsabgleich und Prüfbericht aus der
  [Freigabecheckliste](freigabe.md#prüfbericht-und-veröffentlichung) abschließen.
- [ ] Migrationsanleitung und versioniertes Image mit dem geprüften Stand bereitstellen.

## 4. Weitere Randfälle prüfen

- [ ] Bildanlagen mit ICC-Profil und sehr große 16-Bit-PNGs prüfen.
- [ ] Wiederholte Ausstellung nach einem Profilwechsel mit impliziter und
  explizit gewählter Vorlage `classic` vergleichen.
- [ ] Beim Wechsel der Farbsteuerung ungültige Hex-Eingaben und bei weißer
  Akzentfarbe die Sichtbarkeit der Tabellenlinien prüfen.
