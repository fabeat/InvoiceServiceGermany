# Eine Plattform mit mehreren Unternehmen

Ein Unternehmensschlüssel bedient einen Aussteller auf den bisherigen Wegen
wie `/v1/invoices`. Ein Plattformschlüssel darf seine ausdrücklich vergebenen
Aktionen für **alle aktuellen und künftigen Unternehmen seiner Plattform**
ausführen. Eine Kanzlei und die Betreiberin der Plattform erhalten je ein
eigenes Ausstellerprofil. Für Rechnungen der Plattform an alle Kanzleien
immer denselben Plattformaussteller verwenden. So gibt es eine gemeinsame
Nummernfolge für diese Rechnungen und getrennte Folgen für die Kanzleien.

Für eine flüchtige Vorschau genügt
`POST /v1/issuers/firm_123/invoices/preview?persist=false` mit `invoice:preview`.
Ohne `persist` gilt dasselbe. Mit `persist=true` und dem zusätzlichen Recht
`draft:manage` entsteht nach der Prüfung ein Entwurf samt Anlagen.
`GET /v1/issuers/firm_123/drafts?offset=0` liefert die [Entwurfsliste](vertraege.md#entwürfe-verwalten)
dieses Unternehmens.

## Einrichtung im Container

1. Nach der [Installation](installation.md) einmalig eine Plattform anlegen.
   Mit der Compose-Konfiguration der eigenen Installation arbeiten.

   ```sh
   docker compose exec -T api invoices create-platform "Beispielplattform"
   ```

2. Die ausgegebene `platform_id` für die Zuordnung verwenden. Globale
   Einstellungen und Anmeldeberechtigungen bleiben in der Containerumgebung.
   Für die [Oberfläche hinter Tinyauth](oberflaeche.md#konfiguration) die
   passenden Werte in `UI_ACCESS` hinterlegen. Synthetisches Beispiel mit
   einer Administration und einem separaten Benutzer für ein Unternehmen.

   ```json
   [
     {"provider":"https://accounts.google.com","sub":"admin-123","role":"admin","platform_id":"f8638ff7-6c8c-486f-9f92-818ff03c6123"},
     {"provider":"https://accounts.google.com","sub":"firma-456","role":"editor","issuer_id":"108894ce-8863-4296-b322-e2a4b0861cfb","manage_issuer":true}
   ]
   ```

   `provider` muss `UI_PROVIDER` entsprechen. Für `sub` die stabile
   Anmeldekennung verwenden. Jede Kennung darf nur einmal vorkommen.
   Bestehende Einträge beibehalten, soweit sie weiter gelten sollen.
   Nach Änderungen alle Instanzen mit aktualisierter Umgebung neu erstellen.
   Plattformen, Zuordnungen und Schlüsselprüfwerte liegen in der Datenbank.
   Ohne Oberfläche genügt die CLI für die Ersteinrichtung.

3. Als `admin` unter `/ui/` die **Unternehmen und Schlüssel** öffnen.
   **Unternehmen anlegen** erstellt eine neue Firma. Mit **Unternehmen wechseln**
   die Verwaltung aus einem geöffneten Unternehmen aufrufen. Die Auswahl steht
   in der Adresse des Tabs. Die Rechte prüft der Dienst bei jedem Aufruf.
   Ein Admin darf alle Firmen seiner Plattform einschließlich deren Rechnungen,
   Archivwahl und E-Mail-Versand verwalten. Direkte Firmenzugänge mit `viewer`
   oder `editor` haben keine Plattform- oder Schlüsselverwaltung.

4. Unter **Plattformschlüssel erstellen** nur benötigte Rechte auswählen.
   **Unternehmensschlüssel erstellen** ist nach der Firmenauswahl verfügbar.
   Alternativ einen Plattformschlüssel im privaten Terminal erzeugen.

   ```sh
   docker compose exec -T api invoices create-platform-key "$PLATFORM_ID" \
     --scope issuer:create --scope issuer:read --scope invoice:preview \
     --scope invoice:issue --scope invoice:read
   ```

   Den einmal angezeigten Schlüssel direkt im geschützten Speicher des
   aufrufenden Backends hinterlegen. Die Kennung (`digest`) dient dem Widerruf.
   Zum Wechsel einen zweiten Schlüssel mit den nötigen Rechten erzeugen, die
   Integration umstellen und danach den alten über **Widerrufen** oder
   `invoices revoke-key "$DIGEST"` sperren. Schlüssel bleiben bis zum Widerruf
   gültig. Ein API-Schlüssel ermöglicht keine Anmeldung an der Oberfläche.

## Bestehendes Unternehmen zuordnen

Ein bestehendes Unternehmen gehört nach dem Update keiner Plattform an.
Nur der lokale Betreiber kann es einmalig zuordnen. Damit erhalten der Admin
und vorhandene Plattformschlüssel gemäß ihren Rechten Zugriff **auch auf den
Altbestand**. Vorher Plattform, Aussteller und Berechtigung prüfen. Bestehende
Firmenzugänge und Unternehmensschlüssel bleiben gültig.

```sh
docker compose exec -T api invoices link-issuer "$PLATFORM_ID" "$ISSUER_ID" firm_123 --confirm
```

Eine automatische Übernahme nach Name, Steuernummer oder Kennung findet nicht
statt. Ein Aussteller kann höchstens einer Plattform angehören. Es gibt keinen
Wechsel zwischen Plattformen über die API oder Oberfläche.

## Aufrufe aus dem Backend

Der zentrale Schlüssel bleibt im Backend. Das Backend prüft die Rechte seiner
eigenen Benutzer und bestimmt die zulässige Firmenkennung aus dem Geschäftsvorgang.
Ein frei vom Browser übermittelter Firmenwert genügt dafür nicht.
Den Dienst über ein geschütztes Netz und TLS anbinden. Der öffentliche
Tinyauth-Zugang der Oberfläche veröffentlicht keine API.

Jeder Aufruf benötigt `X-API-Key`. Mit `POST /v1/issuers` und dem Recht
`issuer:create` das vollständige Profil mit einer festen `external_id` senden.

```json
{
  "external_id": "firm_123",
  "name": "Beispielkanzlei",
  "street": "Musterweg 1",
  "postal_code": "20095",
  "city": "Hamburg",
  "country": "DE",
  "tax_number": "22/123/45678",
  "tax_category": "standard",
  "invoice_prefix": "KM"
}
```

Die Kennung besteht aus 1 bis 64 Kleinbuchstaben a–z, Ziffern, Bindestrichen
oder Unterstrichen und beginnt mit Buchstabe oder Ziffer. Keine Klarnamen
oder Mandatsdaten verwenden. Bei HTTP 201 die Zuordnung speichern. Bei
verlorener Antwort oder HTTP 409 die bestehende Zuordnung und das Profil
prüfen. Dieselbe Kennung kann bei einer anderen Plattform etwas anderes bedeuten.

| Aufruf | Recht |
| --- | --- |
| `GET /v1/issuers` | `issuer:read` |
| `GET /v1/issuers/firm_123` | `issuer:read` |
| `PATCH /v1/issuers/firm_123` mit `X-Issuer-Version` | `issuer:write` |
| `GET` und `POST` unter [`/v1/issuers/firm_123/drafts`](vertraege.md#gründungsmodus-und-entwürfe) | `draft:manage` |
| `POST /v1/issuers/firm_123/invoices/preview` | `invoice:preview` |
| `POST /v1/issuers/firm_123/invoices` mit `Idempotency-Key` | `invoice:issue` |
| `GET /v1/issuers/firm_123/invoices/{invoice_id}/pdf` | `invoice:read` |
| `GET /v1/issuers/firm_123/exports/accounting?period=2026-Q1` | `invoice:read` |

Für [Auftrag und Wiederholung](vertraege.md#api) dieselbe Kennung pro
Geschäftsvorgang und Aussteller sichern. Der Dienst vergibt Nummer und
Beleg-ID. Die Adresse aus `Location` behält den Firmenkontext. Die
[API-Referenz](api.md) enthält auch Stornos, Versand, Anlagen und Archivwahl.

`platform_events` erfasst freigegebene API-Zugriffe mit Plattform,
gegebenenfalls Aussteller, Zeitpunkt, Aktion und Schlüsselprüfwert. Eine
Zugriffsfreigabe belegt keinen erfolgreichen Abschluss. Für Belegstatus und
Archivierung die Belegantwort und den Verlauf prüfen. Anlage, Zuordnung
und Schlüsselverwaltung werden mit Betreiber-, Anmelde- oder Schlüsselbezug
erfasst. Für die Zuordnung zu einzelnen Personen im aufrufenden System
führt die Plattform ihr eigenes Protokoll.
