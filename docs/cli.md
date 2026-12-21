# Rechnungen mit CLI und LLM-Skill

Die [Plattformverwaltung](plattformen.md) verwendet die lokalen Betreiberbefehle
`create-platform`, `link-issuer`, `create-platform-key` und `revoke-key`.
Die folgenden Rechnungsbefehle erwarten einen Unternehmensschlüssel.
Für Aufträge mit Plattformschlüssel die HTTP-Schnittstelle verwenden.

Die Rechnungsbefehle von `invoices` sprechen mit derselben REST-API wie eine
externe Integration. Sie verwenden ausschließlich die Rechte eines API-Schlüssels.
Für die lokale Verwaltung von Ausstellern, Schlüsseln, Archiv und SMTP bleibt
die [Betreiber-CLI](../README.md#lokal-ausprobieren) mit Datenbankzugriff zuständig.

## Verbindung und Rechte

Nach `uv sync --locked` im Projekt `uv run invoices` verwenden. Bei aktivierter
virtueller Umgebung ist das Programm direkt als `invoices` verfügbar.

- `INVOICE_URL` bezeichnet den vertrauenswürdigen Ursprung des laufenden Dienstes
  ohne Pfad oder Zugangsdaten. Standard ist `http://127.0.0.1:8080`. HTTP ist
  nur für `127.0.0.1` und `[::1]` zulässig. Extern HTTPS mit gültigem Zertifikat
  verwenden. Der Client folgt keinen Weiterleitungen.
- `INVOICE_KEY` über einen geschützten Prozesskontext bereitstellen. Keine
  Schlüssel in Argumente, Konfigurationsdateien im Projekt oder Chat übernehmen.
  Vor dem ersten Auftrag und nach jedem Kontowechsel mit `invoices issuer`
  prüfen, für welches Unternehmen der Zugang eingerichtet ist.
- Für Agenten einen eigenen eingeschränkten Zugang verwenden. Betreiberbefehle,
  Datenbankzugang und SMTP-Geheimnisse getrennt halten. Für einen reinen
  Vorschauzugang genügen `issuer:read` und `invoice:preview`.

| Befehl | Benötigtes Recht | Ergebnis |
| --- | --- | --- |
| `issuer` | `issuer:read` | Profil mit Version und Logo-Status |
| `preview INPUT --output PFAD` | `invoice:preview` | Vorschau-PDF, SHA-256 und Fingerabdruck |
| `issue INPUT --fingerprint HASH --idempotency-key KEY --confirm` | `invoice:issue` | Ausstellungsauftrag mit ID und Status |
| `list-invoices [--limit N] [--cursor N]` | `invoice:read` | Belegliste mit `next_cursor` |
| `export summary --period ZEITRAUM` | `invoice:read` | Beleganzahl und Summen |
| `export accounting --period ZEITRAUM --output PFAD [--include-xml]` | `invoice:read` | [Buchhaltungs-ZIP](buchhaltung.md#abruf) und SHA-256 |
| `export history [--limit N] [--cursor N]` | `invoice:read` | Exportverlauf mit `next_cursor` |
| `status ID` | `invoice:read` | Status, Summen, Bezüge und SHA-256 |
| `download ID --format pdf --output PFAD` | `invoice:read` | Original und SHA-256, wahlweise `--format xml` |
| `cancel ID INPUT --idempotency-key KEY --confirm` | `invoice:cancel` | Vollstorno als neuer Beleg |
| `send ID INPUT --idempotency-key KEY --confirm` | `invoice:send` | Versandauftrag für ein ausgestelltes Original |
| `deliveries ID` | `invoice:send` | Versandhistorie des Belegs |

Für [PDF- und Bildanlagen](anlagen.md#cli) bei `preview` und `issue` dieselben
`--attachment ID=PFAD` in gleicher Reihenfolge mit Originalnamen und Originalbytes
angeben. Die [Anlagenanleitung](anlagen.md#darstellung-und-dateiinhalte)
beschreibt Konvertierung, Metadaten und Größenlimits.

`INPUT` ist der Pfad zur JSON-Datei oder `-` für die Standardeingabe.
Die maximale Größe beträgt 256 KiB. `ID` ist die UUID des Belegs. Zielpfade
für Dokumente müssen neu sein, ihr Verzeichnis muss existieren. Der Client
speichert Dateien mit privaten Zugriffsrechten und benötigt dafür ein
Dateisystem mit Unterstützung für harte Links.

## Arbeitsverzeichnis für Dateien

Die CLI liest und schreibt nur innerhalb des aktuellen Arbeitsverzeichnisses.
Ein Betreiber kann vor dem Start mit `INVOICE_FILE_ROOT` ein anderes bestehendes
Verzeichnis als absoluten Pfad vorgeben. Relative Pfade beziehen sich dann auf
dieses Verzeichnis. Absolute Pfade sind nur darin zulässig. Für
`INVOICE_FILE_ROOT` den physischen Pfad ohne `..` und ohne symbolische Links
in sämtlichen Verzeichniskomponenten verwenden. Auf macOS ist beispielsweise
`/private/tmp` der physische Pfad für `/tmp`. Die Dateigrenze gilt auch für
Anlagen, Ausstellerprofile und den Vergleichsbericht bei `check-archive`.

Für automatisierte Aufträge ein eigenes privates Verzeichnis mit den freigegebenen
Dateien verwenden. Die aufrufende Anwendung legt das Verzeichnis fest. Eingaben
aus einem Auftrag dürfen es nicht ändern. Die CLI lehnt `..`, symbolische Links
im Dateipfad und Eingabedateien mit mehreren harten Links ab. Ausgaben erscheinen
erst vollständig am Ziel und überschreiben keine vorhandene Datei.

Beim Umstieg bisher getrennte Eingabe- und Ausgabepfade unter einem gemeinsamen
privaten Verzeichnis zusammenführen. Das folgende Beispiel liest den Auftrag
und speichert den Entwurf im selben Verzeichnis.

```bash
INVOICE_FILE_ROOT=/srv/rechnungen/auftrag-42 invoices preview auftrag.json --output entwurf.pdf
```

## Eingaben lokal prüfen

`invoices check-input -- auftrag.json` benötigt weder API-Schlüssel noch
Datenbank. Es liest höchstens 256 KiB Nutzdaten als UTF-8-JSON-Objekt und
lehnt die Felder `email_to` und `replaces_invoice_id` auch mit leerem Wert
ab. Es gibt ausschließlich die SHA-256-Prüfsumme der unveränderten Dateibytes
als JSON mit dem Feld `sha256` zurück. Die Vorschau übernimmt die fachliche
Prüfung. Bei einem Fehler endet der Befehl mit Status 2 ohne Prüfsumme.

Für Anlagen und gesondert geprüfte Dateien berechnet
`invoices check-input --checksum-only -- beleg.pdf` nur die Prüfsumme.
Beide Varianten verwenden dieselbe Pfadprüfung wie die übrigen Dateibefehle.

Bei normalen Rechnungen kann die CLI die geprüfte Eingabe direkt beim
Versenden des Auftrags abgleichen. Dazu den Wert von `sha256` aus
`check-input` als `--input-sha256` an `preview` und `issue` übergeben.
Die CLI prüft die gelesenen Bytes vor dem Netzwerkzugriff. Bei Abweichungen,
`email_to` oder `replaces_invoice_id` bricht sie ab. Für die spätere Ausstellung
und eine Wiederholung den Wert der freigegebenen Vorschau aufbewahren.
Der Vorschaufingerabdruck bleibt zusätzlich erforderlich.

## Steuersätze je Position

`invoices issuer` zeigt die Profilvorgabe unter `profile.default_tax_rate`,
sofern sie gesetzt ist. In der JSON-Datei je Position `tax_rate` weglassen,
um diese Vorgabe zu übernehmen. Abweichungen wie `"tax_rate": "reduced"`
oder `"tax_rate": "5.5"` bleiben bei der Ausstellung Teil des Auftrags.
Für eine Vorschau mit mehreren Sätzen und einem Profil mit `tax_category`
gleich `standard` eignet sich folgender Aufruf.

```bash
invoices preview examples/invoice-mixed.json --output entwurf-gemischt.pdf
```

Der [Beispielauftrag mit Summen](vertraege.md#beispiel-mit-zwei-steuergruppen)
zeigt die Auswirkung des Profilstandards.

## Vom Entwurf zum Original

Der [Schnellstart](../README.md#lokal-ausprobieren) widerruft den temporären
Vorschauschlüssel am Ende. Für die folgenden Schritte einen eigenen
[Testzugang](installation.md#docker-compose) mit den oben genannten Rechten
einrichten und den Dienst starten.
Nach der Vorschau die PDF und die Ausstellerdaten prüfen. Den Wert von
`fingerprint` aus dem JSON-Ergebnis übernehmen. Vor dem bestätigten Aufruf
eine frische Kennung pro Vorgang wählen und zusammen mit dem Fingerabdruck
und der unveränderlichen Eingabereferenz geschützt sichern. Eine UUID eignet
sich als Idempotenzkennung. Sie ist vom API-Schlüssel unabhängig.

```bash
invoices issuer
invoices preview examples/invoice.json --output entwurf.pdf
```

Nach Freigabe mit den gesicherten Werten ausstellen.

```bash
invoices issue examples/invoice.json --fingerprint "$FINGERPRINT" \
  --idempotency-key "$ISSUE_KEY" --confirm
```

Die zurückgegebene `id` als `INVOICE_ID` verwenden. Bei `archive_pending`
nach 30 Sekunden erneut den Status abfragen. Erst bei `issued` beide Dateien
abrufen und die PDF-Prüfsumme mit `sha256` im Status vergleichen.

Vor dem Speichern vergleicht die CLI den vom Server gelieferten
`Content-Digest` mit der SHA-256-Prüfsumme der übertragenen Bytes. Dafür ist
ein aktualisierter Server erforderlich. Zusätzlich gelten folgende Prüfungen.

- Das Original-PDF enthält genau eine `factur-x.xml`. Die Dateizuordnung
  im PDF-Katalog und die Factur-X-Angaben in den XMP-Metadaten müssen
  zu dieser Anlage und zum Profil EN 16931 passen.
- Die CLI prüft eingebettetes und separat abgerufenes XML lokal gegen das
  Schema und die EN-16931-Regeln des Dienstes. Sie akzeptiert
  das Profil `urn:cen.eu:en16931:2017` und die Belegarten `380` (Rechnung)
  und `381` (Vollstorno).
- Eine Vorschau enthält keine eingebettete Rechnung.

Bei einer fehlgeschlagenen Prüfung legt die CLI keine Zieldatei an.
Die Prüfung auf PDF/A erfolgt bei der Ausstellung im Dienst. Der zusätzliche
Abgleich mit dem Status vergleicht den Download mit der bei der Ausstellung
gespeicherten PDF-Prüfsumme.

```bash
invoices status "$INVOICE_ID"
invoices download "$INVOICE_ID" --format pdf --output rechnung.pdf
invoices download "$INVOICE_ID" --format xml --output rechnung.xml
```

Für ein Vollstorno Original und Grund erneut prüfen und die Stornierung
gesondert freigeben. Eine eigene Kennung verwenden und den neuen Beleg über
seine eigene ID abrufen.

```bash
invoices cancel "$INVOICE_ID" examples/cancellation.json \
  --idempotency-key "$CANCEL_KEY" --confirm
```

Für den [Versand](versand.md) enthält die separate Eingabe genau eine Adresse,
etwa `{"recipient":"ziel@example.org"}`. Wenn die Ausstellung oder das Storno
bereits `email_to` enthalten, verlangt die CLI zusätzlich `--confirm-send`
und der Dienst das Recht `invoice:send`. Die Felder `email_to` und
`replaces_invoice_id` gehören nur in den entsprechenden verbindlichen Auftrag.
Sie sind vom Fingerabdruck der Vorschau ausgenommen und separat zu prüfen.

## Nach einer Unterbrechung

- Exit 0 liefert JSON. Auch ein angenommener, noch laufender Auftrag kann
  erfolgreich zurückkehren. Entscheidend ist der Wert von `status`.
- Nach verlorener Antwort denselben Befehl mit demselben Konto, derselben
  Eingabe, Kennung, Ziel-ID und gegebenenfalls demselben Fingerabdruck erneut
  aufrufen. Sobald die ID vorliegt, den Status über diese ID lesen. Bei
  fehlender Kennung den Vorgang klären, bevor ein neuer Auftrag erteilt wird.
- Exit 2 meldet einen Fehler auf der Standardfehlerausgabe. Bei einer
  vertragsgemäßen API-Fehlermeldung enthält das JSON `status`, `code`,
  `message`, `field`, `request_id` und gegebenenfalls `retry_after` in Sekunden.
  Lokale Fehler erscheinen als kurzer Text. Bei 409 zuerst den Konflikt klären.
  Bei 503 die Wartezeit beachten. Die CLI sendet keinen automatischen zweiten
  Auftrag. Automatische Archiv- und Versandversuche des Dienstes laufen separat.

Auch am Folgetag in `Europe/Berlin` zuerst mit dem ursprünglichen
Vorschaufingerabdruck wiederholen, sofern der geschützte Vorgang vollständig
vorliegt. Ein gespeicherter Auftrag wird bei identischer Wiederholung gefunden.
Ein vor der Speicherung verlorener Auftrag kann wegen des geänderten Datums
HTTP 409 ergeben. Keinen neuen Auftrag auf Verdacht ausstellen.

Fehlen Schlüssel oder Fingerabdruck für die Wiederholung oder bleibt die ID
danach unklar, zunächst rein lesend suchen. Bei mehreren Seiten
`next_cursor` für die nächste Abfrage übernehmen.

```bash
invoices list-invoices --limit 100
invoices list-invoices --limit 100 --cursor "$NEXT_CURSOR"
invoices status "$INVOICE_ID"
```

Eine externe Referenz allein beweist keine identische Ausstellung. Mögliche
Treffer mit den geschützten Vorgangsnachweisen abgleichen. Auch ein fehlender
Listentreffer klärt den Ausgang allein nicht. Erst wenn die fehlende Ausstellung
feststeht und sich das Datum geändert hat, eine neue Vorschau und Freigabe
einholen und einen neuen Vorgang mit neuer Kennung sichern.

## Agenten einrichten

Der [offizielle Skill](../.agents/skills/invoice-service-germany/SKILL.md) liegt
im Projekt. Für ein anderes Projekt den gesamten Ordner
`.agents/skills/invoice-service-germany/` einschließlich `assets/` übernehmen.
`SKILL_DIR` bezeichnet das Verzeichnis der tatsächlich geladenen `SKILL.md`.
Für den Skill im Projekt aus dem Projektwurzelverzeichnis prüfen.

```bash
SKILL_DIR="$(pwd -P)/.agents/skills/invoice-service-germany"
test -f "$SKILL_DIR/SKILL.md" &&
  test -f "$SKILL_DIR/assets/invoice.json" &&
  test -f "$SKILL_DIR/assets/cancellation.json" &&
  test -f "$SKILL_DIR/assets/send.json" || {
    printf '%s\n' 'Das Verzeichnis des geladenen Skills prüfen.' >&2
    exit 1
  }
```

Bei einer Kopie `SKILL_DIR` auf das absolute Verzeichnis der dort geladenen
`SKILL.md` setzen und dieselben Dateien prüfen. Die CLI muss im Suchpfad des
Agenten liegen. Den API-Zugang über die Umgebung
bereitstellen. Ein Beispiel für einen ersten Auftrag ist „Nutze
`$invoice-service-germany` und erstelle aus meiner JSON-Datei eine Vorschau.
Warte vor der Ausstellung auf meine Freigabe.“ Der Skill enthält getrennte
Schritte für Freigabe, Wiederaufnahme, Vollstorno und Versand.
