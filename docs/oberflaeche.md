# Rechnungen mit Tinyauth und Caddy

Der Dienst liefert die optionale deutsche Oberfläche unter `/ui/` direkt
aus dem Python-Paket. FastAPI liefert Jinja-Vorlagen, CSS und JavaScript ohne
Frontend-Build, CDN oder Node-Prozess aus. Ohne `UI_ENABLED=true` sind
UI-Seiten, Assets und Schreibwege nicht registriert. Die REST-API unter
`/v1` verlangt weiterhin API-Schlüssel. Alle Rechnungsprozesse bleiben ohne
Oberfläche über die [API](vertraege.md) und die [CLI](cli.md) nutzbar.

Die Oberfläche dient der Prüfung von Integrationen und der eigenständigen
Rechnungsstellung. Sie verwendet dieselben Anwendungsfälle wie die API.
Ein Firmenzugang gehört zu einem Aussteller. Ein Plattform-Admin kann zwischen
den Unternehmen der eigenen Plattform wechseln.

## Ein Unternehmen in Gründung einrichten

1. Unter **Unternehmen und Schlüssel** das Unternehmen anlegen. Steuernummer
   und USt-IdNr. leer lassen, solange keine für das Unternehmen passende
   Kennung vorliegt. Keine persönliche Steuer-ID und keine Platzhalter eintragen.
2. **Neue Rechnung** öffnen und die Rechnungsdaten ausfüllen. Mit
   **Entwurf speichern** die Eingaben in der Datenbank des Unternehmens sichern.
   Die PDF-Vorschau ist unabhängig vom Speichern möglich.
3. In der Rechnungsübersicht unter **Gespeicherte Entwürfe** die Eingaben
   öffnen, ändern oder löschen. Bearbeiter desselben Unternehmens haben
   gemeinsam Zugriff. Bei einem Versionskonflikt den aktuellen Stand prüfen
   oder die eigenen Eingaben als neuen Entwurf speichern.
4. Sobald die Kennung vorliegt, im **Ausstellerprofil** die Steuernummer
   oder deutsche USt-IdNr. eintragen und speichern. Der Gründungsmodus endet
   automatisch. Die archivierten Originale und gespeicherten Entwürfe bleiben
   unverändert. Die Steuereinordnung separat prüfen. Ab der ersten
   Rechnung muss mindestens eine der beiden Kennungen hinterlegt bleiben.
   Beide Felder können Sie ändern, etwa bei einem Umzug.
5. Entwurf öffnen, gegebenenfalls Anlagen hinzufügen, Archivwahl und Präfix
   prüfen. Eine neue Vorschau erstellen und die Ausstellung bestätigen.
   Erst mit der Nummernvergabe verschwindet dieser Entwurf aus der Liste.

