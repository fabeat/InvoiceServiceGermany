# Entwicklung und Prüfung

## Lokale Befehle

Benötigt werden uv, just, Node.js und Semgrep im Suchpfad. Die CI nutzt Semgrep
1.189.0. `just check` prüft Python und JavaScript mit `p/python` und
`p/javascript`, prüft die JavaScript-Syntax mit Node.js und
führt Ruff für Lint und Format, Pyright und die Tests aus. Unter 90 %
Zeilenabdeckung unter `src/invoices` einschließlich Migrationen scheitert die Prüfung. Semgrep lädt die
Regeln aus der Registry. Die Belegvalidierung arbeitet lokal.

```bash
just install
just check
just proxy-check
just export
git diff --exit-code -- schemas
uv build --wheel
```

Die Rezepte stehen im [justfile](../justfile). Die Server-Migration läuft mit
`just migrate`, der Modellabgleich mit `uv run invoices check-db`. Produktions-
und Testdatenbanken verwenden getrennte Umgebungsvariablen.

| Variable | Verwendung |
| --- | --- |
| `DATABASE_URL` | Standard `sqlite:///data/invoices.db`, alternativ `mariadb+pymysql://…` oder `mysql+pymysql://…` |
| `ARCHIVE_ROOT` | Standard `data/archive`. Privates POSIX-Verzeichnis des Dienstkontos, Modus 0700, keine symbolischen Links. |
| `TEST_DATABASE_URL` | Ohne Angabe temporäre SQLite-Datei. Für Servertests ausschließlich eine leere, entbehrliche Datenbank mit Namen `invoices_test` in einem isolierten Container verwenden. |

Die Tests migrieren eine leere Datenbank, prüfen das Modell mit Alembic und
räumen die Testtabellen anschließend ab. Jede laufende Suite braucht ihre
eigene Instanz. Die [CI](../.github/workflows/check.yml) verwendet SQLite,
MariaDB 11.8 und MySQL 8.4. Parallel konkurrierende Änderungen benutzen dieselbe
erwartete Ausstellerversion. Nur eine darf gewinnen.

## Archiv und Wiederanlauf

- Nach der Vorprüfung reserviert eine kurze Transaktion Nummer, Idempotenz,
  Datenstand, Logo, Vorlagen-Hash und Regelversion. Die Reihe `RE-JJJJ-NNNNNN`
  zählt pro Aussteller und Kalenderjahr. Stornos teilen dieselbe Reihe.
- `reserved` wartet auf Rendering und Prüfung. Die Prüfung umfasst das
  eingebettete XML, XSD, Schematron, XMP, ausgewählte sichtbare Felder,
  die Positionen und PDF/A-3b. veraPDF erhält die Datei in einem temporären
  Verzeichnis. Ein privates, möglichst flüchtiges `TMPDIR` bereitstellen.
- Die Datenbank speichert die geprüften PDF-Bytes und deren SHA-256 gemeinsam
  mit `archive_pending`. Das Archiv legt das Original einmalig an. Ein
  vorhandenes Original muss bytegleich sein. Erst danach folgt `issued`.
  Der Download prüft die Datei erneut. Bei einem Konflikt Original sichern
  und Ursache klären. Keine Datei überschreiben.
- Bei Ausfall des Validators oder Archivs bleibt der Auftrag offen. Der
  Dienst sucht alle 15 Sekunden nach fälligen Aufträgen. Nach einem Fehler
  wartet er mindestens 30 Sekunden, nach einem Absturz bis zum Ablauf der
  Übernahmefrist von 180 Sekunden. Alle Instanzen benötigen dieselbe Datenbank,
  denselben Archivpfad und dieselben Werkzeuge. Vor Versionswechseln offene
  Aufträge abschließen.
- SQLite wartet bis zu fünf Sekunden auf Schreibzugriff. Bei HTTP 503 die
  angegebene Wartezeit beachten und denselben Auftrag mit identischem Schlüssel
  erneut senden.
- Dauerhafte Prüfungsfehler erscheinen unter `GET /v1/invoices?status=failed`.
  Die Nummer bleibt vergeben. Ursache prüfen und einen korrigierten Auftrag
  mit neuem Schlüssel senden. Ein fehlgeschlagener Stornoversuch blockiert
  keinen neuen Versuch.
- Datenbank und Archiv gemeinsam schützen, sichern und die Wiederherstellung
  testen. Die lokale Dateisperre und die verketteten Ereignisprüfsummen
  bieten keinen Schutz vor privilegierten Änderungen. Externe Verankerung,
  Aufbewahrung, Datenexport und Verfahrensdokumentation gehören zur
  ausstehenden Betriebsfreigabe.

## ZUGFeRD-Nachweis

`just proof` prüft den [Referenzfall](../tools/proof.py) und durchläuft
die [FastAPI-Routen](../tools/demo.py) mit einer temporären SQLite-Datenbank
je Steuerfall. Für Regelbesteuerung und Kleinunternehmer werden jeweils eine
Rechnung und ein Vollstorno ausgestellt und aus dem Archiv gelesen. Der Lauf umfasst alle drei Vorlagen.
Die PDFs liegen unter `data/demo/` je Steuerfall. Classic liegt direkt im
Ordner des Steuerfalls, Modern und Minimal in eigenen Unterordnern. Alle Beispiele sind synthetisch.

Die CLI von [veraPDF](https://docs.verapdf.org/install/) muss im Suchpfad
stehen. Alternativ installiert das folgende Beispiel die auf eine Prüfsumme
festgelegte Version 1.30.4 in ein neues Verzeichnis. Benötigt werden Java,
Bash, curl, unzip und shasum. Die CI verwendet Java 21.

```bash
bash tools/install-verapdf.sh "$PWD/.venv/vera"
PATH="$PWD/.venv/vera:$PATH" just proof
```

Nach der Installation läuft die Prüfung lokal. Die Ausgabe `reference.pdf`
ist ein Testbeleg. Nur ein erfolgreicher Prozessabschluss gilt als bestanden.

1. Typst erzeugt PDF/A-3b. Das Python-Paket factur-x ergänzt CII, Dateizuordnung
   und XMP. Prüfe, dass genau das erwartete XML eingebettet ist.
2. pypdf prüft ausgewählte sichtbare Referenzwerte und die XMP-Kennung.
3. Das EN-16931-XSD und die mit factur-x 7.10 ausgelieferten Factur-X-1.09.2-
   Profilregeln prüfen das extrahierte XML. SaxonC-HE verarbeitet die XSLT-
   Dateien und Codelisten lokal. Die Gegenprobe ändert 3.808,00 € auf
   3.809,00 € und muss scheitern.
4. veraPDF prüft das fertige PDF/A-3b. Die Prüfung deckt keine fachliche
   Steuerentscheidung, freie Vorlagen oder Archivprozesse ab.

## Abhängigkeiten

Das Anwendungs-Wheel enthält eigenen Python-Code, die UI, die drei Layouts und
die Alembic-Migrationen. Typst, pypdf, factur-x und SaxonC sind
Laufzeitabhängigkeiten. Typst verwendet gebündelte Schriften. Die Metadaten der
verwendeten Python-Pakete nennen Apache-2.0 für die Typst-Bindung und BSD
für factur-x und pypdf. veraPDF wird separat installiert. Vor einer
Image-Veröffentlichung Lizenzhinweise der tatsächlichen Komponenten,
insbesondere der Fonts, SaxonC, der FeRD-Regeln und Codelisten prüfen und
mitliefern. Es gibt keine pauschale MIT-Freigabe dieser Drittdaten.
