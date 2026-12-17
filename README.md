# Invoice Service Germany

Ein eigenständiger Python-Dienst mit FastAPI für Rechnungsprozesse in Deutschland.

**Stand P0/P1 · Entwicklungsfassung.** Der Server erzeugt flüchtige deutsche
PDF-Vorschauen für mehrere Aussteller. Eine synthetische ZUGFeRD-Referenz wird
separat validiert. Der Server stellt noch keine verbindlichen Rechnungen aus.
Nummerierung, Archiv, Storno und die optionale Oberfläche sind spätere Schritte.

## Lokal ausprobieren

Voraussetzungen sind uv und Python 3.14. uv kann Python bereitstellen. Alle
Kommandos im Projektverzeichnis ausführen. Die folgenden Beispiele nutzen
synthetische Daten und eine lokale SQLite-Datei unter `data/`.

```bash
uv sync --locked
uv run invoices migrate
uv run invoices create-issuer examples/issuer.json
```

Die zurückgegebene UUID als `ISSUER_ID` setzen. Der folgende Befehl zeigt
den Schlüssel einmalig und liefert den Hash zum späteren Widerruf.

```bash
uv run invoices create-key "$ISSUER_ID" --scope invoice:preview --scope issuer:read
uv run uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080
```

Im zweiten Terminal den Schlüssel als `INVOICE_KEY` bereitstellen. Keine
echten Schlüssel in Dateien, Shell-Historie oder Protokolle übernehmen.

```bash
curl --fail --silent --show-error \
  -H "X-API-Key: $INVOICE_KEY" -H "Content-Type: application/json" \
  --data-binary @examples/invoice.json \
  http://127.0.0.1:8080/v1/invoices/preview --output entwurf.pdf
```

Der Entwurf zeigt 32 Stunden zu 100,00 € netto, 608,00 € Umsatzsteuer und
3.808,00 € brutto. Nur der Client speichert die PDF-Datei. Der Dienst legt
weder eine Rechnung noch eine Nummer oder eine Entwurfszeile an.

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

Schreibvorgänge erwarten die aktuelle Nummer im Header `X-Issuer-Version`.
Veraltete Versionen ergeben HTTP 409. Eine Vorschau liefert
`X-Preview-Fingerprint`. Wird dieser Header erneut gesendet, erkennt der Dienst
Änderungen an Auftrag, Ausstellerfassung, Logo, Datum oder Beträgen und meldet
409. Der Fingerabdruck ist kein Berechtigungsnachweis. Das Datum richtet sich
nach Europe/Berlin. Anfragen sind auf 256 KiB begrenzt.

Die erste Vorschau unterstützt inländische EUR-Leistungen mit Nettopreisen in
Cent, Stunden oder Stück und bis zu vier Nachkommastellen der Menge. Die
Steuerkategorie ist für alle Positionen identisch zum Aussteller. `standard`
rechnet mit 19 %, `small_business` mit dem Hinweis auf § 19 UStG. Keine
automatische Prüfung des Steuerstatus oder historischer Steuersätze. Den Dienst
bis zur Produktionsfreigabe nur lokal mit Testdaten verwenden.

[OpenAPI 3.1](schemas/openapi.v1.json) · [Auftrag](schemas/invoice.v1.json) ·
[Aussteller](schemas/issuer.v1.json) · [Prüfungen und Betrieb](docs/entwicklung.md)

## Weiterentwicklung

- [Umsetzung, Reihenfolge und Abnahme](docs/umsetzung.md)
- [Geplante Schnittstellen](docs/vertraege.md)
- [Arbeitspakete für Codex](docs/agenten.md)
- [Konventionen für Beiträge](AGENTS.md)

## Lizenz

[MIT](LICENSE). Die Lizenzen der Werkzeuge und der eingebetteten Ressourcen
gelten unabhängig davon.
