# Entwicklung und Prüfung

## Lokale Befehle

Benötigt werden uv, just und Node.js mit npm. `just check` prüft Python mit
Ruff und Pyright, JavaScript mit Node.js und JavaScript und CSS mit Biome.
uvx startet Semgrep 1.189.0 für `p/python` und `p/javascript`. Die Regelpakete
werden aus der Registry geladen. Die Prüfung umfasst die Tests und einen
Vergleich der erzeugten Verträge mit Git. Die Python-Zeilenabdeckung unter
`src/invoices` einschließlich Migrationen muss mindestens 90 % erreichen.
HTML- und XML-Berichte liegen unter `build/`.

```bash
just install
just check
just wheel-check
just proxy-check
just compose-check
```

Der [Workflow](../.github/workflows/check.yml) läuft bei Push, Pull Request
oder manuellem Start mit lesendem Repository-Zugriff. Er trennt Lint, Typen,
Semgrep, SQLite mit Abdeckungsbericht, MariaDB 11.8, MySQL 8.4,
Vertragsabgleich, Installation des Wheels, Compose, Proxy sowie PDF- und Browserprüfung.
Die Datenbankjobs verwenden leere Testdatenbanken. Es gibt keinen
Veröffentlichungsschritt.

## API-Dokumentation

Die [deutsche Referenz](api.md) und die [OpenAPI-Datei](../schemas/openapi.v1.json)
entstehen aus dem Quellcode. Die Markdown-Datei lässt sich offline lesen.
Die JSON-Schemas unter `schemas/` beschreiben die einzelnen Aufträge.

Für einen vorbereiteten lokalen Testbestand `just docs` ausführen. Der Befehl
startet den regulären Dienst auf Loopback mit `API_DOCS_ENABLED=true`.
Er verwendet die konfigurierte Datenbank, das Archiv und die Hintergrundaufträge.
Bei bereits laufendem Server den Schalter in dessen Umgebung setzen und den
Prozess neu starten. Ohne Schalter bleiben beide HTML-Ansichten abgeschaltet.

