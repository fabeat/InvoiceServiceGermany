# Entwicklung und Prüfung

## Lokale Befehle

Dienst, Container und Anwendungstests verwenden Python 3.15 mit dem jeweils
aktuellen Patchstand. `.sonarcloud.properties` setzt dieselbe Sprachversion
für die automatische Analyse. Semgrep läuft separat mit Python 3.12.
Beim Containerbau werden für Drittanbieterpakete nur vorgefertigte Wheels
installiert. Das Wheel des Dienstes entsteht direkt aus dem Quellcode.

Für die Entwicklung werden Git, Bash, tar, uv (getestet mit 0.13.7),
just, Node.js mit npm, Gitleaks 8.30.1, Actionlint 1.7.12 und ShellCheck
(getestet mit 0.11.0) benötigt. Für die Python-Tests muss `node` im Suchpfad
stehen. Der Regressionstest startet die mitgelieferte Pyright-Version direkt.
`just check` prüft Python mit
Ruff und Pyright sowie JavaScript und CSS mit Node.js und Biome. Semgrep
1.189.0 lädt die Regelpakete für Python und JavaScript aus der Registry.
Der Vertragsabgleich vergleicht die erzeugten Dateien mit Git. Die
Python-Zeilenabdeckung unter `src/invoices` einschließlich Migrationen muss
insgesamt und separat auf geänderten ausführbaren Zeilen mindestens 90 % erreichen. HTML- und XML-Berichte liegen unter `build/`.

```bash
just install
just check
just wheel-check
just proxy-check
just compose-check
```

Der [Workflow](../.github/workflows/check.yml) trennt Lint, Typen, Semgrep,
SQLite, MariaDB 11.8, MySQL 8.4, Vertragsabgleich, Wheel, Compose, Proxy sowie
PDF- und Browserprüfung. Die Datenbankjobs verwenden leere Testdatenbanken.
Es gibt keinen Veröffentlichungsschritt.

## Zusätzliche Prüfungen in `just check`

| Befehl | Prüfumfang |
| --- | --- |
| `just lint` | Ruff prüft unter anderem asynchrone Aufrufe, Zeitzonen, FastAPI und Programmierfehler mit ASYNC, DTZ, FAST und PLE. |
| `just types` | Pyright erkennt auch unerreichbaren Code, unvollständige `match`-Fälle und überflüssige Typausnahmen. |
| `just automation` | Actionlint für GitHub Actions und ShellCheck für die Bash-Skripte |
| `just audit` | `uv audit --locked` prüft die gesperrten Python-Abhängigkeiten einschließlich der Entwicklungsgruppe. Die experimentelle uv-Funktion benötigt Netzwerkzugriff für den Abgleich von Paketnamen und Versionen. |
| `just secrets` | Gitleaks prüft vorgemerkte Änderungen, den Arbeitsbaum und die neu hinzugekommenen Commits. Treffer werden maskiert. |
| `just quality-tools` | Audit, Geheimnissuche, Automatisierungsprüfungen und isolierte Gegenproben für [Abdeckung](../tools/test-quality.sh) und [Git-Historie](../tools/test-secret-history.sh) |
| `just semgrep-project` | [Projektspezifische Regeln](../tools/semgrep/rules.yaml) mit [positiven und negativen Beispielen](../tools/semgrep/rules.py.txt) |
| `just coverage` | SQLite-Tests, Gesamtgrenze und [Vergleich der geänderten Zeilen](../tools/check-coverage.sh) mit diff-cover |

### Geheimnisse in der Git-Historie

`just secrets` benötigt die vollständige Git-Historie. Der Scan prüft
Änderungen in den einzelnen Commits, auch wenn eine spätere Änderung
den Wert wieder entfernt. Für den Index und die Historie werden auch
Textdateien geprüft, die Git über `.gitattributes` als binär behandelt.
Hinzu kommen die Dateien im Arbeitsbaum. Der Scan nutzt eine temporäre
Kopie regulärer Dateien einschließlich neuer, nicht
ignorierter Dateien. Symbolische Links werden dabei nicht verfolgt.
Gitleaks überspringt SVG-Dateien in der Standardkonfiguration. Deshalb
prüft der Dienst den Quelltext von SVG-Dateien im Arbeitsbaum, im Index
und im gewählten Commitbereich zusätzlich als Text.