Der Dienst speichert nur vollständig ausgefüllte, strukturell gültige
Rechnungseingaben mit den ausgewählten [Anlagen](anlagen.md).
Beim erneuten Öffnen können Sie Dateien ergänzen, entfernen, umsortieren
oder ersetzen. HEIC und HEIF werden beim Speichern zu JPEG. Wenn Sie
Bildmetadaten entfernen lassen, enthält der gespeicherte Entwurf nur
die bereinigte Fassung. Bewahren Sie benötigte Originaldateien selbst auf.
Eine Vorschau allein speichert keinen Entwurf. Bei unklarer Antwort die Entwurfsübersicht in einem zweiten
Tab prüfen. Fehlt der Stand, lässt sich die Eingabe als Kopie sichern. Siehe auch [Entwürfe in der API](vertraege.md#gründungsmodus-und-entwürfe).

## Voraussetzungen

1. Datenbank migrieren, Aussteller anlegen und veraPDF einrichten. Die Befehle
   für beide Betriebsarten stehen in der [Installationsanleitung](installation.md).
   Für den Browser ist kein API-Schlüssel nötig.
2. Einen eigenen HTTPS-Host für die UI einrichten. Auf diesem Host Tinyauth
   ausschließlich mit **einem** OIDC-Anbieter betreiben. Andere Anmeldemethoden,
   weitere Anbieter und Ausnahmen von der Authentifizierung ausschließen.
   [Tinyauth liefert die OIDC-Kennung als Remote-Sub](https://tinyauth.app/docs/reference/headers/).
   Dieser Header belegt für sich genommen nicht, von welchem Anbieter er stammt.
   Der Dienst prüft selbst keine OIDC-Tokens. Die Bindung an den konfigurierten
   Anbieter muss deshalb bereits am Login erfolgen.
3. Das Backend nur für den Reverse-Proxy erreichbar machen. Auf demselben Host
   an Loopback binden, in Containern ein privates Netzwerk ohne veröffentlichten
   Backend-Port verwenden. Über Hostgrenzen den internen Transport verschlüsseln.
   Einen separaten API-Eingang auf `/v1/` beschränken und alle UI-Identitätsheader
   entfernen. Keine Request-Bodies, Cookies, Schlüssel oder Suchparameter loggen.
4. Eine zufällige Zeichenfolge aus mindestens 32 Zufallsbytes für Proxy und Dienst
   bereitstellen, etwa über einen Secret-Manager mit `openssl rand -hex 32`.
   Dieses Geheimnis nur diesen beiden Prozessen zugänglich machen. Nach einem
   Wechsel die Browserseite neu laden, da vorhandene CSRF-Nachweise ungültig
   sind. Caddys Admin-Schnittstelle privat halten.

## Konfiguration

Die Rollen kommen aus der Containerumgebung. Für die Verwaltung mehrerer
Unternehmen siehe [Plattform einrichten](plattformen.md). Ein `admin` erhält
eine Plattform und kann dort Unternehmen anlegen, zwischen ihnen wechseln
und beide Schlüsselarten verwalten. Innerhalb eines ausgewählten Unternehmens
hat er alle Bearbeitungsrechte einschließlich Archivierung und Versand.
Die folgenden Einzelrechte betreffen den direkten Zugang zu einem Unternehmen.


Beispiel für einen bestehenden Mandanten. UUID, Anbieter und die zwei
`sub`-Werte ersetzen. Das gemeinsame Geheimnis separat als `UI_PROXY_SECRET`
bereitstellen. Für diese Variable sind 32 bis 256 Zeichen aus Buchstaben, Ziffern,
Bindestrich und Unterstrich zulässig.

```bash
export UI_ENABLED=true
export UI_ORIGIN=https://rechnungen.example.org
export UI_PROVIDER=https://id.example.org
export UI_ACCESS='[
  {"provider":"https://id.example.org","sub":"benutzer-123","issuer_id":"108894ce-8863-4296-b322-e2a4b0861cfb","role":"editor"},
  {"provider":"https://id.example.org","sub":"benutzer-456","issuer_id":"108894ce-8863-4296-b322-e2a4b0861cfb","role":"viewer"}
]'
```

`UI_ORIGIN` muss dem HTTPS-Ursprung im Browser entsprechen. Den Host als
ASCII-Namen ohne Pfad oder abschließenden Schrägstrich angeben. Der Dienst
normalisiert Großbuchstaben und den Standardport 443. Andere Ports müssen
in Konfiguration, Host und Browser-Ursprung übereinstimmen. Ohne vollständige
Konfiguration oder bei mehrfacher Zuordnung derselben Kennung bricht der Start
ab. Eine fehlende Aussteller-ID in der Datenbank führt beim Zugriff zu 403.
Änderungen an der Zuordnung brauchen einen Neustart aller Instanzen.

`viewer` kann Belege lesen und herunterladen. Über **Buchhaltung** können
Leser und Bearbeiter [ganze Zeiträume exportieren](buchhaltung.md#abruf)
und den Verlauf ihres Unternehmens einsehen. `editor` kann zusätzlich
Rechnungen ausstellen und stornieren. Für einzelne Editoren lassen sich
`manage_issuer`, `manage_archive`, `manage_smtp` und `send_invoice` jeweils
als JSON-Boolean auf `true` setzen. Die Zusatzrechte sind standardmäßig aus.
Bei `viewer` mit einem dieser Rechte bricht der Start ab. Die [Archivwahl](#archivwahl)
und der [E-Mail-Versand](versand.md) sind unabhängig von der Profilpflege.
`manage_smtp` erlaubt die Verwaltung des SMTP-Zugangs. `send_invoice`
erlaubt den Versand und das Lesen des Versandprotokolls.

Für den nativen Betrieb den Dienst nach der [Installation](installation.md#nativ-mit-uv)
mit der UI-Konfiguration starten.

```bash
uv run --locked uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080 \
  --no-access-log --no-proxy-headers
```

Caddy benötigt `UI_PROXY_SECRET` sowie diese Werte für das
[Beispiel-Caddyfile](../examples/Caddyfile) auf demselben Host.

```bash
export UI_HOST=rechnungen.example.org
export TINYAUTH_UPSTREAM=127.0.0.1:3000
export INVOICE_UPSTREAM=127.0.0.1:8080
caddy validate --config examples/Caddyfile --adapter caddyfile
caddy run --config examples/Caddyfile --adapter caddyfile
```

Die [Caddy-Integration von Tinyauth](https://tinyauth.app/docs/community/caddy/)
setzt einen separat konfigurierten Login-Host voraus. Die Reihenfolge im
`route`-Block ist wichtig. Caddy entfernt vom Client gelieferte Identitätsdaten,
prüft die Anmeldung über [Forward Auth](https://caddyserver.com/docs/caddyfile/directives/forward_auth)
und übernimmt nur `Remote-Sub` aus der erfolgreichen Antwort. Erst am internen
Eingang des Dienstes ergänzt Caddy den geheimen Header `X-UI-Proxy-Secret`.
Der UI-Host veröffentlicht keine API-Routen. Für Docker Compose siehe
[Oberfläche hinter Tinyauth](installation.md#oberfläche-hinter-tinyauth).

## Ausstellerprofil freischalten

Für Zugriff auf Anschrift, Steuerdaten, Zahlungsdaten und Logo
in `UI_ACCESS` nur bei ausgewählten Editoren `manage_issuer` setzen.
Beispiel für den ersten Benutzer oben

```json
{"provider":"https://id.example.org","sub":"benutzer-123","issuer_id":"108894ce-8863-4296-b322-e2a4b0861cfb","role":"editor","manage_issuer":true}
```

Ohne das Feld oder bei `false` bleibt der Zugang zur Profilseite gesperrt.
Nach dem Ändern der Berechtigungen alle Instanzen neu starten und die
Seite neu laden. Die CSRF-Nachweise sind an die vergebenen Rechte gebunden.

Der Firmenname oben rechts öffnet die Einstellungen des Unternehmens.
Je nach Berechtigung stehen **Ausstellerprofil**, **Archivierung** und
**E-Mail-Versand** zur Verfügung. Der erste zugelassene Bereich öffnet sich
direkt. Ohne Einstellungsrechte ist der Firmenname kein Link.

Unter **Ausstellerprofil → Steuern und Nummerierung** lässt sich das
**Rechnungspräfix** bis zur ersten Nummernvergabe ändern. Das Feld zeigt
eine Beispielnummer, etwa `FG-RE-2026-000001`. **Profil speichern** übernimmt
den Wert. Eine Vorschau lässt das Feld offen. Sobald der Dienst die erste
Nummer gespeichert hat, bleibt das Präfix auch nach einem Storno und im
nächsten Kalenderjahr gesperrt. Die übrigen Profildaten bleiben bearbeitbar.

Unter **Ausstellerprofil → Steuern und Nummerierung** den **Standardsteuersatz**
auswählen. **Keine Vorgabe** verwendet bei ausgewiesener Umsatzsteuer
den Regelsatz. **Eigener Satz** akzeptiert Komma oder Punkt und bis zu
zwei Nachkommastellen. Bei der Kleinunternehmerregelung entfällt die Auswahl.

Unter **Ausstellerprofil → Zahlungsdaten** das Zahlungsziel in Tagen
festlegen. Für Überweisungen die deutsche **IBAN** eintragen. Dazu lassen
sich **BIC** und **Bankname** unabhängig voneinander ergänzen. Die Oberfläche
entfernt Leerzeichen aus der IBAN und wandelt Kleinbuchstaben der BIC in
Großbuchstaben um. Die BIC muss 8 oder 11 Zeichen haben. Die Zuordnung von
Bank und BIC zur IBAN bitte selbst prüfen.

Mit **Profil speichern** übernehmen Sie die Angaben für neue Rechnungen
dieses Unternehmens. Erstellen Sie bei offenen Entwürfen eine neue Vorschau.
Das PDF zeigt die Bankverbindung beim Zahlungsziel. Das eingebettete XML
enthält die IBAN und bei Angabe die BIC. Der Bankname steht nur im PDF.
Zum Entfernen der gesamten Bankverbindung alle drei Felder leeren und
speichern. Bereits ausgestellte Originale bleiben unverändert.

Unter **Ausstellerprofil** (`/ui/issuer`) im Abschnitt **Gestaltung** eine
Vorlage auswählen. Für die Akzentfarbe das Farbfeld öffnen oder einen
Hex-Wert wie `#203C68` eingeben. **Zurücksetzen** stellt die Farbe der
gewählten Vorlage wieder her. **Profil speichern** übernimmt die Gestaltung
für neue Rechnungen dieses Unternehmens.

Der [Vorlagenvergleich](vorlagen.md) zeigt alle vier Designs mit und ohne Logo.
Bei **Minimal** und **Schlicht** steht die Firmenanschrift rechts oben.
Links oben erscheint das Logo, sofern eines hinterlegt ist. Die kleine
Rücksendezeile steht direkt über der Empfängeranschrift. Für den Versand
im Fensterumschlag die Vorschau in Originalgröße ausdrucken und den Sitz
der Anschrift prüfen, besonders bei langen Firmennamen.

Profil und Logo separat speichern. Das Logo muss ein einzelnes PNG mit
höchstens 1024 × 1024 Pixeln und 256 KiB Eingabegröße sein. Nach der
Normalisierung sind höchstens 60 KiB erlaubt. Ausgestellte Rechnungen behalten ihren Datenstand.

Beide Aktionen schreiben nur mit der angezeigten Versionsnummer. Bei einem
Konflikt bleiben die eigenen Eingaben sichtbar. Den aktuellen Stand über den
Link im zweiten Tab öffnen, abgleichen und dort nur die gewünschten Änderungen
übernehmen. Vor einer Ausstellung mit geändertem Profil eine neue Vorschau
prüfen.

## Im Browser

- `viewer` kann Nummern und Referenzen exakt suchen, nach Status filtern,
  Folgeseiten öffnen und Details sowie bestätigte PDF-Originale und XML abrufen.
- `editor` kann zusätzlich eine Rechnung eingeben, die Vorlage wählen,
  die Vorschau prüfen und die Ausstellung bestätigen. Im Nummernfeld steht
  „Rechnungsnummer · VORSCHAU“. Die Vorschau reserviert keine Nummer.
- Wählen Sie je Position Stück, Minuten, Stunden, Tage, Wochen, Monate,
  Jahre, Kilometer oder eine Pauschale. Für einen halben Tag tragen Sie
  als Menge `0,5` und als Einzelpreis den vollen Tagessatz ein.
- Bei **Pauschale** geben Sie eine ganze Anzahl und den Nettopreis je
  Pauschale ein. Zwei Anfahrten zu je 50 € ergeben 100 € netto. Bei
  Menge 1 steht im PDF „Pauschale“, bei Menge 2 „2 Pauschalen“.
  Belege fügen Sie unter **Anlagen** hinzu.
- **Rabatt (%)** gilt für die jeweilige Position. Lassen Sie das Feld leer
  oder geben Sie einen Wert zwischen `0,01` und `99,99` ein. Bei 600 € netto
  und `12,5` zieht der Dienst 75 € vor der Steuer ab. In der Vorschau sehen
  Sie den Rabatt unter der Leistung und rechts den verbleibenden Nettobetrag.
- Unter **Ausstellerprofil → Kontakt für Rückfragen** können Sie Name,
  E-Mail und Telefon einzeln hinterlegen. In einer Rechnung können Sie den
  Profilkontakt übernehmen, ausblenden oder für diesen Beleg ersetzen.
  Den Kontakt beim Empfänger tragen Sie direkt auf der Rechnung ein.
  Beide Kontakte erscheinen im PDF und im eingebetteten XML. Die E-Mail
  für den Versand wählen Sie gesondert aus.
- Pro Position ist die Bezeichnung erforderlich. Die optionale Beschreibung
  erscheint darunter und darf bis zu 500 Zeichen auf acht Eingabezeilen
  enthalten. Im JSON-Modus heißen die Felder `description` und `details`.
  Der [Beispielauftrag](../examples/invoice.json) zeigt die Bezeichnung.
  Die [Schnittstellenbeschreibung](vertraege.md#positionen)
  erläutert die optionale Beschreibung.
- Für ein Vollstorno öffnen Sie die ausgestellte Rechnung und wählen unten
  **Stornieren**. Geben Sie den Grund ein und wählen Sie **Storno bestätigen**.
  Sie erhalten einen eigenen Gegenbeleg. Das Original bleibt abrufbar.
  Während der Prüfung oder Archivierung führt ein Link zum laufenden Vorgang.
  Dieselbe Funktion gibt es mit dem Recht `invoice:cancel` für
  [Unternehmensschlüssel](api.md#operation-14) und
  [Plattformschlüssel](api.md#operation-45).

**Wie im Profil** übernimmt für jede Position die aktuelle Vorgabe.
Abweichende Sätze bleiben bei einem Wechsel der Vorgabe erhalten. Vor
der Ausstellung die neue Vorschau prüfen. Der Regelsatz beträgt 19 %,
der ermäßigte Satz 7 %. Der Leistungszeitraum ändert diese Werte nicht.
Unter **Eigener Satz** können Sie z. B. `16` oder `5` eingeben.
Die [Steuersatzregeln](vertraege.md#steuersätze) beschreiben die Vorgaben
und die Grenzen der Prüfung.

Neue Rechnungen übernehmen die Gestaltung aus dem Ausstellerprofil.
Unter **Gestaltung für diese Rechnung anpassen** können Sie für einen
Beleg davon abweichen. Ohne Profilvorgabe gilt Klassisch. Im JSON-Modus
übernimmt ein Auftrag ohne `template` die Profilvorgabe. Ein leeres Zahlungsziel
übernimmt den Ausstellerstandard. Die [Gestaltung](vertraege.md#gestaltung)
beschreibt die Vorlagen und Farbwerte.

Das Formular ist der Einstieg. Im JSON-Modus lässt sich der Beispielauftrag
direkt prüfen. Der Rückweg ins Formular setzt vollständig darstellbare Daten
und die passende Steuerkategorie voraus. Positionen lassen sich per Tastatur
hinzufügen. Feldhinweise führen zum betroffenen Feld oder zur JSON-Eingabe.
Bei geänderter Steuerkategorie bleiben die Formulareingaben erhalten. Im
JSON-Modus die Kategorie ausdrücklich selbst anpassen.

Ab 1050 CSS-Pixeln steht der Entwurf neben der Eingabe. In der schmalen
Ansicht kehrt **Zurück zur Eingabe** ohne Datenverlust zum Formular oder JSON
zurück. Über **PDF öffnen** lässt sich der Entwurf separat prüfen. Beim Wechsel
zur Eingabe oder Ändern des Auftrags verfällt die Vorschau. Die Ausstellung
bleibt eine eigene Bestätigung. Bei geänderten Stammdaten, geänderter
Vorlagenwahl oder anderem Ausstellungsdatum eine neue Vorschau erstellen.
Ein Update der gewählten Vorlagendateien allein lässt die Freigabe gültig.
Bei der Ausstellung gilt die aktuelle Fassung.

Texte mit von rechts nach links laufender Schrift und bestimmten
Richtungssteuerzeichen können derzeit nicht zuverlässig gegen den
maschinenlesbaren Teil geprüft werden. Der Dienst weist sie vor der
Nummernvergabe ab. Namen im Fehlerfall nicht eigenmächtig abändern.

Der Server berechnet Beträge und Steuern. Alle Schreibvorgänge prüfen Rolle
und Aussteller serverseitig. Der Dienst speichert keine UI-Sitzung und setzt
keine eigenen Cookies. Schreibzugriffe erfordern denselben Origin und einen
benutzergebundenen CSRF-Nachweis mit einer Stunde Gültigkeit. Die Oberfläche sendet JSON,
bei Rechnungen mit Anlagen `multipart/form-data` an `/ui/preview` und
`/ui/issue`. Auf `POST /ui/issuer/logo` ist ausschließlich `image/png`
zulässig. Vor dem Neuladen offene Änderungen ausdrücklich als Entwurf speichern.

In der Detailansicht stehen die kopierbare Beleg-ID, Referenz, Status und
gegebenenfalls ein Verarbeitungshinweis. Für eine Fehlermeldung zu einer
Anfrage den Fehlercode und die Vorgangs-ID angeben. Keine Belegdaten oder
Zugangsdaten in Fehlermeldungen an Dritte übernehmen.

## Eine Rechnung duplizieren

Öffnen Sie als Bearbeiter eine ausgestellte Rechnung und wählen Sie unten
**Duplizieren**. Das geht auch beim Original nach einem Storno. Der
Stornobeleg selbst kann nicht als Vorlage dienen.

- **Nur Empfängerdaten** übernimmt Name, Anschrift, Kundentyp und
  Ansprechpartner. Sie beginnen mit einer leeren Position und dem heutigen
  Datum als Leistungszeitraum. Für die übrigen Angaben gelten die aktuellen
  Profilvorgaben.
- **Komplette Rechnung** übernimmt zusätzlich Positionen mit Preisen und
  Rabatten, Leistungszeitraum, Zahlungsziel in Tagen, Gestaltung, die Wahl
  des Absenderkontakts und die archivierten Anlagen. Prüfen Sie vor der
  Ausstellung besonders den Zeitraum und entfernen Sie überholte Anlagen.
  Überschreiten die Anlagen die heutige Größenbegrenzung, entfernen Sie
  vor der Vorschau oder dem Speichern einzelne Dateien aus der Kopie.
  Sind die Dateien nicht vollständig abrufbar, können Sie stattdessen nur
  die Empfängerdaten übernehmen.

Die Kopie gehört immer zum selben Unternehmen. Es gilt dessen aktuelles
Profil. **Wie im Profil** verwendet den heutigen Profilsteuersatz, auch
wenn auf dem Original ein anderer Satz galt. Ausdrücklich gewählte
Positionssätze bleiben erhalten, soweit das Profil einen Steuerausweis
zulässt. Bei der Kleinunternehmerregelung entfallen sie.
Prüfen Sie die neu berechneten Beträge in der Vorschau.

Die Kopie hat keine Rechnungsnummer, externe Referenz oder Versandadresse.
**Entwurf speichern** legt einen neuen Eintrag an. Beim Öffnen oder Verlassen
der Kopie wird nichts gespeichert, versendet oder storniert. Das Original
und bestehende Entwürfe bleiben unverändert.

## PDF- und Bildanlagen

Die [Bedienung von PDF- und Bildanlagen](anlagen.md#bedienung) gilt für
Formular und JSON-Eingabe. Dort stehen auch die Hinweise zu Metadaten,
Konvertierung und Einzelabruf.

## Wenn die Antwort nach dem Ausstellen fehlt

Den gleichen Tab neu laden. Vor dem Senden speichert die Oberfläche einen
zufälligen Auftragsschlüssel im `sessionStorage`, getrennt nach Benutzer und
Aussteller. Die Statusabfrage öffnet den zugehörigen Beleg, sobald sie ihn
findet. Das gilt auch für laufende und fehlgeschlagene Aufträge. Wurde bisher
kein Beleg gefunden, kann die Eingabe mit demselben Schlüssel wiederholt werden.
Schlägt die Abfrage fehl, bleibt die Eingabe bis zur erneuten Prüfung gesperrt.

Der Tab speichert dafür weder Rechnungsdaten noch PDF oder API-Schlüssel.
Mit einem anderen Tab, Gerät oder nach Löschen des Sitzungsspeichers steht
die Zuordnung möglicherweise nicht mehr zur Verfügung. Dann zuerst in der
Belegliste prüfen, ob der Auftrag bereits vorliegt.

## Abnahme vor dem Einsatz

`just proxy-check` prüft das Caddyfile mit Docker in einem netzlosen Container
gegen simulierte Antworten von Tinyauth und Backend. Beim ersten Lauf wird
das Caddy-Image geladen. Die [HTTP-Tests](../tests/acceptance/test_issuer_ui.py)
prüfen unter anderem Ausstellergrenzen, Berechtigungen, konkurrierende
Profiländerungen, ungültige Logos und die Übereinstimmung von API und UI.
Die [Browserprüfung](entwicklung.md#browserprüfung) beschreibt den Lauf mit
Chromium. Der [Compose-Test](entwicklung.md#installationen-prüfen) prüft den
Anmeldeweg mit einem lokalen Testanbieter.

Im Zielsystem zusätzlich den echten Login mit allen eingerichteten Rollen, Abmeldung,
gesperrtem Benutzer und fremdem Mandanten testen. Prüfen, dass weder der
Backend-Port noch `/ui/` am API-Eingang erreichbar sind. Bei Ausfall von
Tinyauth darf keine Anfrage zum Dienst durchgelassen werden.

## Archivwahl

Beim direkten Unternehmenszugang erhält nur `editor` mit explizitem `"manage_archive": true` in `UI_ACCESS`
den Bereich **Archivierung** in den Einstellungen und Zugriff auf
`/ui/archive`. Diese Berechtigung gilt unabhängig von der Profilpflege.
Sie erlaubt das Ändern der Archivwahl bis zur ersten verbindlich gespeicherten
Rechnung. **S3 · verschlüsselt** bestätigt, dass der Dienst die PDF vor dem
Upload verschlüsselt. Schlüssel verwaltet der Betreiber gemäß der
[Archivanleitung](archiv.md#clientseitige-verschlüsselung-für-s3).
Entfernt der Betreiber vor der ersten Rechnung diese Verschlüsselung, bleibt
die bisherige Auswahl gesperrt, bis Sie sich entscheiden. Um direkt zu S3
ohne clientseitige Verschlüsselung zu wechseln, wählen Sie das unverschlüsselte
Ziel aus, speichern Sie die Archivwahl und bestätigen Sie die Rückfrage.
Wenn die Änderung unbeabsichtigt war, brechen Sie ab und informieren Sie den
Betreiber. Bei einem Konflikt die Seite neu laden und die
[Archivwahl](vertraege.md#archivwahl-je-unternehmenskonto) prüfen.
