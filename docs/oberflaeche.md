# Rechnungen mit Tinyauth und Caddy

Der Dienst liefert die deutsche Oberfläche unter `/ui/` selbst aus. Sie ist
standardmäßig deaktiviert. Ohne `UI_ENABLED=true` bleiben Seiten, Assets und
Schreibwege unregistriert. Die REST-API unter `/v1` verlangt weiterhin
API-Schlüssel. Ein Benutzer kann je Installation genau einem Aussteller
zugeordnet werden.

## PDF- und Bildanlagen

In beiden Eingabemodi lassen sich [PDF- und Bildanlagen](anlagen.md) auswählen,
beschreiben, verschieben und entfernen. Die Vorschau zeigt alle Seiten. Bei
JPG, JPEG und PNG kann je Bild die Metadatenentfernung gewählt werden. Die
Oberfläche warnt vor möglichen GPS-Daten und zeigt die Konvertierung von HEIC
und HEIF zu JPG an. Nach Freigabe steht die ausgegebene Datei in der
Belegansicht zum Download bereit.

## Voraussetzungen

1. Datenbank migrieren, Aussteller anlegen und veraPDF einrichten. Die Befehle
   stehen in der [README](../README.md). Für den Browser ist kein API-Schlüssel
   nötig.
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
   Dieses Geheimnis nur diesen beiden Prozessen zugänglich machen. Ein Wechsel
   invalidiert offene Freigaben. Caddys Admin-Schnittstelle privat halten.

## Konfiguration

Beispiel für einen bestehenden Mandanten. UUID, Anbieter und die zwei
`sub`-Werte ersetzen. Das gemeinsame Geheimnis separat als `UI_PROXY_SECRET`
setzen. Für diese Variable sind 32 bis 256 Zeichen aus Buchstaben, Ziffern,
Bindestrich und Unterstrich zulässig.

```bash
export UI_ENABLED=true
export UI_ORIGIN=https://rechnungen.example.org
export UI_PROVIDER=https://id.example.org
export UI_ACCESS='[
  {"provider":"https://id.example.org","sub":"benutzer-123","issuer_id":"108894ce-8863-4296-b322-e2a4b0861cfb","role":"editor"},
  {"provider":"https://id.example.org","sub":"benutzer-456","issuer_id":"108894ce-8863-4296-b322-e2a4b0861cfb","role":"viewer"}
]'
uv run --locked uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080 --no-access-log
```

`UI_ORIGIN` muss dem HTTPS-Ursprung im Browser entsprechen. Den Host als
ASCII-Namen ohne Pfad oder abschließenden Schrägstrich angeben. Der Dienst
normalisiert Großbuchstaben und den Standardport 443. Andere Ports müssen
in Konfiguration, Host und Browser-Ursprung übereinstimmen. Ohne vollständige
Konfiguration oder bei mehrfacher Zuordnung derselben Kennung bricht der Start
ab. Eine fehlende Aussteller-ID in der Datenbank führt beim Zugriff zu 403.
Änderungen an der Zuordnung brauchen einen Neustart aller Instanzen.

Für den [E-Mail-Versand](versand.md) dem jeweiligen `editor` in `UI_ACCESS`
gezielt `"manage_smtp":true` zum Verwalten des Firmenzugangs oder
`"send_invoice":true` zum Versenden und Lesen des Versandprotokolls geben.
Beide Rechte sind kombinierbar und standardmäßig aus. Ein `viewer` darf
keines davon erhalten.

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
Der UI-Host veröffentlicht keine API-Routen.

## Ausstellerprofil freischalten

Für Zugriff auf Anschrift, Steuerdaten, Zahlungsziel, IBAN und Logo
in `UI_ACCESS` **nur** bei ausgewählten Editoren das zusätzliche Recht setzen.
Dazu den jeweiligen Eintrag ersetzen. Beispiel für den ersten Benutzer oben

```json
{"provider":"https://id.example.org","sub":"benutzer-123","issuer_id":"108894ce-8863-4296-b322-e2a4b0861cfb","role":"editor","manage_issuer":true}
```

Ohne das Feld oder bei `false` bleibt der Zugang zur Profilseite gesperrt.
Das Recht muss ein JSON-Boolean sein. Bei `viewer` mit `true` bricht der Start
ab. Nach dem Ändern der Berechtigungen alle Instanzen neu starten und die
Seite neu laden. Die CSRF-Nachweise sind an die vergebenen Rechte gebunden.

Der Firmenname oben rechts öffnet die Einstellungen des Unternehmens.
Je nach Berechtigung stehen **Ausstellerprofil**, **Archivierung** und
**E-Mail-Versand** zur Verfügung. Der erste zugelassene Bereich öffnet sich
direkt. Ohne Einstellungsrechte ist der Firmenname kein Link.

Unter **Ausstellerprofil** (`/ui/issuer`) im Abschnitt **Gestaltung** eine
Vorlage auswählen. Für die Akzentfarbe das Farbfeld öffnen oder einen
Hex-Wert wie `#203C68` eingeben. **Zurücksetzen** stellt die Farbe der
gewählten Vorlage wieder her. **Profil speichern** übernimmt die Gestaltung
für neue Rechnungen dieses Unternehmens.

