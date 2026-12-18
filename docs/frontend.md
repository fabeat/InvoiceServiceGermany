# Frontend ohne Build-Schritt

## Produktentscheidung vom 18.12.2026

Der typische Nutzer des Dienstes ist eine externe Anwendung oder ein Agent.
Sie integrieren die [versionierte API](vertraege.md) über
[OpenAPI](../schemas/openapi.v1.json) und [JSON Schema](../schemas/invoice.v1.json).
Alle Rechnungsprozesse bleiben mit abgeschalteter UI nutzbar. Neue fachliche
Funktionen erhalten zuerst einen maschinenlesbaren Vertrag, Beispiele und
Akzeptanztests. Die Browseroberfläche und die API teilen sich die Fachlogik.

Die optionale Oberfläche hat zwei Aufgaben. Entwickler können Integrationen
nachvollziehen, Aufträge als JSON prüfen und Fehler eingrenzen. Selbstständige
können nach der Ersteinrichtung ohne weitere Fachanwendung Rechnungen erstellen,
abrufen und stornieren. Für beides gilt die gleiche schlanke Bedienung.
Die Anmeldung bleibt extern. Die Ersteinrichtung per CLI bleibt vorerst bestehen.

## Ansichten

FastAPI liefert unter `/ui/` die Jinja-Vorlagen, CSS und JavaScript-Module
direkt aus dem Python-Paket. Es gibt keinen Bundler, kein CDN und keinen
Node-Prozess im Betrieb. Anmeldung und Rollen stehen in der
[Betriebsanleitung](oberflaeche.md).

| Ansicht | Funktionen |
| --- | --- |
| Belegliste | Suche nach Nummer oder Referenz, Statusfilter, Folgeseiten |
| Neue Rechnung | Formular oder JSON, Vorlagenwahl mit Akzentfarbe, flüchtige PDF-Vorschau, Bestätigung |
| Detail | Kopierbare ID, Referenz, Verarbeitungsstatus, PDF und XML, Vollstorno mit Begründung und Gegenbeleg |
| Ausstellerprofil | Anschrift, Steuerdaten, Zahlungsziel, Bankverbindung, PNG-Logo, Vorlage und Akzentfarbe |
| Archivierung und E-Mail-Versand | Separate Bereiche in den Ausstellereinstellungen mit eigenen Zugriffsrechten |

### P3.2 · Ausstellerprofil und Logo

`src/invoices/issuers.py` bündelt die Anwendungsfälle für API und UI. Die
Zusatzberechtigung `manage_issuer` ist standardmäßig deaktiviert. Seitenzugriff
und Änderungen prüfen das Recht serverseitig. Profil und Logo teilen sich
eine Versionsnummer. Bei Konflikten bleibt der eigene Stand zum Vergleich
sichtbar. Eine Änderung macht offene Freigaben ungültig und lässt vorhandene
Originale unverändert.

### P3.3 · Eingabe und Vorschau

Das Formular ist der Einstieg. Im JSON-Modus lässt sich der
[Beispielauftrag](../examples/invoice.json) direkt prüfen. Der Rückweg ins
Formular verlangt darstellbare Daten und die passende Steuerkategorie.
Positionen lassen sich per Tastatur hinzufügen. Feldhinweise führen zum
betroffenen Feld oder zur JSON-Eingabe.

Ab 1050 CSS-Pixeln stehen Formular und PDF nebeneinander. Darunter hat
die Vorschau einen eigenen Schritt mit Rückweg ohne Verlust der Eingabe.
Der Entwurf entsteht auf Anforderung. Änderungen verwerfen die Freigabe.
Die Ausstellung benötigt eine weitere Bestätigung.

### P3.4 · Technische Diagnose und Abnahme

Die Detailansicht zeigt die kopierbare Beleg-ID, die externe Referenz
und den Verarbeitungsstatus. Für bekannte Verarbeitungsfehler gibt es
deutsche Hinweise. Serverfehler bei Eingaben enthalten einen stabilen Code,
eine Vorgangs-ID und soweit zuordenbar das betroffene Feld und die Position.

- Die [HTTP-Tests](../tests/acceptance/test_issuer_ui.py) prüfen zwei
  Aussteller, Berechtigungen, parallele Änderungen, ungültige Logos,
  bytegleiche Originale und unveränderte Datenbank und Dateien nach Vorschauen.
  Sie vergleichen PDF-Text, Schrift und Positionen von API und UI für alle
  vier Vorlagen und prüfen die API auch bei ausgeschalteter Oberfläche.
- Die [Browserprüfung](../tools/browser.mjs) umfasst 320, 390 und 1366 Pixel,
  lange Positionen, Tastatur, Wechsel der Eingabeart, Fehlerfokus, Profil,
  Logo, Verlust der Antwort nach Ausstellung und Vollstorno. Die
  [Entwicklungsanleitung](entwicklung.md) beschreibt den lokalen Lauf.

### Spätere Optionen

Als spätere Option kann eine bestehende Rechnung eine neue Eingabe vorbelegen.
Empfänger und Positionen übernehmen. Belegnummer, Auftrags-ID, Belegverweise,
Leistungszeitraum und externe Referenz neu behandeln. Den neuen Auftrag erst
nach Prüfung ausstellen. Eine Kunden- oder Leistungskartei bleibt eine separate
Produktentscheidung.

## Grenzen

- Der Server berechnet Beträge und Steuern. Im Browser werden Eingaben erfasst
  und Serverergebnisse dargestellt. Alle Schreibvorgänge prüfen die Rolle und
  den Aussteller serverseitig.
- Keine API-Schlüssel, Entwürfe oder PDF-Inhalte im Web Storage. Für die
  Wiederaufnahme einer Ausstellung genügt der zufällige Auftragsschlüssel im Tab.
- Ein LLM-Client kann unabhängig von der UI das veröffentlichte JSON-Schema und
  die API verwenden. Für einen späteren Skill Vorschau und ausdrückliche
  Freigabe trennen und denselben Schlüssel bei Wiederholungen verwenden.
- Vor der Freigabe echten Login, Abmeldung und gesperrte Zugänge über den
  vorgesehenen Proxy prüfen. Die automatisierten Tests verwenden Testidentitäten.
