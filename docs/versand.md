# E-Mail-Versand je Unternehmen

Jedes Unternehmenskonto startet mit ausgeschaltetem Versand. Auch bei vorhandener
globaler Konfiguration muss das Unternehmen den Versand ausdrücklich aktivieren.
Die Einstellung bestimmt die Verbindung. Jeder Versand braucht zusätzlich eine
Empfängeradresse und einen eigenen Auftrag. Ohne Versandauftrag bleiben
Ausstellung, Storno, Archivierung und Abruf wie bisher möglich.

## Eigenen SMTP-Zugang einrichten

1. Einmalig einen Fernet-Schlüssel erzeugen, getrennt von der Datenbank sichern
   und allen Instanzen sowie der Betreiber-CLI als `SMTP_ENCRYPTION_KEY` über
   einen Secret-Manager bereitstellen. Beispiel zur Erzeugung in geschützter
   Umgebung, ohne die Ausgabe zu protokollieren oder ins Repository zu legen.

   ```bash
   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

2. In der [Oberfläche](oberflaeche.md) über den Firmennamen unter **E-Mail-Versand** die Versandart
   **Eigener SMTP-Zugang** wählen. Server, Port, Benutzername, Passwort,
   Absenderadresse und Anzeigename eintragen und speichern. Die Konfiguration
   gehört dem angemeldeten Unternehmen. Beim Speichern findet kein Testversand statt.
3. Einen ausgestellten Beleg öffnen, die Zieladresse im Versanddialog prüfen und
   den Versand bestätigen. Den Beleg neu laden, um das Ergebnis zu sehen.

Alternativ mit dem Recht `smtp:manage` zuerst `GET /v1/issuer/smtp` aufrufen.
Die aktuelle `version` in `PUT /v1/issuer/smtp` übernehmen. Beispiel für die
erste Einrichtung mit synthetischen Angaben, Passwort zur Laufzeit einsetzen.

```json
{
  "version": 1,
  "mode": "company",
  "server": {
    "host": "smtp.example.org",
    "port": 587,
    "security": "starttls",
    "username": "rechnung@example.org",
    "sender": "rechnung@example.org",
    "sender_name": "Musterfirma GmbH"
  },
  "password": "<aus dem Secret-Manager>"
}
```

Die lokale CLI bietet `uv run invoices get-smtp "$ISSUER_ID"` und
`uv run invoices set-smtp "$ISSUER_ID"`. Letzteres liest denselben JSON-Auftrag
von der Standardeingabe. Keine Zugangsdaten in Befehlsargumenten oder Logs
ablegen. API und UI nur über geschützte Verbindungen bereitstellen.

Bei Versionskonflikt (409, `smtp_changed`) neu lesen und Änderungen abgleichen.
Das Passwort wird verschlüsselt gespeichert und beim Lesen durch die Angabe
`password_set` ersetzt. Beim Bearbeiten das Passwort weglassen, um es zu
behalten. Änderungen an Host, Port, TLS-Modus oder Benutzername verlangen
eine erneute Eingabe. Ein anderer Verschlüsselungsschlüssel macht die bisherigen
Passwörter unlesbar. Bei Schlüsselverlust müssen alle Firmenpasswörter erneut
eingegeben werden. Serverdaten und Empfängeradressen stehen im Klartext in
der Datenbank. Datenbank, Sicherungen und das Versandrecht entsprechend schützen.

## Verbindungsregeln und optionaler globaler Zugang

Der Dienst akzeptiert öffentliche DNS-Namen mit ausschließlich öffentlichen
Zieladressen, Port 465 mit direktem TLS oder Port 587 mit verpflichtendem
STARTTLS und prüft das Serverzertifikat. [RFC 8314 Abschnitt 3.3](https://www.rfc-editor.org/rfc/rfc8314.html#section-3.3)
beschreibt beide Verfahren. Private Relays und OAuth-Anmeldung sind nicht
unterstützt. Bietet der Server ausschließlich ungeeignete Anmeldeverfahren
wie XOAUTH2 an, endet der Auftrag ohne weitere Versuche.
Benutzername und Passwort benötigen druckbare ASCII-Zeichen,
der Benutzername darf keine Leerzeichen enthalten. Pro Auftrag ist genau eine
einfache ASCII-Adresse ohne Anzeigenamen erlaubt.

Für eine gemeinsam genutzte Verbindung optional `SMTP_GLOBAL_CONFIG` als JSON
mit den Feldern **innerhalb** von `server` und `SMTP_GLOBAL_PASSWORD` separat
auf allen Instanzen setzen. Unternehmen, die diesen Zugang wählen, teilen
auch die Absenderidentität. Nur einrichten, wenn alle berechtigten Unternehmen
diese Identität verwenden dürfen. `global_available` zeigt eine formal gültige
Konfiguration an. Die Erreichbarkeit wird erst beim Versand geprüft.

- `{"version":2,"mode":"global"}` wählt ausdrücklich den globalen Zugang.
- `{"version":2,"mode":"disabled"}` deaktiviert den Versand für dieses Konto.

Beide Änderungen entfernen die gespeicherten Firmenzugangsdaten des Kontos.
In der Oberfläche muss die Löschung vor dem Speichern ausdrücklich bestätigt
werden. Bei API und CLI genügt der versionierte Änderungsauftrag.
Es gibt keinen automatischen Wechsel auf einen anderen Zugang. Vor dem
Verbindungsaufbau und erneut unmittelbar vor der Übertragung des Nachrichteninhalts
prüft der Dienst die aktuelle Verbindung gegen den Auftrag. Eine
geänderte Absenderidentität, ein anderer Zugang oder deaktivierter Versand
stoppen den Auftrag mit `settings_changed`. Eine reine Passwortänderung ist
möglich. Eine bereits laufende SMTP-Übertragung kann nicht zurückgerufen werden.

## Aufträge und Protokoll

- Bei Ausstellung oder Vollstorno optional `"email_to":"ziel@example.org"`
  ergänzen. Das erfordert zusätzlich `invoice:send`. Der Dienst sichert den
  Auftrag zusammen mit dem Beleg. Fehlt eine nutzbare Konfiguration, scheitert
  der kombinierte Auftrag mit 409. Ein späterer SMTP-Fehler verändert den
  ausgestellten Beleg nicht.
- Für einen bereits ausgestellten Beleg `POST /v1/invoices/{id}/deliveries`
  mit `{"recipient":"ziel@example.org"}` und `Idempotency-Key` verwenden.
  HTTP 202 bestätigt den Auftrag. Nach verlorener Antwort denselben Schlüssel
  mit demselben Inhalt wiederholen. Ein neuer Schlüssel löst einen weiteren
  Versand aus.
- `GET /v1/invoices/{id}/deliveries` liefert die letzten 50 Aufträge mit
  Zieladresse, Status, Versuchen, Verlauf und Zeitpunkten in Unix-Sekunden.
  Für beide Wege ist `invoice:send` nötig. Mit diesem Recht lassen sich
  Originale an beliebige unterstützte Adressen des Empfängers weiterleiten.
  Es gehört ausschließlich in vertrauenswürdige Hände.

Der Hintergrunddienst verarbeitet nur ausgestellte Originale. Bei aktivem
Archiv wartet er auf die Archivbestätigung. Er liest dieselbe geprüfte PDF
mit eingebettetem XML wie beim Download. Die Nachricht enthält genau diese
PDF. Bei Storno wird der eigene Stornobeleg angehängt.

Unmittelbar vor der Übertragung des Nachrichteninhalts prüft der Dienst,
ob der laufende Versuch den Auftrag noch bearbeiten darf, und verlängert
die Arbeitssperre um fünf Minuten. Ist sie beim Verbindungsaufbau abgelaufen,
schließt er die Verbindung ohne Versand des Nachrichteninhalts.
Scheitert die Freigabe innerhalb der gültigen Frist an einer vorübergehenden
Datenbankstörung, kann der Dienst den noch nicht übertragenen Inhalt erneut
einplanen (`delivery_unavailable`). Der nächste Versuch setzt voraus, dass
der Dienst den Status `retry` speichern konnte.

| Status | Bedeutung und nächster Schritt |
| --- | --- |
| `queued` | Auftrag gespeichert. Gegebenenfalls Archivstatus prüfen. |
| `sending` | Versuch läuft. Keinen weiteren Auftrag anlegen. |
| `retry` | Vorübergehender Fehler. Erneuter Versuch frühestens nach 1, 5, 30 und 120 Minuten, höchstens fünf Versuche insgesamt. |
| `sent` | SMTP-Server hat die Nachricht angenommen. Der Eingang im Postfach ist damit offen. |
| `failed` | Dauerhafter Fehler oder alle Versuche verbraucht. Fehler beheben und bei Bedarf neu beauftragen. |
| `unknown` | Annahme unklar, etwa nach Verbindungsabbruch am Ende von DATA oder abgelaufener fünfminütiger Arbeitssperre. Vor einem neuen Auftrag beim Anbieter prüfen. |

Für `unknown` gibt es keine automatische Wiederholung. Eine verlorene finale
Antwort kann sonst [Doppelzustellungen auslösen](https://www.rfc-editor.org/rfc/rfc5321.html#section-4.5.3.2.6).
Die Message-ID bleibt pro Auftrag stabil und besteht aus der Auftrags-UUID
ohne Bindestriche und der Absenderdomain.