Profil und Logo separat speichern. Das Logo muss ein einzelnes PNG mit
höchstens 1024 × 1024 Pixeln und 256 KiB Eingabegröße sein. Nach der
Normalisierung sind höchstens 60 KiB erlaubt. Ein leeres IBAN-Feld entfernt
die Bankverbindung. Ausgestellte Rechnungen behalten ihren Datenstand.

Beide Aktionen schreiben nur mit der angezeigten Versionsnummer. Bei einem
Konflikt bleiben die eigenen Eingaben sichtbar. Den aktuellen Stand über den
Link im zweiten Tab öffnen, abgleichen und dort nur die gewünschten Änderungen
übernehmen. Vor einer Ausstellung mit geändertem Profil eine neue Vorschau
prüfen.

## Im Browser

- `viewer` kann Nummern und Referenzen exakt suchen, nach Status filtern,
  Details lesen sowie bestätigte PDF-Originale und XML herunterladen.
- `editor` kann zusätzlich eine Rechnung eingeben, die Vorlage wählen,
  die Vorschau prüfen und die Ausstellung bestätigen. Im Nummernfeld steht
  „Rechnungsnummer · VORSCHAU“. Die Vorschau reserviert keine Nummer. Bei
  geänderten Stammdaten, geänderter Vorlagenwahl oder anderem Ausstellungsdatum
  eine neue Vorschau erstellen. Ein Update der gewählten Vorlagendateien allein
  lässt die Freigabe gültig. Bei der Ausstellung gilt die aktuelle Fassung.
- Pro Position ist die Bezeichnung erforderlich. Die optionale Beschreibung
  erscheint darunter und darf bis zu 500 Zeichen auf acht Eingabezeilen
  enthalten. Im JSON-Modus heißen die Felder `description` und `details`.
- Ein Vollstorno braucht eine Begründung und eine gesonderte Bestätigung.
  Der ursprüngliche Beleg bleibt abrufbar. Solange das Storno in Prüfung
  oder Archivierung ist, führt ein Link zum laufenden Vorgang.
- Neue Rechnungen übernehmen die Gestaltung aus dem Ausstellerprofil.
  Unter **Gestaltung für diese Rechnung anpassen** können Sie für einen
  Beleg davon abweichen. Ohne Profilvorgabe gilt Klassisch. Im JSON-Modus
  übernimmt ein Auftrag ohne `template` die Profilvorgabe. Ein leeres Zahlungsziel
  übernimmt den Ausstellerstandard. Ändert sich die Steuerkategorie, bleiben
  die Formulareingaben erhalten. Die nächste Vorschau muss erneut angefordert
  werden. Im JSON-Modus die Kategorie ausdrücklich selbst anpassen.
- Texte mit von rechts nach links laufender Schrift und bestimmten
  Richtungssteuerzeichen können derzeit nicht zuverlässig gegen den
  maschinenlesbaren Teil geprüft werden. Der Dienst weist sie vor der
  Nummernvergabe ab. Namen im Fehlerfall nicht eigenmächtig abändern.
- Der Dienst speichert keine UI-Sitzung und setzt keine eigenen Cookies.
  Schreibzugriffe erfordern denselben Origin, einen eine Stunde gültigen
  benutzergebundenen CSRF-Nachweis und JSON. Auf `POST /ui/issuer/logo`
  ist ausschließlich `image/png` zulässig. Eine offene Eingabe vor dem
  Neuladen selbst sichern. Der Entwurf wird nicht auf dem Server gespeichert.

Ab 1050 CSS-Pixeln steht der Entwurf neben der Eingabe. In der schmalen
Ansicht kehrt „Zurück zur Eingabe“ ohne Datenverlust zum Formular oder JSON
zurück. Über „PDF öffnen“ lässt sich der Entwurf separat prüfen. Beim Wechsel
zur Eingabe oder Ändern des Auftrags verfällt die Vorschau. Die Ausstellung
bleibt eine eigene Bestätigung.

In der Detailansicht stehen Beleg-ID, Referenz, Status und gegebenenfalls
ein Verarbeitungshinweis. Für eine Fehlermeldung zu einer Anfrage den
Fehlercode und die Vorgangs-ID angeben. Keine Belegdaten oder Zugangsdaten
in Fehlermeldungen an Dritte übernehmen.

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
das Caddy-Image geladen. Im Zielsystem zusätzlich den echten Login mit beiden
Rollen, Abmeldung, gesperrtem Benutzer und fremdem Mandanten testen.
Prüfen, dass weder der Backend-Port noch `/ui/` am API-Eingang erreichbar sind.
Bei Ausfall von Tinyauth darf keine Anfrage zum Dienst durchgelassen werden.

## Archivwahl

Nur `editor` mit explizitem `"manage_archive": true` in `UI_ACCESS` erhält
den Bereich **Archivierung** in den Einstellungen und Zugriff auf `/ui/archive`. Diese Berechtigung gilt
unabhängig von der Profilpflege. Sie erlaubt das Abschalten der Archivierung
bis zur ersten verbindlich gespeicherten Rechnung. Bei einem Konflikt die
Seite neu laden und die [Archivwahl](vertraege.md#archivwahl-je-unternehmenskonto) prüfen.