- Bei Pull Requests beginnt die Prüfung nach dem Basis-Commit, bei Pushes
  auf bestehende Zweige nach dem vorherigen Stand. Beim ersten Push und
  beim manuellen Start prüft die CI die gesamte von HEAD erreichbare Historie.
- Lokal dient der gemeinsame Vorfahr mit `origin/main` oder ersatzweise
  `main` als Basis. Ohne abweichende Basis wird die gesamte erreichbare
  Historie geprüft. `SECRETS_BASE=all just secrets` erzwingt diese Prüfung.
  `SECRETS_BASE=<Commit> just secrets` prüft die Spanne nach diesem Commit
  bis HEAD. Eine ungültige oder leere explizite Basis führt zum Abbruch.

Die [zwei historischen Fingerabdrücke](../.gitleaksignore) betreffen
ausschließlich synthetische Testwerte. In `78b4b9c` prüft
`tests/acceptance/test_api.py` in Zeile 189 die Vertraulichkeit von
Fehlerantworten. In `4ee6a2e` verwendet
`tests/acceptance/test_response_documentation.py` in Zeile 167 einen
Beispielwert für die Idempotenz. Die Freigaben gelten jeweils für den
vollständigen Commit-Hash, Dateipfad, die Regel und Zeile. Derselbe Wert
in einem neuen Commit wird erneut geprüft.

### Testabdeckung

Für die Gesamtquote vergleicht das Skript die ganzzahligen Zähler
`lines-covered` und `lines-valid` aus `build/coverage.xml`. 179 von 200
Zeilen verfehlen die Grenze, auch wenn die Anzeige auf 90 Prozent rundet.
Fehlende oder ungültige Zähler brechen den Lauf ab. Für geänderte
ausführbare Zeilen gilt unabhängig davon ebenfalls die Grenze von 90 Prozent.

Für Pull Requests vergleicht die CI mit dem Basis-Commit, für bestehende
Zweige beim Push mit dem Stand vor dem Push. Beim ersten Push eines Zweigs
prüft die CI den gesamten Bestand. Lokal bevorzugt das Skript
den gemeinsamen Vorfahren mit `origin/main`, dann mit `main`. Fehlt der
Vergleichszweig oder ist der gemeinsame Vorfahr bereits HEAD, wird der
Vorgänger von HEAD verwendet, beim ersten Commit der leere Baum.
Mit `DIFF_BASE=HEAD just coverage` bezieht sich die zweite Grenze nur
auf die lokalen Änderungen einschließlich neuer Dateien. Eine explizit angegebene Revision muss vorhanden sein.
Die Abdeckung bezieht sich auf den Produktcode unter `src/invoices`.

### Fachliche Schutzprüfungen

Semgrep sucht im Fachkern nach Gleitkommazahlen und riskanter Division,
im Dienst nach dynamischen Protokollmeldungen, blockierenden Aufrufen
in asynchronen Funktionen, direkten Belegzugriffen ohne Ausstellerbezug
sowie Löschungen und Änderungen an Originalen. Die Regeln erkennen
konkrete Codemuster. Dazu gehören Divisionen mit Gleitkommaergebnis wie
`(net * rate + 50) / 100`, verkettete Abfragen über `select(Invoice)`
und Schreibzugriffe auf geschützte Felder über ORM-Objekte oder
`update(Invoice)`. Der Ausstellerfilter soll direkt in der
`where`-Klausel erkennbar sein. Der Selbstvergleich
`Invoice.issuer_id == Invoice.issuer_id` schränkt die Auswahl nicht ein
und wird gemeldet. Die Änderungsprüfung berücksichtigt auch Objekte aus
`query(Invoice).filter_by(...).one()` und aus indizierten Ergebnislisten
von `scalars(...).all()`. Wechselt eine Variable bei einer weiteren
`query(...).filter_by(...).one()`-Abfrage auf ein anderes Modell,
zählt dessen Änderung nicht als Änderung der Rechnung. Das gilt auch,
wenn der Filter die Aussteller-ID einer Rechnung übernimmt, etwa bei
`query(Other).filter_by(issuer_id=invoice.issuer_id).one()`.
Projektionen einzelner Spalten und
dynamisch zusammengesetzte Abfragen können den Regeln entgehen.

