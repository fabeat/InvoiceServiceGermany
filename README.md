# Invoice Service Germany

Invoice Service Germany ist ein eigenständiger FastAPI-Dienst für deutsche
ZUGFeRD-Rechnungen. Er erstellt flüchtige Vorschauen, stellt Rechnungen und
Vollstornos aus und archiviert die Originale je Unternehmen. Externe Dienste
und Agenten nutzen die REST-API. Für die Arbeit im Browser gibt es eine
optionale deutsche Oberfläche hinter Tinyauth.

**Entwicklungsfassung.** Nur synthetische Testdaten verwenden. Prüfungsexport
und GoBD-Freigabe stehen aus. Die [Freigabecheckliste](docs/freigabe.md)
beschreibt die offenen Nachweise.

## Dokumentation

| Aufgabe | Anleitung |
| --- | --- |
| Dienst einrichten | [Docker Compose oder Python](docs/installation.md) mit SQLite, MariaDB oder MySQL |
| Software anbinden | [API-Referenz](docs/api.md), [OpenAPI 3.1](schemas/openapi.v1.json) und [fachliche Abläufe](docs/vertraege.md) |
| Terminal oder Agent verwenden | [CLI](docs/cli.md) und [LLM-Skill](.agents/skills/invoice-service-germany/SKILL.md) |
| Rechnungen im Browser bearbeiten | [Anmeldung, Rechte und Bedienung](docs/oberflaeche.md) |
| Buchhaltung | [Monats-, Quartals- und Jahresexport](docs/buchhaltung.md) |
| Belege ergänzen | [PDF- und Bildanlagen](docs/anlagen.md) |
| Unternehmen konfigurieren | [Archivierung, S3 Object Lock und Verschlüsselung](docs/archiv.md) und [SMTP-Versand](docs/versand.md) |
| Entwickeln und aktualisieren | [Prüfungen, CI und Migrationen](docs/entwicklung.md) |

## Lokal ausprobieren

