# Invoice Service Germany

[![CI auf main](https://github.com/fabeat/InvoiceServiceGermany/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/fabeat/InvoiceServiceGermany/actions/workflows/check.yml)
[![Python 3.15](https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![OpenAPI 3.1](https://img.shields.io/badge/OpenAPI-3.1-477C30?logo=openapiinitiative&logoColor=white)](schemas/openapi.v1.json)
[![Lizenz MIT](https://img.shields.io/badge/Lizenz-MIT-2563EB)](LICENSE)

**Ein selbst gehosteter Dienst für deutsche Ausgangsrechnungen im ZUGFeRD-Format.**
Aus einem JSON-Auftrag entsteht eine PDF/A-3b-Datei mit eingebettetem
Factur-X-XML im Profil EN 16931. Die Dokumentprüfung läuft lokal. Der Dienst
lässt sich über eine REST-API, die Kommandozeile oder eine deutschsprachige
Weboberfläche bedienen.

[Schnellstart](#lokal-ausprobieren) · [Vorlagen](#rechnungsvorlagen) · [API-Referenz](docs/api.md) · [Installation](docs/installation.md) · [Mitarbeit](#mitarbeit)

> [!IMPORTANT]
> **Entwicklungsfassung.** Bitte nur mit synthetischen Daten testen.
> Der umfassende Prüfungsexport und die betrieblichen Nachweise für eine
> GoBD-Freigabe stehen noch aus. Die [Freigabecheckliste](docs/freigabe.md)
> beschreibt die offenen Punkte.

## Was der Dienst kann

| Aufgabe | Ergebnis |
| --- | --- |
| [Vorschau](docs/vertraege.md#beispielauftrag-für-vorschau-und-ausstellung) | PDF-Entwurf mit Fingerabdruck. Die Vorschau bleibt flüchtig und vergibt keine Rechnungsnummer. |
| [Gründungsmodus und Entwürfe](docs/vertraege.md#gründungsmodus-und-entwürfe) | Unternehmen ohne Steuerkennung anlegen, Eingaben und Anlagen ausdrücklich speichern und nach Ergänzung der Kennung erneut prüfen. |
| [Ausstellung und Korrektur](docs/cli.md#vom-entwurf-zum-original) | Unveränderliches Original mit [wählbarem Rechnungspräfix](docs/vertraege.md#rechnungspräfix) und eigenem Zähler je Unternehmen und Kalenderjahr. Ein Vollstorno erhält einen eigenen Beleg mit Originalbezug. |
| [Steuersätze](docs/vertraege.md#steuersätze) | Vorgabe je Unternehmen und Ausnahmen je Position. Der Dienst gruppiert gleiche Sätze und berechnet die Steuer je Gruppe. |
| [Gestaltung](docs/vorlagen.md) und [Anlagen](docs/anlagen.md) | Vier Vorlagen, Logo und Akzentfarbe. PDF- und Bildanlagen erscheinen als zusätzliche Seiten. |
| [Archivierung](docs/archiv.md) | Lokales Archiv, S3 mit Object Lock und optionaler Verschlüsselung oder Archivierung durch den Client. |
| [Versand](docs/versand.md) | Optionaler SMTP-Zugang pro Unternehmen mit explizitem Versandauftrag und Zustellverlauf. |
| [Buchhaltung](docs/buchhaltung.md) | ZIP für Monat, Quartal oder Jahr mit Original-PDFs, CSV, Prüfsummen und auf Wunsch separaten XML-Dateien. |

## Rechnungsvorlagen

| [Klassisch](docs/vorlagen/classic-logo.png) | [Modern](docs/vorlagen/modern-logo.png) | [Minimal](docs/vorlagen/minimal-logo.png) | [Schlicht](docs/vorlagen/plain-logo.png) |
| --- | --- | --- | --- |
| [![Klassisch mit Firmenlogo](docs/vorlagen/classic-logo.png)](docs/vorlagen/classic-logo.png) | [![Modern mit Firmenlogo](docs/vorlagen/modern-logo.png)](docs/vorlagen/modern-logo.png) | [![Minimal mit Firmenlogo](docs/vorlagen/minimal-logo.png)](docs/vorlagen/minimal-logo.png) | [![Schlicht mit Firmenlogo](docs/vorlagen/plain-logo.png)](docs/vorlagen/plain-logo.png) |

**Minimal** und **Schlicht** platzieren das Logo links oben und die
Firmenanschrift rechts. Die kleine Rücksendezeile steht über der
Empfängeranschrift. [Alle vier Vorlagen mit und ohne Logo vergleichen](docs/vorlagen.md).

## Lokal ausprobieren

Für den Schnellstart genügen Git, Docker mit **Compose ab 2.30**, Bash und
`jq`. Der Container bringt Python, Java und veraPDF mit. Wer den Dienst
direkt mit Python 3.15 und uv starten möchte, folgt der
[nativen Installation](docs/installation.md#nativ-mit-uv).

### 1. Dienst starten

```bash
git clone https://github.com/fabeat/InvoiceServiceGermany.git
cd InvoiceServiceGermany
docker compose up -d --build --wait
docker compose exec -T api invoices check-db
```

Die API lauscht auf `http://127.0.0.1:8080`. Der
[OpenAPI-Vertrag](http://127.0.0.1:8080/openapi.json) ist direkt abrufbar.
Die Weboberfläche ist in dieser Konfiguration ausgeschaltet.

### 2. Eine Beispielrechnung als PDF ansehen

Der folgende Block legt ein [Testunternehmen](examples/issuer.json) an,
erstellt einen Schlüssel für Profilabruf und Vorschau und widerruft ihn am
Ende automatisch. Den gesamten Block in Bash ausführen.

```bash
(
  set +x
  set -euo pipefail
  issuer=$(docker compose exec -T api invoices create-issuer examples/issuer.json | jq -er .issuer_id)
  access=$(docker compose exec -T api invoices create-key "$issuer" \
    --scope issuer:read --scope invoice:preview)
  digest=$(jq -er .digest <<<"$access")
  trap 'docker compose exec -T api invoices revoke-key "$digest" >/dev/null' EXIT
  INVOICE_KEY=$(jq -er .key <<<"$access")
  export INVOICE_KEY

  docker compose exec -T -e INVOICE_KEY api invoices issuer
  docker compose exec -T -e INVOICE_KEY -w /tmp api invoices preview - \
    --output "$issuer.pdf" < examples/invoice.json
  docker compose cp "api:/tmp/$issuer.pdf" "./entwurf-$issuer.pdf"
  echo "Vorschau gespeichert in ./entwurf-$issuer.pdf"
)
```

Öffne die PDF im Projektverzeichnis. Der [Beispielauftrag](examples/invoice.json)
enthält 32 Stunden zu je 100,00 € netto. Mit 608,00 € Umsatzsteuer ergibt
das **3.808,00 € brutto**. Im Nummernfeld steht „Rechnungsnummer · VORSCHAU“.
Die CLI liefert außerdem die SHA-256-Prüfsumme und den Fingerabdruck der Vorschau.

### 3. Dienst anhalten

```bash
docker compose down
```

Das benannte Volume bleibt erhalten. Der nächste Start verwendet dieselbe
SQLite-Datenbank und dasselbe lokale Archiv. Bei jedem erneuten Durchlauf
von Schritt 2 entsteht ein weiteres Testunternehmen.

## Integration und Betrieb

- **REST-API** – Ein Unternehmensschlüssel bedient genau einen Aussteller.
  Mit einem [Plattformschlüssel](docs/plattformen.md) kann ein Dienst über
  dieselbe API mehrere eigene Unternehmen anlegen und abrechnen.
  Beide verwenden den Header `X-API-Key`.
  Der Dienst berechnet Summen und Steuern. Für die Ausstellung einen
  `Idempotency-Key` pro Vorgang sichern und bei Wiederholungen beibehalten.
  [API-Referenz](docs/api.md) · [OpenAPI](schemas/openapi.v1.json) ·
  [JSON-Schema für Aufträge](schemas/invoice.v1.json) · [Ausstellerprofil](schemas/issuer.v1.json)
- **CLI und Agenten** – Vor der ersten Ausstellung die
  [Archivwahl](docs/archiv.md) prüfen. Das erste gespeicherte Original bindet
  das Unternehmen an Modus und Ziel. Zum Ausstellen einen separaten Schlüssel
  mit den benötigten Rechten verwenden.
  [CLI-Anleitung](docs/cli.md) · [Agenten-Skill](.agents/skills/invoice-service-germany/SKILL.md)
- **Weboberfläche** – Für den Browserzugriff Caddy und Tinyauth einrichten
  und Benutzer ausdrücklich den jeweiligen Unternehmen und Rollen zuordnen.
  [Anmeldung und Bedienung](docs/oberflaeche.md)
- **Daten und Updates** – SQLite, MariaDB 11.8 und MySQL 8.4 werden getestet.
  Vor einem Upgrade alle Instanzen anhalten, Datenbank und Archiv gemeinsam
  sichern und benötigte Schlüssel getrennt aufbewahren.
  [Hinweise zum Update](docs/installation.md#update-auf-steuersätze-je-position) · [Migrationen](docs/entwicklung.md#migration-der-versandtabellen)

### Steuersätze und fachliche Grenzen

Der Dienst verarbeitet inländische Leistungen in Euro mit Nettopreisen in Cent.
Für Stück, Minuten, Stunden, Tage, Wochen, Monate, Jahre und Kilometer sind
bis zu vier Nachkommastellen möglich. Pauschalen werden in ganzen Einheiten
abgerechnet. Jede Position kann einen prozentualen Rabatt erhalten.
Der [Beispielauftrag mit Rabatt](examples/discounts.json) kombiniert drei
Monate Betreuung mit zwei Anfahrtspauschalen.

Im Ausstellerprofil lässt sich ein **Standardsteuersatz** festlegen.
Je Position übernimmt **Wie im Profil** diese Vorgabe. Zur Auswahl stehen
außerdem der Regel- und der ermäßigte Satz, feste Werte für Land- und
Forstwirtschaft (7,8 % und 5,5 %) und **Eigener Satz** für die freie Eingabe.

Im [Beispielauftrag](examples/invoice-mixed.json)
mit einer Profilvorgabe von 7,8 % ergeben 1.700,00 € netto insgesamt
**1.828,00 € brutto**. Mit dem unveränderten Beispielprofil sind es
**1.940,00 €**. Die [Beispielrechnung mit Steuergruppen](docs/vertraege.md#beispiel-mit-zwei-steuergruppen)
zeigt den Rechenweg und die Rundung.

Die [Regeln für Steuersätze](docs/vertraege.md#steuersätze) erläutern die
Profilvorgaben, eigene Prozentsätze und die Grenzen der Dokumentprüfung. Die Zuordnung zum
Umsatz und die Gültigkeit im Leistungszeitraum prüft der Aussteller. Bei der
Kleinunternehmerregelung ist die Satzauswahl gesperrt. Weitere Steuerbefreiungen,
Nullsteuersatz und Reverse Charge werden derzeit nicht unterstützt.

## Mitarbeit

Die [Entwicklungsanleitung](docs/entwicklung.md) beschreibt die erforderlichen
Werkzeuge und die [CI-Prüfungen](.github/workflows/check.yml). Nach der Einrichtung
laufen die wichtigsten Prüfungen im Projektverzeichnis.

```bash
just install
just check
just proof
just workflow-check
```

`just check` prüft unter anderem die API-Verträge, Typen, Abhängigkeiten,
Geheimnisse und Tests. Die Python-Zeilenabdeckung muss insgesamt und auf
geänderten Zeilen jeweils mindestens 90 % erreichen. `just proof` prüft
synthetische Rechnungen mit veraPDF. `just workflow-check` testet den Ablauf
von der Vorschau bis zum Vollstorno mit simuliertem Mailversand.

[Offene Aufgaben](docs/todo.md) · [Beitragsregeln](AGENTS.md) ·
[Agentenrollen](docs/agenten.md) · [Implementierung und Review](.agents/skills/luna-implement-review/SKILL.md)

## Lizenz

Der Quellcode steht unter der [MIT-Lizenz](LICENSE). Für mitgelieferte
Ressourcen gelten die jeweiligen Lizenzbedingungen, unter anderem für
[Liberation Sans](src/invoices/documents/fonts/OFL.txt).