Beim Wiederanlauf alter P3-Aufträge darf der Worker PDF und Prüfsumme
nur bei `reserved` und fehlender PDF erstmals speichern. Semgrep meldet
in diesem Zweig wiederholte Zuweisungen und Schreibzugriffe nach
`flush()` oder `commit()`. Im zugehörigen `else`-Zweig sind auch
die ersten Zuweisungen an PDF und Prüfsumme unzulässig. Bei einem
unzulässigen zweiten Versuch rollt er die Transaktion zurück. Der
[Regressionstest](../tests/test_jobs.py) prüft dabei auch den Fehlerstatus,
die Auftragsübernahme und das Ereignisprotokoll.

Die [Abnahmetests](../tests/acceptance/test_invoice_invariants.py) prüfen
zusätzlich zwei Unternehmen mit denselben Rechnungsnummern, fremde
Storno-, Ersatz- und Versandaufträge, getrennte Buchhaltungsexporte und
bytegleiche Originale nach Profiländerung und Korrektur. Ein synthetischer
Prüfwert darf bei aktivem DEBUG-Logging weder in Fehlerantworten noch in
den Protokollen auftauchen. Der Dienst filtert die Ausgaben von `factur-x`
während seiner eigenen Bibliotheksaufrufe, da diese unter anderem
Rechnungsdaten und XMP enthalten können.

## Veraltete Python-Schnittstellen

