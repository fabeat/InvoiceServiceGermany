# Codex-Aufträge für die Implementierung

Die Arbeit wird aus dem Wurzelverzeichnis dieses Projekts koordiniert.
Die TOML-Dateien unter [`.codex/agents/`](../.codex/agents/) definieren sechs
Rollen für die Umsetzung und eine für die unabhängige Durchsicht. Für kleine,
klar begrenzte Pakete ist `gpt-6-luna` mit
`model_reasoning_effort = "high"` voreingestellt. Ein stärkeres Hauptmodell
entscheidet über die gemeinsamen Verträge, übernimmt die Integration und prüft
kritische Ergebnisse. Wenn das Modell in einem anderen Konto fehlt, die
TOML-Dateien anpassen. Modell und Aufwand sind je Rolle fest eingetragen.

[Codex dokumentiert die Rollen und Modellprioritäten hier](https://learn.chatgpt.com/docs/agent-configuration/subagents).
Dateigrenzen sind Arbeitsabsprachen. Die Unteragenten erben die Berechtigungen
der Hauptsitzung. Keine echten Geheimnisse oder Belegdaten bereitstellen.

## Verantwortlichkeiten

Der Hauptagent besitzt das Projektgerüst, alle gemeinsamen Verträge und Fixtures,
Abhängigkeiten und Lockdateien, CI, Migrationen, CLI, Konfiguration, API,
Autorisierung, Anwendungsfälle und die Freigabe. Unteragenten implementieren
jeweils einen abgegrenzten Teil und dessen Tests. Neue Abhängigkeiten oder
Vertragsänderungen beim Hauptagenten anfordern.

| Rolle | Schreibbereich unter `src/invoices/` | Tests | Konkrete Aufgabe je Auftrag |
| --- | --- | --- | --- |
| [invoice_core](../.codex/agents/invoice_core.toml) | `domain/` | `tests/domain/` | A1 Berechnung, B1 Stornowerte |
| [invoice_store](../.codex/agents/invoice_store.toml) | `persistence/` | `tests/persistence/` | A2 Aussteller, B2 Reservierung, C1 Wiederanlauf |
| [invoice_docs](../.codex/agents/invoice_docs.toml) | `documents/` | `tests/documents/` | A3 Vorschau, B3 Endprodukt, C2 Vorlagen |
| [invoice_archive](../.codex/agents/invoice_archive.toml) | `archive/` | `tests/archive/` | C3 lokale Ablage, D1 Object Lock (nach P4.3 verschoben) |
| [invoice_ui](../.codex/agents/invoice_ui.toml) | `ui/` | `tests/ui/` | D2 optionale UI |
| [invoice_qa](../.codex/agents/invoice_qa.toml) | keine | `tests/acceptance/` | D3 Abnahme über die API |

## Unabhängige Durchsicht

Nach abgeschlossener Implementierung und Integration prüft
[invoice_review](../.codex/agents/invoice_review.toml) den benannten
Commit-Bereich. Pro Agent einen Bereich und konkrete Dateien zuweisen.
Zugriffsgrenzen, Dokumente und Browserabläufe können unabhängig geprüft
werden. Die Reviewer ändern keine Dateien. Die koordinierende Instanz
prüft die gemeldeten Fälle und stellt sie zur Entscheidung vor. Änderungen
aufgrund der Durchsicht erfolgen erst nach Freigabe durch den Menschen.

## Reihenfolge

Maximal drei Unteragenten gleichzeitig als Projektvorschlag. Am Ende jeder
Runde prüft der Hauptagent den Diff, führt die passenden Tests aus und
integriert die Ergebnisse, bevor abhängige Pakete starten. Keine zwei
Arbeitsaufträge gleichzeitig derselben Rolle geben. Ein fehlender Vertrag
geht an den Hauptagenten zurück.

## Bisherige Pakete für P0 bis P3

Die folgenden Aufträge dokumentieren die bisherige Aufteilung. Für neue
Arbeit gilt der [P4-Plan](p4.md) mit dem Ablauf unten.

### Ursprünglicher Startauftrag für den Hauptagenten

> Lies AGENTS.md, docs/umsetzung.md und docs/vertraege.md. Implementiere P0
> im eigenständigen Projekt. Lege die gemeinsamen Verträge, Referenzfälle,
> Testbefehle und die CI-Matrix an. Erzeuge und prüfe einen echten synthetischen
> ZUGFeRD-Beleg. Berichte über eingesetzte Validatoren, Versionsstände und
> Restlücken. Starte erst nach bestandener P0-Abnahme die drei Rollen
> invoice_core, invoice_store und invoice_docs parallel für A1, A2 und A3
> gemäß docs/agenten.md. Integriere die Vorschau aus P1 und führe ihre
> Abnahmetests aus. Beende die Arbeit nach P1 mit einem Prüfbericht.

### Runde A · Voraussetzung P0

- **A1** — Rechne den Beispielauftrag sowie einen Fall mit steuerbefreitem
  Kleinunternehmer und einen Rundungsfall. Ungültige Kategorien ablehnen.
- **A2** — Speichere neue Ausstellerfassungen und lade die exakte Version
  einschließlich Logo-Referenz. Teste fremde IDs und konkurrierende Änderungen.
- **A3** — Erzeuge aus dem freigegebenen Beispiel eine flüchtige Classic-Vorschau
  mit Entwurfsvermerk. Teste lange Eingaben und das Aufräumen nach Fehlern.

**Integration P1** — Hauptagent verbindet die CLI, Mandantenrechte und den
Vorschau-Endpunkt. Gleiche Eingabe und Stammdaten ergeben den gleichen
Prüffingerabdruck. Geänderte Stammdaten verhindern eine veraltete Freigabe.

### Runde B · Voraussetzung P1

- **B1** — Neutralisiere das Original je Steuergruppe exakt einmal. Teste auch
  bereits gerundete Werte, ohne nach aktuellen Steuersätzen neu zu rechnen.
- **B2** — Reserviere Auftrag und Nummer atomar. Teste zeitgleiche Erstanlage,
  Wiederholung, veränderten Inhalt, Jahreswechsel und zwei Aussteller auf allen
  drei Datenbanken.
- **B3** — Überführe den P0-Nachweis in den Dokumentadapter für Rechnung und
  Vollstorno. Prüfe extrahiertes XML, PDF/A, Profilregeln und abweichende Werte.

**Integration** — Hauptagent prüft Belegtyp, Vorzeichen und Konkurrenzverhalten
und verbindet die Ergebnisse bis zur validierten Datei. Noch keine Auslieferung.

### Runde C · Voraussetzung integrierte Runde B

- **C1** — Sichere Original, Hash und Archivauftrag gemeinsam. Teste konkurrierende
  Jobübernahme sowie Abbruch vor und nach Commit.
- **C2** — Ergänze Modern und Minimal zum freigegebenen Classic-Layout. Teste
  Seitenumbrüche und Pflichtfelder. Eigene Vorlagen als separaten Folgeauftrag
  erst nach Prüfung der Isolationsgrenzen behandeln.
- **C3** — Implementiere lokale, atomare Ablage und Quittung. Prüfe Hash,
  Wiederholung, Pfadgrenzen und Kollisionen. Niemals bestehende Originale ersetzen.

**Integration P2** — Hauptagent erstellt Status- und Abrufwege sowie den
Stornoablauf. Neustart vor Archivquittung simulieren. Vor Ausgabe das
Original gegen die Quittung prüfen.

### Runde D · Voraussetzung P2 und geprüfte Authentifizierungsgrenze

- **D1** — Die S3-Arbeit wurde nach P4.3 verschoben. Dort den Adapter und
  simulierte Vertragsprüfungen für Version, Sperrfrist, Löschmarker und Timeout
  umsetzen. Eine tatsächliche Anbieterprüfung getrennt dokumentieren.
- **D2** — UI schrittweise umsetzen. Zuerst Liste und Detail, danach Eingabe mit
  Vorschau. Die externe Identitätsprüfung und Rollen liefert der Hauptagent.
  Teste deaktivierte Routen und verweigerte Zugriffe.
- **D3** — Unabhängig über HTTP die Ausstellergrenze, parallele Ausstellung,
  erneute Zustellung eines Auftrags und Vollstorno prüfen. Keine Produktänderungen.

**Abschluss P3** — Der Hauptagent integriert die Proxy-Anbindung mit Tinyauth.
Eigene Vorlagen folgen erst nach P4. Die geplanten Betriebs- und
Freigabearbeiten stehen in [P4](p4.md).

## Umsetzung und Durchsicht für P4

- Der Hauptagent übernimmt die gemeinsamen Verträge, die Integration und die
  Freigabe. Er weist für jedes Paket die unten genannten Pfade und die
  Abhängigkeiten zu. Bestehende P2/P3-Verträge bleiben bis zu ihrer gezielten
  Änderung und Abnahme gültig.
- Jedes abgegrenzte Paket wird mit `gpt-6-luna` und hohem Denkaufwand
  umgesetzt. Produktionscode und zugehörige Tests entstehen gemeinsam.
  Derselbe Agent bearbeitet keine zwei Aufträge gleichzeitig.
- Nach der Integration prüft ein unabhängiger Luna-Agent das jeweilige Paket
  und dessen Änderungen. Die Durchsicht bleibt lesend und meldet konkrete
  Befunde mit Datei, Zeile und nachvollziehbarem Fehlerfall. Der Hauptagent
  prüft kritische Stellen stichprobenartig und bewertet die Befunde. Eine
  Behebung von Durchsichtsbefunden braucht die Freigabe des Menschen.
- Der Hauptagent führt die passenden Prüfungen aus und prüft vor der Freigabe
  den vollständigen CI-Umfang einschließlich Vertragsabgleich, Formatierung,
  Lint, Typprüfung, Semgrep und Tests. Die Python-Zeilenabdeckung und die
  Abdeckung neuer Zeilen müssen mindestens 90 % erreichen. Ergebnisse, tatsächlicher Prüfumfang und offene
  Punkte werden je Paket festgehalten. Für Speicherprüfungen nur synthetische
  Daten und isolierte Speicher verwenden. Keine echten Retentionssperren setzen.
- Abhängige Pakete starten erst nach Integration und Prüfung ihrer
  Voraussetzungen. Offene Sicherheits- und Konformitätsfragen bleiben bis
  zur Entscheidung sichtbar.

### Schreibbereiche für P4

Die Tabelle begrenzt die Arbeitspakete. Der Hauptagent teilt die konkreten
Dateien vor jedem Auftrag zu. Die Rollen behalten ihre bisherigen engeren
Schreibbereiche. Für weitere Pfade wird der Auftrag ausdrücklich passend
abgegrenzt. Gemeinsame Verträge, Migrationen, Abhängigkeiten, API-Anbindung
und CI bleiben beim Hauptagenten.

| Paket | Fachliche Schreibbereiche und Tests |
| --- | --- |
| P4.1 | `src/invoices/persistence/`, `src/invoices/documents/`, `tests/persistence/`, `tests/documents/`, `tests/acceptance/` und `tests/test_jobs.py`. Der Hauptagent integriert in `issuance.py`, `ledger.py`, `jobs.py` und `service.py`. |
| P4.2 | `src/invoices/persistence/`, `tests/persistence/` und kontobezogene Abnahmetests unter `tests/acceptance/`. Der Hauptagent integriert Profil, Konfiguration und gemeinsame Verträge. |
| P4.3 | `src/invoices/archive/`, `tests/archive/` und Archiv-Abnahmetests unter `tests/acceptance/`. Der Hauptagent integriert den Wiederanlauf in `jobs.py`. Hier liegt auch D1. |
| P4.4 | Versandadapter mit zugehörigen Tests unter `src/invoices/` und `tests/`. Der Hauptagent grenzt die neuen Dateien vorab ein und integriert Auftrag, Status und API. |
| P4.5 | CLI-Tests in `tests/test_cli.py`, Abnahmetests unter `tests/acceptance/` und Skill-Dokumentation unter `.agents/skills/`. CLI und API werden vom Hauptagenten integriert. |
| P4.6 | `src/invoices/ui/`, `tests/ui/`, `examples/`, Installationsbeispiele und Betriebsdokumentation unter `docs/`. Der Hauptagent grenzt Compose- und Installationsdateien vorab ein. |
| P4.7 | Export- und Wiederherstellungstests unter `tests/acceptance/`, Betriebs- und Prüfunterlagen unter `docs/`. Der Hauptagent integriert Export, Migration und Freigabe. |

## Format für weitere Einzelaufträge

> Starte die Rolle [Name] für [Paket-ID]. Bearbeite nur die genannten Pfade.
> Nutze die von P0 freigegebenen Verträge und synthetischen Beispiele.
> Prüfe den beschriebenen Fehlerfall. Melde geänderte Dateien, tatsächlich
> ausgeführte Tests, Ergebnisse und offene Abhängigkeiten zurück.