| Adresse am direkten Backend | Zweck |
| --- | --- |
| [Swagger UI](http://127.0.0.1:8080/docs) | Endpunkte und Parameter durchsuchen, mit „Authorize“ einen Testschlüssel eingeben, Aufrufe über „Try it out“ ausführen |
| [ReDoc](http://127.0.0.1:8080/redoc) | Referenz, Datenmodelle und Beispiele lesen |
| [OpenAPI](http://127.0.0.1:8080/openapi.json) | Maschinenlesbarer Vertrag, auch bei abgeschalteten Ansichten verfügbar |

Die Dokumentation selbst erfordert am direkten Backend keine Anmeldung.
Die Seiten laden Skripte und Styles lokal. Sie sind unabhängig von der
Rechnungsoberfläche und ihrer Tinyauth-Anmeldung. Der mitgelieferte
UI-Proxy gibt die Dokumentationsrouten und das Schema nicht frei.
Soll die Dokumentation intern zugänglich sein, den direkten Backend-Zugang
auf die vorgesehenen Benutzer beschränken. Für das reine Nachschlagen
genügt die Markdown-Datei.

Alle `/v1`-Aufrufe erfordern weiterhin den passenden `X-API-Key`. Swagger UI
speichert die Autorisierung nicht über das Neuladen hinaus. Interaktive
Aufrufe können Rechnungen ausstellen, Einstellungen ändern, Archivziele
festschreiben und E-Mails auslösen. Keine produktiven Schlüssel eingeben.
Für Anlagen die [Multipart-Beispiele](anlagen.md#api) verwenden, da die
Dateifelder dynamisch nach den jeweiligen Anlagen-IDs benannt sind.

### Eine Route dokumentieren

1. In `api.py` oder `routes.py` am FastAPI-Dekorator mit `operation(...)`
   Recht, Gruppe, Titel, Beschreibung und für JSON ein synthetisches
   `example` hinterlegen. Die Prüfung des Rechts erfolgt weiter über
   `authorize(...)`. Konditionen wie das Zusatzrecht für `email_to` ausdrücklich
   erklären. Statuscodes, Medientypen und Antwortheader bei der Route angeben.
2. Parameter per `Annotated` mit `Path`, `Query` oder `Header` beschreiben.
   Öffentliche Modellfelder mit `Field(description=..., examples=[...])`
   auszeichnen. Die Beschreibungen sind deutsch. Keine Schlüssel, echten
   Rechnungsdaten oder Kennwörter als Beispiele verwenden.
3. `just export` erzeugt alle Verträge und `docs/api.md`. Die erzeugten Dateien
   mit den Quelländerungen einchecken. `just contract-check` prüft Abweichungen,
   `just check` zusätzlich die inhaltlichen Tests für Metadaten, Beispiele und
   Berechtigungen. Der Browsertest öffnet beide Ansichten ohne externen Zugriff.

## Installationen prüfen

`just wheel-check` installiert das gebaute Wheel in eine frische uv-Umgebung,
prüft das Referenz-XML mit dem installierten CLI-Prüfmodul, startet Uvicorn
außerhalb des Projektverzeichnisses auf Loopback und prüft
Aussteller und Schlüssel nach dem Neustart mit SQLite. Die reguläre Testsuite
prüft das Upgrade von Revision 0004 und einen erneuten Start mit allen drei
Datenbanken. Dafür muss der Testprozess lokale Sockets öffnen können.

`just compose-check` benötigt Python 3.14, Docker mit Compose ab 2.30 und
Zugang zu den Build-Quellen und Containerregistries. Der Test erstellt ein
eigenes Compose-Projekt mit zufälligen Loopback-Ports, stellt einen Beleg mit
veraPDF aus und verwendet dessen Volume beim Wechsel auf den UI-Betrieb.
Tinyauth v5 weist gefälschte Identitäten ab. Für den Anmeldeweg stellt ein
lokaler Testanbieter zwei synthetische Konten bereit. Tinyauth tauscht den
Autorisierungscode gegen ein Zugriffstoken aus, lädt das Benutzerprofil
und übergibt die stabile Kennung als
[`Remote-Sub`](https://tinyauth.app/docs/reference/headers/) an Caddy. Der Test
vergleicht Vorschaufingerabdruck und gespeicherte PDF über API und UI und
prüft CSRF, Origin, Rollen sowie die Trennung der beiden Unternehmen.
Der Test entfernt seine Container, Volumes und lokalen Projekt-Images
beim Beenden. Den [Test-Override](../tools/compose.auth-test.yaml) ausschließlich
für diese Prüfung verwenden. Die Kommunikation mit dem synthetischen
Anbieter läuft im isolierten Docker-Netz. Die Anmeldung beim eigenen
Identitätsanbieter im Zielsystem gesondert prüfen.

## CLI und Skill prüfen

`just workflow-check` verwendet dieselben lokalen Voraussetzungen wie die
Browserprüfung mit OpenSSL und veraPDF. Playwright und Chromium sind für diesen
Befehl entbehrlich. Der Test startet einen temporären HTTPS-Dienst mit eigener
SQLite-Datenbank und eigenem Archiv. Er verarbeitet die synthetischen Dateien
des Skills über das installierte CLI-Programm. Die Abnahme prüft Vorschau,
Ausstellung und Wiederholung, PDF, eingebettetes XML, Versandauftrag und
Vollstorno. Der SMTP-Transport ist simuliert. Auch GitHub Actions führt diesen
Ablauf im Job für PDF- und Browserprüfungen aus.

## Upgrade auf P4.4

Vor dem Upgrade Datenbank sichern und alle Instanzen anhalten. Mit
`uv run invoices migrate` die Tabellen für Verbindungen, Versandaufträge
und Verlauf anlegen und mit `uv run invoices check-db` prüfen. Migration
`0005` lässt Bestandskonten ohne Versand. Ein Downgrade mit gespeicherten
Einstellungen oder Versandaufträgen wird zum Schutz der Daten abgebrochen.
Für eigene SMTP-Zugänge den [Schlüssel separat sichern](versand.md).
Tests verwenden synthetische Zugangsdaten und simulieren den SMTP-Transport.

## Browserprüfung

Die UI hat keinen Build-Schritt. Für den Test mit Chromium nach der Einrichtung
von Java und veraPDF im Suchpfad im Projektverzeichnis ausführen. Die folgenden
Befehle installieren Playwright lokal für die Prüfung. Sie benötigen zusätzlich
OpenSSL und die Systembibliotheken von Chromium.

```bash
npm install --prefix "$PWD" --no-save --no-package-lock --ignore-scripts --no-audit --no-fund playwright@1.58.2
./node_modules/.bin/playwright install chromium
PYTHON=.venv/bin/python node tools/browser.mjs
```

Mit `CHROMIUM_EXECUTABLE` lässt sich ein vorhandener Browser auswählen. Der Test
startet einen temporären HTTPS-Dienst auf Loopback mit eigener SQLite-Datenbank,
lokalem Archiv und simulierten Proxy-Headern. Er prüft mobile Breiten, eine
veraltete Steuerkategorie, die Vorschaufreigabe, eine verlorene Antwort nach
der Ausstellung, Vollstorno, JSON-Standardwerte und Feldfehler. Außerdem
prüft er konkurrierende Profiländerungen, PNG-Uploads, Tastatureingabe,
den Farbwähler, das Hex-Feld, die Übernahme der Profilvorgabe, Beleg-ID und Vorschau bei 320, 390 und 1366 Pixeln. Der echte
Login bleibt Teil der [Betriebsabnahme](oberflaeche.md).

## Datenbanken und Verträge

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

## Umstieg auf die Archivwahl

Alle Instanzen stoppen, Datenbank und Archiv sichern. Vor `invoices migrate`
den bisherigen absoluten Pfad als `ARCHIVE_ROOT` setzen und mit dem Dienst
abgleichen. Migration 0003 schreibt ihn für jedes Konto mit gespeicherter Original-PDF
fest. Reine P3-Reservierungen und fehlgeschlagene Aufträge ohne Original
sperren die Archivwahl nicht. Wenn ein alter Auftrag erfolgreich abgeschlossen
wird, bindet der Dienst die dann gültige Wahl mit der Speicherung des Originals.
Ein Pfad mit `..` stoppt die Migration vor dem Anlegen der Archivtabelle,
wenn bereits lokale Originale vorliegen. Ohne Originale kann die Migration
fortfahren. Die erste lokale Ausstellung prüft den Pfad vor dem Commit. Ohne Angabe gilt der absolute Pfad
von `data/archive` ab dem Arbeitsverzeichnis der Migration. Alte Belege
enthalten selbst keine Pfadangabe. Leere Konten bleiben frei konfigurierbar.
Ein späterer Pfadwechsel leitet weder Downloads noch offene Aufträge um.
Bei einer Fehlkonfiguration den ursprünglichen Pfad wiederherstellen.
Das Downgrade verweigert das Verwerfen gespeicherter Archivwahlen.

## Archiv und Wiederanlauf

- Die Reihe `RE-JJJJ-NNNNNN` zählt pro Aussteller und Kalenderjahr.
  Stornos teilen dieselbe Reihe. Ein Lesezugriff ermittelt die mögliche Nummer.
  Rendering und Prüfung laufen ohne Schreibsperre. Geprüft werden eingebettetes
  XML, XSD, Schematron, XMP, ausgewählte sichtbare Felder, Positionen und PDF/A-3b.
  veraPDF erhält die Datei in einem temporären Verzeichnis. Ein privates,
  möglichst flüchtiges `TMPDIR` bereitstellen.
- Vor der Speicherung prüft der Dienst die Vorlagenfassung erneut. Eine kurze
  Transaktion sperrt den Aussteller und prüft Idempotenz, Profil, Bezüge und
  Zähler. Bei zwischenzeitlicher Vergabe oder Vorlagenwechsel verwirft der
  Dienst das ungesicherte Ergebnis. Nach acht erfolglosen Versuchen folgt
  HTTP 503 mit `issuance_busy`. Ein Prüferausfall ergibt `validator_unavailable`
  mit HTTP 503. Bei beiden Fehlern den Auftrag mit identischem Schlüssel nach
  `Retry-After` erneut senden. SQLite wartet bis zu fünf Sekunden auf Schreibzugriff.
- Die Datenbank speichert Nummer, unveränderlichen Datenstand, Logo, Vorlagen-
  und Regelversion, Idempotenznachweis, geprüfte PDF-Bytes und SHA-256 zusammen
  bei aktivem Archiv mit `archive_pending`. Das lokale Archiv akzeptiert ein vorhandenes Original
  nur bei Bytegleichheit. Erst danach folgt `issued`. Der Download prüft die
  Datei erneut. Bei einem Konflikt Original sichern und Ursache klären.
- Nach dem Commit werden ausstehende Archivierungen automatisch fortgesetzt.
  Der Dienst sucht alle 15 Sekunden nach fälligen Aufträgen. Nach einem Fehler
  wartet er mindestens 30 Sekunden, nach einem Absturz bis zum Ablauf der
  Übernahmefrist von 180 Sekunden. Alle Instanzen benötigen dieselbe Datenbank,
  denselben Archivpfad und dieselben Werkzeuge.
- Datenbank und Archiv gemeinsam schützen, sichern und die Wiederherstellung
  testen. Die lokale Dateisperre und die verketteten Ereignisprüfsummen
  bieten keinen Schutz vor privilegierten Änderungen. Externe Verankerung,
  Aufbewahrung, Datenexport und Verfahrensdokumentation gehören zur
  ausstehenden Betriebsfreigabe.

### Umstieg von P3

1. Neue Aufträge anhalten. Je Unternehmenskonto per `GET /v1/invoices` mit
   `status=reserved`, `status=archive_pending` und `status=failed` alle
   Ergebnisse einschließlich Folgeseiten erfassen. Offene Reservierungen
   mit der bisherigen Version abschließen. Die neue Seitenzählung und die
   Positionsbeschreibungen ändern alle Vorlagen-Hashes. Noch offene
   P3-Reservierungen ohne PDF aus den alten Vorlagen würden beim Wiederanlauf
   mit `rule_version_changed` scheitern. Bereits gespeicherte PDFs bleiben
   unverändert. Dann alle Instanzen stoppen und Datenbank sowie Archiv
   gemeinsam sichern.
2. `uv run invoices migrate` ausführen. Die Tabellen und die Alembic-Revision
   bleiben für P4.1 unverändert. Kein Zurücksetzen der Zähler. Alte und neue
   Prozesse nicht mischen. Vor der Umstellung erstellte, noch unbestätigte
   P3-Vorschauen wegen des neuen Fingerabdrucks erneuern. Für bereits gesendete
   Aufträge zunächst die ursprüngliche Anfrage wiederholen. Dabei denselben
   Idempotenzschlüssel, Inhalt, Zielbeleg und ursprünglichen
   Vorschaufingerabdruck verwenden, sofern die Anfrage einen enthielt.
   Ist der P3-Auftrag bereits gespeichert, liefert die Wiederholung dessen
   Ergebnis. Das Original bleibt unverändert. Ist die Anfrage vor dem Commit
   verloren gegangen, kann der alte Fingerabdruck mit HTTP 409 scheitern.
   Auch andere Konflikte ergeben HTTP 409. Deshalb bei 409 zuerst den
   Auftragsstand abgleichen und einen noch laufenden Versuch ausschließen.
   Dazu die erfassten Belege, den Zielbeleg und bei Bedarf den geschützten
   Idempotenznachweis prüfen. Erst wenn feststeht, dass kein Auftrag gespeichert
   wurde oder mehr läuft, eine neue Vorschau erstellen und erneut bestätigen.
   Dabei denselben Schlüssel und dasselbe Ziel beibehalten. Keinen zweiten
   Auftrag mit einem neuen Schlüssel auslösen, solange der Ausgang unklar ist.
3. Nach dem Start die erfassten Belege abgleichen. `archive_pending` verwendet
   die gespeicherten Bytes samt Hash. Nur bei `reserved` ohne PDF setzt der
   Worker die alte Prüfung mit dem gespeicherten Datenstand fort. Fehlt der
   Prüfer, wiederholt er sie automatisch. Bei abweichender Vorlagen- oder
   Regelversion folgt `failed` mit `rule_version_changed`, bei dauerhaftem
   Prüffehler mit `validation_failed`. Nummer und Fehler bleiben dokumentiert.
   Nach Klärung bei Bedarf einen neuen Auftrag mit neuem Schlüssel erstellen.
   Ein fehlgeschlagenes Altstorno blockiert keinen neuen Stornoversuch.

## ZUGFeRD-Nachweis

`just proof` prüft den [Referenzfall](../tools/proof.py) und durchläuft
die [FastAPI-Routen](../tools/demo.py) mit einer temporären SQLite-Datenbank
je Steuerfall. Für Regelbesteuerung und Kleinunternehmer werden jeweils eine
Rechnung und ein Vollstorno ausgestellt und aus dem Archiv gelesen. Der Lauf umfasst alle vier Vorlagen.
Die PDFs liegen unter `data/demo/` je Steuerfall. Classic liegt direkt im
Ordner des Steuerfalls, Modern, Minimal und Schlicht in eigenen Unterordnern.
Unter `standard/plain/mehrseitig/` liegen zusätzlich Rechnung und Storno mit
mehrzeiligen Positionsbeschreibungen. Alle Beispiele sind synthetisch.

Die CLI von [veraPDF](https://docs.verapdf.org/install/) muss im Suchpfad
stehen. Alternativ installiert das folgende Beispiel die auf eine Prüfsumme
festgelegte Version 1.30.4 in ein neues Verzeichnis. Benötigt werden Java,
Bash, curl, unzip und shasum. Die CI verwendet Java 21. Bei Sonderzeichen
oder Leerzeichen im Projektpfad den [Installationspfad anpassen](installation.md#nativ-mit-uv).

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

## Schrift für Schlicht

Für `template.id=plain` sucht der Dienst Arial in den Schnitten Regular und Bold
unter `/System/Library/Fonts/Supplemental` oder
`/usr/share/fonts/truetype/msttcorefonts`. Alternativ setzt der Betreiber
`INVOICE_ARIAL_DIR` auf ein eigenes, vertrauenswürdiges Verzeichnis mit
diesen beiden Schnitten. Diese Einstellung ersetzt die automatische Suche.
Schriftdateien aller Instanzen identisch halten, schreibgeschützt einbinden
und den Dienst nach Änderungen neu starten. Die verfügbaren Schriftschnitte
beider Familien gehen in die Vorlagenkennung ein.

Arial wird nicht mitgeliefert. Vor dem Einsatz die Lizenz für den jeweiligen
Server und die PDF-Einbettung prüfen. Fehlt Arial ein Zeichen wie das große ẞ,
wird nur das fehlende Zeichen aus der Ersatzschrift gesetzt. Fehlt das
vollständige Arial-Paar, nutzt der gesamte Beleg Liberation Sans 2.1.5 (Regular und Bold,
unveränderte Dateien aus LibreOffice, [SIL Open Font License 1.1](../src/invoices/documents/fonts/OFL.txt)).
Mit `pdffonts` am fertigen PDF die eingebetteten Schriftschnitte prüfen.
Ein weißes oder sehr helles Logo auf transparentem Grund braucht für den
weißen Briefbogen eine Variante mit ausreichendem Kontrast.

## Abhängigkeiten

Das Anwendungs-Wheel enthält eigenen Python-Code, die UI, die vier Layouts und
die Alembic-Migrationen. Typst, pypdf, factur-x und SaxonC sind
Laufzeitabhängigkeiten. Typst verwendet gebündelte Schriften. Die Metadaten der
verwendeten Python-Pakete nennen Apache-2.0 für die Typst-Bindung und BSD
für factur-x und pypdf. veraPDF wird separat installiert. Vor einer
Image-Veröffentlichung Lizenzhinweise der tatsächlichen Komponenten,
insbesondere der Fonts, SaxonC, der FeRD-Regeln und Codelisten prüfen und
mitliefern. Es gibt keine pauschale MIT-Freigabe dieser Drittdaten.