`just types` prüft mit Pyright den Code in `src`, `tests` und `tools`.
Die Regel [`reportDeprecated`](https://github.com/microsoft/pyright/blob/main/docs/configuration.md#type-check-diagnostics-settings)
ist in der [Projektkonfiguration](../pyproject.toml) ausdrücklich auf `error`
gesetzt. Sie erfasst auch als veraltet markierte Überladungen in Typdefinitionen.
Bei `@contextmanager` den Rückgabetyp `Generator[T]` verwenden, bei
`@asynccontextmanager` entsprechend `AsyncGenerator[T]`. Für gewöhnliche
Iteratoren bleiben `Iterator[T]` und `AsyncIterator[T]` gültig.

Manche Bibliotheken melden veraltete Aufrufe erst zur Laufzeit. In den
ausgeführten Tests behandelt pytest `DeprecationWarning`,
`PendingDeprecationWarning` und `FutureWarning` als Fehler. Das gilt auch
für Warnungen aus Abhängigkeiten. Beide Prüfungen laufen in `just check`
und in den bestehenden GitHub-Actions-Jobs für Typen und Tests.

## API-Dokumentation

Die [deutsche Referenz](api.md) und die [OpenAPI-Datei](../schemas/openapi.v1.json)
entstehen aus dem Quellcode. Die Markdown-Datei ist offline lesbar.
Für den vorbereiteten lokalen Testbestand startet `just docs` den regulären
Dienst auf Loopback mit `API_DOCS_ENABLED=true`. Der Befehl verwendet die
konfigurierte Datenbank, das Archiv und die Hintergrundaufträge. Die
HTML-Ansichten sind standardmäßig deaktiviert. Bei einem laufenden Server den
Schalter in dessen Umgebung setzen und den Prozess neu starten.

| Adresse am direkten Backend | Zweck |
| --- | --- |
| [Swagger UI](http://127.0.0.1:8080/docs) | Endpunkte mit „Autorisieren“ und „Ausprobieren“ ausprobieren |
| [ReDoc](http://127.0.0.1:8080/redoc) | Modelle und Beispiele lesen |
| [OpenAPI](http://127.0.0.1:8080/openapi.json) | Vertrag, auch bei abgeschalteten HTML-Ansichten |

Die Dokumentationsseiten laden Skripte und Styles lokal. Sie sind unabhängig
von der Tinyauth-Anmeldung der Rechnungsoberfläche. Der UI-Proxy gibt
Dokumentationsrouten und Schema nicht frei. Am direkten Backend benötigen
die Seiten keine Anmeldung. Den direkten Zugang auf die vorgesehenen Benutzer
beschränken. `/v1` verlangt weiterhin den passenden `X-API-Key`. Swagger UI
speichert die Autorisierung nicht über das Neuladen hinaus.

Interaktive Aufrufe können Rechnungen ausstellen, Einstellungen ändern,
Archivziele festschreiben und E-Mails auslösen. Keine produktiven Schlüssel
eingeben. Für Anlagen die [Multipart-Beispiele](anlagen.md#api) verwenden.

### Eine Route dokumentieren

1. In `api.py` oder `routes.py` am FastAPI-Dekorator mit `operation(...)`
   Recht, Gruppe, Titel, Beschreibung und für JSON ein synthetisches
   `example` hinterlegen. Die Prüfung des Rechts erfolgt über
   `authorize(...)`. Zusatzrechte wie für `email_to` sowie Statuscodes,
   Medientypen und Antwortheader bei der Route erklären.
2. Parameter per `Annotated` mit `Path`, `Query` oder `Header` beschreiben.
   Öffentliche Modellfelder mit `Field(description=..., examples=[...])`
   auszeichnen. Die Beschreibungen sind deutsch. Keine Schlüssel,
   Rechnungsdaten aus der Praxis oder Kennwörter als Beispiele verwenden.
3. `just export` erzeugt die Verträge und `docs/api.md`. Die erzeugten Dateien
   mit den Quelländerungen einchecken. `just contract-check` prüft Abweichungen,
   `just check` zusätzlich Metadaten, Beispiele und Berechtigungen.
   Der Browsertest öffnet beide Ansichten ohne externen Zugriff.

## Installationen prüfen

`just wheel-check` installiert das gebaute Wheel in eine frische uv-Umgebung,
prüft das Referenz-XML mit dem installierten CLI-Prüfmodul, startet Uvicorn
außerhalb des Projektverzeichnisses auf Loopback und prüft
Aussteller und Schlüssel nach dem Neustart mit SQLite. Die reguläre Testsuite
prüft das Upgrade von Revision 0004 und einen erneuten Start mit allen drei
Datenbanken. Dafür muss der Testprozess lokale Sockets öffnen können.

`just compose-check` benötigt Python 3.15, Docker mit Compose ab 2.30 und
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

`just workflow-check` startet einen temporären HTTPS-Dienst mit eigener
SQLite-Datenbank und eigenem Archiv. Er verarbeitet die synthetischen
[Skill-Beispiele](../.agents/skills/invoice-service-germany/) über das
installierte CLI-Programm. Der Test prüft Vorschau, Ausstellung und
Wiederholung, PDF, XML, Versandauftrag und Vollstorno mit simuliertem
SMTP-Transport. Playwright und Chromium sind dafür entbehrlich. OpenSSL
und veraPDF werden benötigt.

## Migration der Versandtabellen

Vor dem Upgrade Datenbank sichern und alle Instanzen anhalten. Mit
`uv run invoices migrate` die Tabellen für Verbindungen, Versandaufträge
und Verlauf anlegen und mit `uv run invoices check-db` prüfen. Migration
`0005` lässt Bestandskonten ohne Versand. Ein Downgrade mit gespeicherten
Einstellungen oder Versandaufträgen wird zum Schutz der Daten abgebrochen.
Für eigene SMTP-Zugänge den [Schlüssel separat sichern](versand.md).

## Migration der Archivverschlüsselung

Beim Wechsel auf `0006` alle Instanzen anhalten, Datenbank sichern und die
[Archivkonfiguration](archiv.md#clientseitige-verschlüsselung-für-s3) prüfen.
`uv run invoices migrate` und `uv run invoices check-db` vor dem gemeinsamen
Neustart ausführen. Alte und neue Versionen niemals parallel betreiben.
Die zusätzlichen Felder sind für bestehende Belege leer. Ein Downgrade
mit hinterlegten Schlüsselprüfwerten oder Quittungen für verschlüsselte Objekte bricht ab.

## Migration des Exportverlaufs

Revision `0007` ergänzt den Index auf Aussteller, Ausstellungsdatum und
Belegfolge sowie die Tabelle `accounting_exports`. Vor dem Wechsel alle
Instanzen stoppen, die Datenbank sichern und nach der Migration mit
`uv run invoices check-db` prüfen. Ein Downgrade unter `0007` mit vorhandenem
Verlauf bricht ab.

Revision `0008` vereinheitlicht die Startzeiten vorhandener Exportversuche
in UTC mit sechs Nachkommastellen und ersetzt den Index für die Seitenauswahl.
Die API zeigt den jeweiligen Berliner Zeitversatz. Bei fehlender Zeitzone
bricht die Migration ab. Den Zeitbezug vor einem erneuten Versuch klären.
Die Migration bei gestoppten Instanzen ausführen. Beim Zurückwechseln auf
`0007` bleiben die Zeitpunkte in UTC erhalten.

Für neue Ausgabeformate die Auswahl und Originalprüfung in
`accounting.py` wiederverwenden. Der erste Writer `AccountingZip` implementiert
das Protokoll `ExportFormat`. Neue Dateitypen benötigen einen eigenen
Downloadvertrag und passende Prüfungen im Client.

## Browserprüfung

Die UI hat keinen Build-Schritt. Java, veraPDF, OpenSSL und die
Systembibliotheken von Chromium werden für die Browserprüfung benötigt.
Playwright lokal installieren und den Test im Projektverzeichnis ausführen.

```bash
npm install --prefix "$PWD" --no-save --no-package-lock --ignore-scripts --no-audit --no-fund playwright@1.58.2
./node_modules/.bin/playwright install chromium
PYTHON=.venv/bin/python node tools/browser.mjs
```

`CHROMIUM_EXECUTABLE` wählt einen vorhandenen Browser. Der Test nutzt einen
temporären HTTPS-Dienst auf Loopback mit eigener SQLite-Datenbank, lokalem
Archiv und simulierten Proxy-Headern. Er prüft mobile Breiten, Vorschau,
Wiederaufnahme, Vollstorno, JSON- und Feldfehler sowie Profil- und Logoänderungen.
Die [Betriebsabnahme](oberflaeche.md) umfasst den echten Login.

## Datenbanken und Verträge

Die Rezepte stehen im [justfile](../justfile). Die Server-Migration läuft mit
`just migrate`, der Modellabgleich mit `uv run invoices check-db`. Produktions-
und Testdatenbanken verwenden getrennte Umgebungsvariablen.

| Variable | Verwendung |
| --- | --- |
| `MAX_ATTACHMENT_MIB` | Gesamtgröße aller Anlagen in MiB, ganze Zahl von 5 bis 20, Standard 10. Für große Datenbankpakete siehe [Installation](installation.md). |
| `DATABASE_URL` | Standard `sqlite:///data/invoices.db`, alternativ `mariadb+pymysql://…` oder `mysql+pymysql://…` |
| `ARCHIVE_S3_CONFIG` | [S3-Ziele und optionale Verschlüsselung](archiv.md#s3-einrichten) mit Verweisen auf separate Umgebungsvariablen |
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
je Steuerfall. Für Regelbesteuerung, Mischbelege und Kleinunternehmer
entstehen Rechnung und Vollstorno in allen vier Vorlagen unter `data/demo/`. Der Lauf enthält
auch mehrseitige Belege mit Positionsbeschreibungen. Alle Beispiele sind
synthetisch.

Die [veraPDF-CLI](https://docs.verapdf.org/install/) muss im Suchpfad stehen.
Alternativ installiert das folgende Beispiel Version 1.30.4 mit geprüfter
Prüfsumme in ein neues Verzeichnis. Benötigt werden Java, Bash, curl, unzip
und shasum. Bei Sonderzeichen oder Leerzeichen im Projektpfad den
[Installationspfad anpassen](installation.md#nativ-mit-uv).

```bash
bash tools/install-verapdf.sh "$PWD/.venv/vera"
PATH="$PWD/.venv/vera:$PATH" just proof
```

Die Ausgabe `reference.pdf` ist ein Testbeleg. Nur ein erfolgreicher
Prozessabschluss gilt als bestanden. Typst erzeugt PDF/A-3b, factur-x ergänzt
CII und XMP. pypdf prüft ausgewählte sichtbare Werte und XMP.
`facturx.xml_check_xsd` prüft das XML gegen das XSD für EN 16931. SaxonC-HE
führt die lokalen XSLT-Prüfregeln mit ihren Codelisten aus. Eine absichtliche
Änderung von 3.808,00 € auf 3.809,00 € muss scheitern. veraPDF prüft das fertige PDF/A-3b. Die Prüfung deckt keine
fachliche Steuerentscheidung, freie Vorlagen oder Archivprozesse ab.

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