Voraussetzungen sind uv, Python 3.14 und ein POSIX-Dateisystem. Für die
Ausstellung außerdem Java und [veraPDF](docs/entwicklung.md) im Suchpfad. uv kann Python bereitstellen. Alle
Kommandos im Projektverzeichnis ausführen. Die folgenden Beispiele nutzen
synthetische Daten und eine lokale SQLite-Datei unter `data/`.
Bei Leerzeichen oder Sonderzeichen im Projektpfad für veraPDF ein
[anderes Installationsziel wählen](docs/installation.md#nativ-mit-uv).

```bash
uv sync --locked
bash tools/install-verapdf.sh "$PWD/.venv/vera"
export PATH="$PWD/.venv/vera:$PATH"
uv run invoices migrate
uv run invoices create-issuer examples/issuer.json
```

Die zurückgegebene UUID als `ISSUER_ID` setzen. Der folgende Befehl zeigt
den Schlüssel einmalig und liefert den Hash zum späteren Widerruf.

```bash
uv run invoices create-key "$ISSUER_ID" --scope invoice:preview --scope issuer:read \
  --scope invoice:issue --scope invoice:read --scope invoice:cancel
uv run uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080 --no-access-log --no-proxy-headers
```

Im zweiten Terminal den API-Schlüssel über die Umgebungsvariable
`INVOICE_KEY` geschützt bereitstellen. Der Client verwendet standardmäßig
den lokalen Dienst auf Port 8080. Die Vorschau liefert zusätzlich einen
Fingerabdruck für die Freigabe.

```bash
uv run invoices issuer
uv run invoices preview examples/invoice.json --output entwurf.pdf
```

Der Entwurf zeigt 32 Stunden zu 100,00 € netto, 608,00 € Umsatzsteuer und
3.808,00 € brutto und im Nummernfeld „Rechnungsnummer · VORSCHAU“.
Nur der Client speichert die PDF-Datei. Der Dienst legt
weder eine Rechnung noch eine Nummer oder eine Entwurfszeile an.

Vor der ersten Ausstellung die [Archivwahl](docs/archiv.md#archiv-über-die-betreiber-cli-wählen)
prüfen. Die erste gespeicherte Rechnung bindet das Unternehmen an Modus und
Ziel, auch wenn die Archivierung noch läuft. Standard ist das lokale Archiv.

## Vorlagen und Oberfläche

Über den Firmennamen öffnen Sie die Einstellungen für Ausstellerprofil,
Archivierung und E-Mail-Versand. Im Profil speichern Sie die Vorlage und
die Akzentfarbe. Der [Beispielauftrag](examples/invoice.json) zeigt, wie
sich die [Gestaltung](docs/vertraege.md#gestaltung) für einen Beleg anpassen
lässt. Alle vier Vorlagen zeigen die aktuelle Seite und die Seitenzahl,
etwa „Seite 1 von 3“. Eigene Typst-Vorlagen werden nicht ausgeführt.

**Schlicht** (`{"template": {"id": "plain"}}`) nutzt Arial, einen weißen
Hintergrund und einen freien Logobereich rechts oben. Für den Fließtext sind
10,5 pt vorgesehen, für Titel und Gesamtbetrag 15 pt. Bei sehr breiten Zahlen
werden die Tabellenspalten angepasst und die Zahlen bei Bedarf verkleinert.
Die [Schriftkonfiguration](docs/entwicklung.md#schrift-für-schlicht)
beschreibt die Einrichtung von Arial und die Ersatzschrift Liberation Sans.

## Ausstellung ausprobieren

Mit `just workflow-check` den gesamten Ablauf mit synthetischen Beispielen
in einer isolierten Testumgebung prüfen. Das umfasst auch die Wiederholung
von Aufträgen, den Originalabruf und das Vollstorno. Der SMTP-Transport wird
simuliert. `just proof` erzeugt zusätzlich Testbelege unter `data/demo/`.

Die [Anleitung zur CLI](docs/cli.md#vom-entwurf-zum-original) führt am
laufenden Dienst durch die bestätigte Ausstellung. Für Integrationen sind
[Wiederholung, Freigabe und Storno](docs/vertraege.md#api) beschrieben.

## Schnittstelle

Der Schlüssel im Header `X-API-Key` legt den Aussteller fest. Für Profiländerungen
einen separaten Schlüssel mit `--scope issuer:write` erstellen. Schreibzugriff
liefert das geänderte Profil zurück. Auch Vorschauen enthalten die sichtbaren
Ausstellerdaten. Schlüssel nur an entsprechend berechtigte Personen ausgeben.
Widerruf über `uv run invoices revoke-key "$DIGEST"`.

Mit `just export` entstehen API-Referenz und OpenAPI-Vertrag aus den
FastAPI-Routen und Pydantic-Modellen.

Lokal startet `just docs` nach der [Einrichtung](docs/installation.md) den
Dienst mit [Swagger UI](http://127.0.0.1:8080/docs) zum Ausprobieren und
[ReDoc](http://127.0.0.1:8080/redoc) zum Nachschlagen.
**Interaktive Aufrufe wirken auf die konfigurierte Datenbank.** Nur mit
Testunternehmen und für den Test bestimmten Schlüsseln ausprobieren.
[Zugriff und Betrieb der Dokumentation](docs/entwicklung.md#api-dokumentation).

## Fachlicher Umfang

Der Dienst unterstützt inländische EUR-Leistungen mit Nettopreisen in
Cent, Stunden oder Stück und bis zu vier Nachkommastellen der Menge. Die
Steuerkategorie ist für alle Positionen identisch zum Aussteller. `standard`
rechnet ab 2007 mit 19 %, im zweiten Halbjahr 2020 mit 16 %. Zeiträume über
diese Satzwechsel oder vor 2007 werden bei Regelbesteuerung zurückgewiesen.
`small_business` verwendet den Hinweis auf § 19 UStG. Der Dienst prüft die
Berechtigung zur Steuerbefreiung und den Leistungszeitpunkt nicht selbst.

[JSON-Schema für Aufträge](schemas/invoice.v1.json) ·
[JSON-Schema für Aussteller](schemas/issuer.v1.json)

[Offene Aufgaben und Buchhaltungsexport](docs/todo.md)

## Mitarbeit

- [Konventionen für Beiträge](AGENTS.md)
- [Agentenrollen und Zuständigkeiten](docs/agenten.md)
- [Entwicklungs-Skill für Umsetzung und separate Durchsicht mit Luna](.agents/skills/luna-implement-review/SKILL.md)

## Lizenz

[MIT](LICENSE). Die Lizenzen der Werkzeuge und der eingebetteten Ressourcen
gelten unabhängig davon.
