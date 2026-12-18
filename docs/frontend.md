# Frontend ohne Build-Schritt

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

## Vorschlag für die nächsten Schritte

Die folgenden Punkte sind Planungsannahmen. Reihenfolge, Anordnung der Vorschau
und Berechtigung zur Profilpflege sind noch offen.

### 1. Rechnungen im Alltag erfassen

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

### 2. Ausstellerprofil und Logo

Eine optionale Einstellungsseite bearbeitet den eigenen Aussteller mit Anschrift,
Steuerdaten, Zahlungsziel, Bankverbindung und Logo. Vorab klären, ob dafür eine
eigene Berechtigung nötig ist. Die bisherige Rolle `editor` berechtigt zur
Rechnungsausstellung. Sie erhält durch diesen Plan keine neuen Schreibrechte.

Die UI-Routen in `src/invoices/ui/__init__.py` sollen dieselben Anwendungsfälle
wie die API nutzen. Gemeinsame Änderungen dafür gegebenenfalls aus
`src/invoices/api.py` auslagern. Versionskonflikte sichtbar machen und
keine fremde Änderung überschreiben. Ein Profilwechsel verändert keinen
ausgestellten Beleg. Eine offene Rechnung muss erneut geprüft werden.

Abnahme in `tests/acceptance/test_ui.py` und `tools/browser.mjs` mit zwei
Ausstellern, fehlenden Berechtigungen, paralleler Profiländerung, ungültigem
Logo und unverändertem Original nach einem Logowechsel.

### 3. Wiederkehrende Arbeit vereinfachen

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
