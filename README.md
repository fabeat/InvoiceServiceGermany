# Invoice Service Germany

Ein eigenständiger Python-Dienst mit FastAPI für Rechnungsprozesse in Deutschland.
Externe Dienste und Agents nutzen die [versionierte API](docs/vertraege.md).
Für die Arbeit im Terminal und im Agenten stehen die [CLI](docs/cli.md)
und der [offizielle LLM-Skill](.agents/skills/invoice-service-germany/SKILL.md)
zur Verfügung. Die optionale Oberfläche eignet sich zur technischen Prüfung und für die
eigenständige Rechnungsstellung im Alltag.

**Stand P4.6 · Entwicklungsfassung.** Der Dienst verarbeitet flüchtige Vorschauen,
stellt ZUGFeRD-Rechnungen und Vollstornos aus und archiviert die geprüften
Originale wahlweise lokal oder in S3. Er arbeitet mit SQLite, MariaDB oder MySQL. Eine optionale deutsche
Oberfläche hinter Tinyauth und vier Typst-Vorlagen mit wählbarer Akzentfarbe sind integriert.
[PDF- und Bildanlagen](docs/anlagen.md) erscheinen in Vorschau und Rechnung
als zusätzliche Seiten. Die ausgegebenen Dateien stehen einmal im ZUGFeRD-XML.
JPG, JPEG und PNG bleiben standardmäßig bytegenau erhalten. HEIC und HEIF
werden immer als JPG ohne Quellmetadaten ausgegeben.
Nummer, geprüfte PDF mit XML und gegebenenfalls Archivauftrag werden gemeinsam gespeichert.
Den [E-Mail-Versand](docs/versand.md) schaltet jedes Unternehmen mit eigenem
SMTP-Zugang oder einer optionalen globalen Verbindung frei.
Der Prüfungsexport folgt im weiteren Verlauf von P4. Eigene Vorlagen folgen erst nach P4.
Umfang und Abnahme beschreibt der [P4-Plan](docs/p4.md).
Nur synthetische Testdaten verwenden. Eine GoBD-Freigabe steht aus.

## Installation

