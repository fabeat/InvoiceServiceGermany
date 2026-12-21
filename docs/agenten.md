# Rollen und Dateigrenzen

Die Koordination arbeitet im Projektverzeichnis. Der
[Skill für Umsetzung und Durchsicht](../.agents/skills/luna-implement-review/SKILL.md) beschreibt den
Ablauf für abgegrenzte Luna-Aufträge mit unabhängiger Durchsicht. Die Rollen
stehen unter [`.codex/agents/`](../.codex/agents/).

## Verantwortung

Die Koordination verantwortet gemeinsame Verträge und Fixtures, Abhängigkeiten
und Lockdateien, CI, Migrationen, CLI, Konfiguration, API, Autorisierung,
Anwendungsfälle, Integration und Freigabe. Fehlende Verträge oder benötigte
Änderungen an gemeinsamen Dateien gehen an die Koordination.

Umsetzungsrollen bearbeiten nur die jeweils zugewiesenen Dateien und liefern
Tests mit. Die Koordination grenzt Schreibpfade und Abhängigkeiten vor dem
Auftrag ab und weist überlappende Pfade nicht gleichzeitig zu. Jede Rolle
bearbeitet höchstens einen Auftrag zugleich. Änderungen, tatsächlich
ausgeführte Prüfungen, Ergebnisse und offene Punkte werden zurückgemeldet.

| Rolle | Möglicher Schreibbereich |
| --- | --- |
| [invoice_core](../.codex/agents/invoice_core.toml) | `src/invoices/domain/`, `tests/domain/` |
| [invoice_store](../.codex/agents/invoice_store.toml) | `src/invoices/persistence/`, `tests/persistence/` |
| [invoice_docs](../.codex/agents/invoice_docs.toml) | `src/invoices/documents/`, `tests/documents/` |
| [invoice_archive](../.codex/agents/invoice_archive.toml) | `src/invoices/archive/`, `tests/archive/` |
| [invoice_ui](../.codex/agents/invoice_ui.toml) | `src/invoices/ui/`, `tests/ui/` |
| [invoice_qa](../.codex/agents/invoice_qa.toml) | `tests/acceptance/` |
| [invoice_review](../.codex/agents/invoice_review.toml) | Nur lesend |

Bis zu drei parallele Unteraufträge sind empfohlen. Die konkreten Dateien
und Abnahmekriterien legt der jeweilige Auftrag fest. Tests nutzen synthetische Daten und isolierte
Speicher. Keine produktiven Daten, externen Validierungsdienste oder echten
Retentionssperren einsetzen.

## Durchsicht und Freigabe

Nach Umsetzung und Integration prüft eine unabhängige Rolle den zugewiesenen
Änderungsbereich. Sie meldet konkrete Befunde auf Deutsch mit Schweregrad,
Datei und Zeile, Fehlerfall, Auswirkung und Korrekturvorschlag. Sie nennt den
geprüften Umfang und offene Prüfungen. Die Koordination prüft kritische
Stellen stichprobenartig und validiert die Befunde. Bei Umsetzungsaufträgen
behebt sie eindeutige Fehler im vereinbarten Umfang ohne Rückfrage oder
beauftragt damit die zuständige Umsetzungsrolle. Ändert sich das vereinbarte
Verhalten oder ist die Lösung unklar, klärt sie diesen Punkt vorab mit dem
Menschen. Erteilte Freigaben gelten weiter. Jede Korrektur wird getestet und
unabhängig nachgeprüft. Rein lesende Aufträge bleiben auf die Prüfung und
den Bericht beschränkt.

Vor der Freigabe den vollständigen CI-Umfang aus
[Entwicklung und Prüfung](entwicklung.md) ausführen. Dazu gehören
Vertragsabgleich, Formatierung, Lint, Typprüfung, Semgrep und Tests. Die
Python-Zeilenabdeckung muss insgesamt und auf neuen Zeilen jeweils mindestens
90 % erreichen. Fehlgeschlagene oder nicht mögliche Prüfungen und offene
Entscheidungen im Prüfbericht festhalten. Die [Freigabecheckliste](freigabe.md) nennt die
betrieblichen Nachweise.
