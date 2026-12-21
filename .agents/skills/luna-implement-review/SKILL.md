---
name: luna-implement-review
description: "Koordiniert die Umsetzung abgegrenzter Entwicklungspakete mit Luna-Unteragenten und eine anschließende unabhängige, lesende Durchsicht. Für Entwicklungsaufträge an Invoice Service Germany mit Luna und separater Prüfung."
---

# Umsetzung mit Luna und unabhängige Durchsicht

Nutze diesen Ablauf für Entwicklungsaufträge mit gewünschter Luna-Umsetzung und anschließender separater Prüfung. Die koordinierende Instanz bleibt für Verträge, Integration und Freigabe verantwortlich.

## Auftrag vorbereiten

- Lies `AGENTS.md`, `docs/agenten.md` und die zum Auftrag passende Fachanleitung. Für die Veröffentlichung gilt `docs/freigabe.md`. Ziehe die betroffenen Verträge und Tests hinzu. Kläre offene fachliche Entscheidungen, bevor davon abhängige Pakete beginnen.
- Teile jedem Paket Ziel, Abnahmekriterien, konkrete Schreibpfade, Abhängigkeiten und relevante Verträge zu. Weise überlappende Schreibpfade nicht gleichzeitig zu. Gemeinsame Verträge, Migrationen, Abhängigkeiten, API-Anbindung und Integration bleiben bei der Koordination.
- Nutze für die Umsetzungsrollen `gpt-6-luna` mit hohem Denkaufwand. Prüfe, ob Modell und Aufwand tatsächlich auswählbar sind. Ist das nicht möglich, benenne die Einschränkung und kläre die Modellwahl, bevor du mit einem anderen Modell fortfährst.

## Umsetzen und integrieren

- Beauftrage getrennte Unteragenten mit jeweils einem abgegrenzten Paket samt Tests. Nutze die vorhandenen Rollen unter `.codex/agents/`, soweit sie zum Paket passen. Weise derselben Rolle nicht gleichzeitig zwei Aufträge zu.
- Die Unteragenten bearbeiten nur ihre Pfade und melden fehlende Verträge oder benötigte gemeinsame Änderungen zurück. Sie berichten geänderte Dateien, tatsächlich ausgeführte Tests, Ergebnisse und offene Punkte.
- Prüfe die Änderungen selbst, integriere sie und führe die passenden Tests aus. Starte abhängige Pakete erst nach Integration und Prüfung ihrer Voraussetzungen. Nutze ausschließlich synthetische Daten und isolierte Testumgebungen. Keine produktiven Daten, externen Validierungsdienste oder echten Retentionssperren.

## Unabhängig prüfen

- Starte erst nach abgeschlossener Umsetzung und Integration frische, separate Review-Unteragenten mit `gpt-6-luna` und hohem Denkaufwand. Kein Reviewer prüft eigene Umsetzung. Gib jedem den konkreten Änderungsbereich, die Dateien, Abnahmekriterien und einen Prüfschwerpunkt.
- Die Durchsicht bleibt lesend. Reviewer melden auf Deutsch konkrete Befunde mit Schweregrad, Datei und Zeile, nachvollziehbarem Fehlerfall, Auswirkung und Korrekturvorschlag. Sie nennen den tatsächlich geprüften Umfang und offene Prüfungen. Ohne belegten Fehler melden sie keine Befunde.
- Validiere jeden Befund als Koordination anhand des Codes, der vereinbarten Anforderungen und eines geeigneten Tests oder eines nachvollziehbaren Beispiels. Verwirf Fehlalarme mit kurzer Begründung.

## Bestätigte Befunde bearbeiten

- Bei einem Umsetzungsauftrag behebst du eindeutige Befunde im vereinbarten Umfang ohne Rückfrage selbst oder durch die zuständige Umsetzungsrolle, wenn das vereinbarte Verhalten erhalten bleibt. Das gilt auch für Folgebefunde. Bei einem ausdrücklich rein lesenden Auftrag meldest du nur die Ergebnisse.
- Ändert eine Korrektur das vereinbarte Verhalten oder bleibt unklar, was richtig ist, frage vor der Änderung gezielt nach. Nenne die Auswirkung und eine Empfehlung. Bearbeite unabhängige Punkte weiter. Bereits erteilte Freigaben gelten weiter.
- Sichere die Korrektur durch passende Regressionstests ab, führe die betroffenen Prüfungen erneut aus und lasse die geänderten Stellen unabhängig nachprüfen. Berichte über behobene und offene Befunde. Die Regeln für Veröffentlichung und Betrieb bleiben unverändert.

## Abschluss

Führe die passenden Prüfungen aus `docs/entwicklung.md` aus. Vor der Freigabe gehören dazu Vertragsabgleich, Formatierung, Lint, Typprüfung, Semgrep und Tests. Prüfe mindestens 90 % Python-Zeilenabdeckung insgesamt und auf den neuen Zeilen separat. Halte pro Paket den tatsächlichen Prüfumfang, Ergebnisse, nicht ausgeführte Prüfungen und offene Entscheidungen fest. Melde fehlgeschlagene oder nicht mögliche Prüfungen ausdrücklich. Eine erfolgreiche Simulation belegt keine Prüfung eines realen Anbieters.
