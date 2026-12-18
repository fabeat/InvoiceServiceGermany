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

## Stand P3.1

FastAPI liefert unter `/ui/` die Jinja-Vorlagen, eine CSS-Datei und ein
JavaScript-Modul aus dem Python-Paket aus. Es gibt keinen Bundler, kein CDN
und keinen Node-Prozess im Betrieb. Anmeldung und Rollen sind in der
[Betriebsanleitung](oberflaeche.md) beschrieben. Die API funktioniert auch
bei ausgeschalteter Oberfläche.

| Ansicht | Bereits verfügbar |
| --- | --- |
| Belegliste | Suche nach Nummer oder Referenz, Statusfilter, Folgeseiten |
| Neue Rechnung | Formular, JSON-Modus, Vorlagenwahl, flüchtige PDF-Vorschau, Bestätigung |
| Detail | Verarbeitungsstatus, PDF und XML, Vollstorno mit Begründung und Verweis auf den Gegenbeleg |

## Nächste Umsetzungsschritte

### 1. Ausstellerprofil und Logo bearbeiten

Die erste Erweiterung ist eine Einstellungsseite für den eigenen Aussteller.
Sie zeigt Anschrift, Steuerdaten, Zahlungsziel, Bankverbindung und Logostatus.
Ein berechtigter Nutzer kann die Daten ändern sowie ein PNG hinzufügen oder
ersetzen. Keine allgemeine Kunden- oder Mandantenverwaltung.

1. Die vorhandenen Anwendungsfälle für `PATCH /v1/issuer` und
   `PUT /v1/issuer/logo` aus `src/invoices/api.py` für die gemeinsame Nutzung
   herauslösen. Die bestehenden API-Verträge und Versionsprüfungen beibehalten.
2. In `src/invoices/ui/access.py` die Profilberechtigung regeln. **Offen**
   ist, wer Bank- und Steuerdaten ändern darf. Empfohlen ist eine explizite
   Zusatzberechtigung, die standardmäßig ausgeschaltet ist. Bestehende
   `editor`-Zugänge behalten damit ihren bisherigen Umfang.
3. In `src/invoices/ui/__init__.py` die Seite und geschützte Schreibwege
   ergänzen. Die UI nimmt bisher nur JSON bei Schreibzugriffen an. Einen
   PNG-Upload ausschließlich auf der Logoroute zulassen. Origin, CSRF,
   Ausstellerbindung, Größenlimit und Bildprüfung dort ebenfalls erzwingen.
4. Eine neue Jinja-Vorlage unter `src/invoices/ui/templates/` mit CSS und
   JavaScript ergänzen. Profil und Logo jeweils mit der gelesenen Version
   speichern. Nach Erfolg die neue Version übernehmen. Bei Konflikten
   Änderungen zur Prüfung anzeigen und keine fremden Werte überschreiben.

Abnahme in `tests/acceptance/test_ui.py`, `tests/ui/test_access.py` und
`tools/browser.mjs` mit zwei Ausstellern, fehlenden Berechtigungen, paralleler
Profiländerung und ungültigem Logo. Ein Profilwechsel macht eine offene
Vorschaufreigabe ungültig. Ausgestellte Originale bleiben bytegleich.

### 2. Formular und Vorschau nebeneinander

Das Formular bleibt der Einstieg. JSON ist über einen Umschalter erreichbar.
Beide Wege nutzen den gleichen Auftrag. Die Eingabe einer neuen Position
soll per Tastatur funktionieren. Bei ungültigen Werten führt der Fehlerhinweis
zum betroffenen Feld. Der JSON-Modus nennt Feld und Positionsnummer.

Auf breiten Bildschirmen steht die Vorschau neben dem Formular, sofern beide
lesbar bleiben. Auf schmalen Bildschirmen öffnet sie sich in einem eigenen
Schritt mit Rückweg ohne Verlust der Eingabe. Das PDF wird weiterhin erst
auf Anforderung erzeugt. Eine Änderung verwirft die Freigabe. Die verbindliche
Ausstellung bleibt eine gesonderte Aktion.

Betroffen sind `src/invoices/ui/templates/new.html`, `style.css`, `app.js`
und `tools/browser.mjs`. Abnahme mit Tastatur, 320, 390 und 1366 Pixel Breite,
langen Positionen, Wechsel zwischen Formular und JSON sowie einer Änderung
zwischen Vorschau und Bestätigung. Auch ohne PDF-Anzeige im Browser muss das
Öffnen der Vorschau möglich bleiben.

### 3. Technische Diagnose für Integrationen

Die Detailansicht soll eine kopierbare Beleg-ID, externe Referenz und den
Verarbeitungsstatus zeigen. Fehler erhalten einen stabilen Code, einen
verständlichen Feldhinweis und eine Vorgangs-ID. Beispielaufträge aus der
Dokumentation sollen im JSON-Modus direkt prüfbar sein. Eine Vorschau darf
weder eine Nummer reservieren noch einen Auftrag auslösen. Keine Rohprotokolle,
Authentifizierungsheader oder internen Fehlermeldungen ausgeben.

**Abnahme** mit demselben synthetischen Auftrag über API und UI. Empfänger,
Positionen, Nettobetrag, Steuer, Gesamtbetrag und Layout müssen übereinstimmen.
Bei ausgeschalteter Oberfläche laufen die API-Tests unverändert weiter.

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
