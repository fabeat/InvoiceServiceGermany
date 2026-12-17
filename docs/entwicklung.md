# Entwicklung und Prüfung

## Lokale Befehle

```bash
just install
just check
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
| `TEST_DATABASE_URL` | Ohne Angabe temporäre SQLite-Datei. Für Servertests ausschließlich eine leere, entbehrliche Datenbank mit Namen `invoices_test` in einem isolierten Container verwenden. |

Die Tests migrieren eine leere Datenbank, prüfen das Modell mit Alembic und
räumen die Testtabellen anschließend ab. Jede laufende Suite braucht ihre
eigene Instanz. Die [CI](../.github/workflows/check.yml) verwendet SQLite,
MariaDB 11.8 und MySQL 8.4. Parallel konkurrierende Änderungen benutzen dieselbe
erwartete Ausstellerversion. Nur eine darf gewinnen.

## ZUGFeRD-Nachweis

Der [Prüflauf](../tools/proof.py) arbeitet ausschließlich mit fest hinterlegten
synthetischen [Typst-](../examples/reference.typ) und [XML-Daten](../examples/reference.xml).
Diese Dateien beschreiben denselben einzelnen Referenzfall. Eine allgemeine
Abbildung von Aufträgen auf CII ist Teil von P2.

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

Das Anwendungs-Wheel enthält eigenen Python-Code, das Classic-Layout und
die Alembic-Migration. Die Werkzeuge zur Prüfung des Hybridbelegs gehören
zur Entwicklung. Sie werden nicht in das Wheel gepackt. Typst ist eine
Laufzeitabhängigkeit und verwendet gebündelte Schriften. Die Metadaten der
verwendeten Python-Pakete nennen Apache-2.0 für die Typst-Bindung und BSD
für factur-x und pypdf. veraPDF wird separat installiert. Vor einer
Image-Veröffentlichung Lizenzhinweise der tatsächlichen Komponenten,
insbesondere der Fonts, SaxonC, der FeRD-Regeln und Codelisten prüfen und
mitliefern. Es gibt keine pauschale MIT-Freigabe dieser Drittdaten.