[Docker Compose oder native Python-Installation](docs/installation.md) beschreibt
Start, Datenverzeichnis, Datenbankwechsel vor der Einrichtung und die optionale
[Oberfläche hinter Tinyauth](docs/installation.md#oberfläche-hinter-tinyauth).
Die API startet standardmäßig ohne Oberfläche.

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

## Archiv je Unternehmen

Standard ist das lokale Archiv. Optional ist [S3 mit Object Lock](docs/archiv.md) möglich. Bei `disabled` übernimmt der Client die
Archivierung. Die Originale bleiben abrufbar. Die erste gespeicherte Rechnung
sperrt die Wahl, auch wenn die Archivierung noch läuft. Vorschau und
Validierungsfehler sperren sie nicht. Die Betreiber-CLI verwendet die
Archivversion aus dem ersten Befehl für den zweiten.

```bash
uv run invoices get-archive "$ISSUER_ID"
uv run invoices set-archive "$ISSUER_ID" local --version 1
```

[API-Vertrag](docs/vertraege.md#archivwahl-je-unternehmenskonto) ·
[UI-Berechtigung](docs/oberflaeche.md#archivwahl) ·
[Upgrade mit bestehendem Archiv](docs/entwicklung.md#umstieg-auf-die-archivwahl)

## Vorlagen und Oberfläche

Jede Position hat eine Bezeichnung (`description`) und kann eine zusätzliche
Beschreibung (`details`) enthalten. Sie steht direkt unter der Bezeichnung und
wird auch ins ZUGFeRD-XML übernommen. Der [Beispielauftrag](docs/vertraege.md#beispielauftrag-für-vorschau-und-ausstellung)
zeigt beide Felder. Alle vier Vorlagen zeigen in Vorschau, Rechnung und
Storno die aktuelle Seite und die Seitenzahl, etwa „Seite 1 von 3“.

Über den Firmennamen öffnen Sie die Einstellungen für Ausstellerprofil,
Archivierung und E-Mail-Versand. Im Profil speichern Sie die Rechnungsvorlage
und wählen die Akzentfarbe mit dem Farbwähler oder per Hex-Wert. Bei einer
neuen Rechnung können Sie die Gestaltung für diesen einen Beleg anpassen.

Ohne `template` übernehmen API, CLI und Oberfläche die Vorgabe des Ausstellers.
Ohne Profilvorgabe gilt `classic`. Für eine abweichende Rechnung wählen Sie
mit `template.id` eine der Vorlagen `classic`, `modern`, `minimal` oder `plain` aus.
**Schlicht** (`{"template": {"id": "plain"}}`) nutzt Arial, einen weißen
Hintergrund und einen freien Logobereich rechts oben. Für den Fließtext sind
10,5 pt vorgesehen, für Titel und Gesamtbetrag 15 pt. Bei sehr breiten Zahlen
werden die Tabellenspalten angepasst und die Zahlen bei Bedarf verkleinert.
Für Zeichen, die der installierten Arial fehlen, greift der Dienst auf die
mitgelieferte Liberation Sans zurück. Ohne Arial gilt das für den ganzen Beleg.
Die [Schriftkonfiguration](docs/entwicklung.md#schrift-für-schlicht) gilt für
Vorschau, Rechnung und Storno.

Mit `"template": {"id": "modern", "accent": "#203C68"}` erhält eine einzelne
Rechnung die Vorlage Modern mit marineblauem Akzent. Auch die bisherigen
[Farbnamen](docs/vertraege.md#gestaltung) bleiben gültig.
Die Freigabe bindet die gewählte Vorlage und Farbe. Ein Update der Vorlagendateien
allein erfordert keine neue Bestätigung. Bei der Ausstellung gilt die aktuelle Fassung.
Die Server-API und die Oberfläche
verwenden dieselben Berechnungen, Dokumentprüfungen und Archivfunktionen.
Hochgeladener Typst-Code wird nicht ausgeführt.

Die [optionale Oberfläche mit Tinyauth](docs/oberflaeche.md) bietet eine
Belegliste mit Suche, die Rechnungseingabe mit Vorschau und eine Detailansicht
mit kopierbarer Beleg-ID, Downloads und Vollstorno. Das Ausstellerprofil und
das Logo lassen sich mit der Zusatzberechtigung `manage_issuer` pflegen.
Die UI bleibt ohne Aktivierung ausgeschaltet.
Ein [Caddyfile](examples/Caddyfile) zeigt die Proxy-Konfiguration.
FastAPI liefert HTML, Vanilla CSS und JavaScript direkt aus. Der
[Frontend-Überblick](docs/frontend.md) beschreibt Bedienung und Abnahme. Die [Entwicklungsanleitung](docs/entwicklung.md)
beschreibt die lokalen Prüfungen und GitHub Actions.

## Ausstellung ausprobieren

Mit `just workflow-check` den gesamten Ablauf mit synthetischen Beispielen
in einer isolierten Testumgebung prüfen. Das umfasst auch die Wiederholung
von Aufträgen, den Originalabruf und das Vollstorno. Der SMTP-Transport wird
simuliert. `just proof` erzeugt zusätzlich Testbelege unter `data/demo/`.

Die [Anleitung zur CLI](docs/cli.md#vom-entwurf-zum-original) führt am
laufenden Dienst durch die bestätigte Ausstellung. Die REST-Aufrufe und
Ergebnisse beschreibt der [API-Vertrag](docs/vertraege.md#api).

Pro Aussteller und neuem Auftrag einen eindeutigen `Idempotency-Key`
wählen. Bei Zeitüberschreitung denselben Schlüssel, Inhalt, Zielbeleg und
ggf. Vorschau-Fingerabdruck erneut senden. Eine abweichende Wiederholung
ergibt HTTP 409. Ein Vollstorno erhält eine eigene Nummer und verweist auf
das Original. Die API weist die Gegenbuchung mit negativen Summen aus.
Der Beleg verwendet positive Beträge mit CII-Typ 381. Für eine korrigierte
Neuausstellung `replaces_invoice_id` auf die ID der stornierten Rechnung setzen.

## Schnittstelle

Der Schlüssel im Header `X-API-Key` legt den Aussteller fest. Für Änderungen
einen separaten Schlüssel mit `--scope issuer:write` erstellen. Schreibzugriff
liefert das geänderte Profil zurück. Auch Vorschauen enthalten die sichtbaren
Ausstellerdaten. Schlüssel nur an entsprechend berechtigte Personen ausgeben.
Widerruf über `uv run invoices revoke-key "$DIGEST"`.

| Route | Recht | Funktion |
| --- | --- | --- |
| `GET /v1/issuer` | `issuer:read` | Profil, aktuelle Version und Logo-Status |
| `PATCH /v1/issuer` | `issuer:write` | Geänderte Felder als JSON, z. B. `{"payment_terms_days": 30}` |
| `PUT /v1/issuer/logo` | `issuer:write` | Einzelnes PNG als Binärdaten, maximal 1024 × 1024 Pixel und nach Normalisierung 60 KiB |
| `POST /v1/invoices/preview` | `invoice:preview` | [JSON-Beispiel](examples/invoice.json) als PDF mit Entwurfsvermerk |
| `POST /v1/invoices` | `invoice:issue` | [Ausstellen](schemas/issue.v1.json) und archivieren |
| `GET /v1/issuer/archive` und `PUT /v1/issuer/archive` | `archive:manage` | Archivwahl lesen und vor der ersten Rechnung ändern |
| `GET /v1/invoices` | `invoice:read` | Liste mit `cursor`, `limit`, `start`, `end`, `number`, `reference` und `status` |
| `GET /v1/invoices/{id}` | `invoice:read` | Status, Summen, Bezüge und SHA-256 |
| `GET /v1/invoices/{id}/pdf` oder `/xml` | `invoice:read` | Gesichertes Original bzw. eingebettetes XML |
| `POST /v1/invoices/{id}/cancellations` | `invoice:cancel` | [Vollstorno mit Grund](schemas/cancellation.v1.json) |
| `GET /v1/issuer/smtp` und `PUT /v1/issuer/smtp` | `smtp:manage` | E-Mail-Zugang des Unternehmens |
| `GET /v1/invoices/{id}/deliveries` und `POST /v1/invoices/{id}/deliveries` | `invoice:send` | Versandverlauf und neuer Versandauftrag |

Änderungen an Profil und Logo erwarten die aktuelle Nummer im Header `X-Issuer-Version`.
Veraltete Versionen ergeben HTTP 409. Eine Vorschau liefert
`X-Preview-Fingerprint`. Wird dieser Header erneut gesendet, erkennt der Dienst
Änderungen an Auftrag, Ausstellerfassung, Logo, Datum oder Beträgen und meldet
409. Der Fingerabdruck ist kein Berechtigungsnachweis. Das Datum richtet sich
nach Europe/Berlin. Anfragen sind auf 256 KiB begrenzt.

Der Dienst unterstützt inländische EUR-Leistungen mit Nettopreisen in
Cent, Stunden oder Stück und bis zu vier Nachkommastellen der Menge. Die
Steuerkategorie ist für alle Positionen identisch zum Aussteller. `standard`
rechnet ab 2007 mit 19 %, im zweiten Halbjahr 2020 mit 16 %. Zeiträume über
diese Satzwechsel oder vor 2007 werden bei Regelbesteuerung zurückgewiesen.
`small_business` verwendet den Hinweis auf § 19 UStG. Der Dienst prüft die
Berechtigung zur Steuerbefreiung und den Leistungszeitpunkt nicht selbst.

[OpenAPI 3.1](schemas/openapi.v1.json) · [Auftrag](schemas/invoice.v1.json) ·
[Aussteller](schemas/issuer.v1.json) · [Prüfungen und Betrieb](docs/entwicklung.md)

## Weiterentwicklung

- [Umsetzung, Reihenfolge und Abnahme](docs/umsetzung.md)
- [P4-Plan mit Entscheidungen und Abnahmekriterien](docs/p4.md)
- [Schnittstellen](docs/vertraege.md)
- [Arbeitspakete für Codex](docs/agenten.md)
- [Entwicklungs-Skill für Umsetzung und separate Durchsicht mit Luna](.agents/skills/luna-implement-review/SKILL.md)
- [Konventionen für Beiträge](AGENTS.md)

## Lizenz

[MIT](LICENSE). Die Lizenzen der Werkzeuge und der eingebetteten Ressourcen
gelten unabhängig davon.
