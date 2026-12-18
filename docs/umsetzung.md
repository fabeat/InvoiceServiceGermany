# Implementierungsplan

**Entwurf vom 17.12.2026** · [Verträge](vertraege.md) · [Arbeitspakete](agenten.md)

## Ziel und Grenzen

Ein Betreiber startet einen Dienst mit SQLite und persistentem Datenverzeichnis.
Für mehrere gleichzeitige Clients kann er MariaDB oder MySQL nutzen. Jeder
Aussteller erhält eigene Berechtigungen, Stammdaten, Nummernkreise und
Archivregeln. Belege werden immer im Kontext des Ausstellers erstellt. Eine
aufrufende Plattform kann sowohl selbst Aussteller sein als auch im Auftrag
eines anderen Ausstellers handeln. Dafür benötigt sie jeweils die passende Berechtigung.

**Vorgeschlagener Zuschnitt für 0.1** — Inländische Leistungen in EUR,
Nettopreise, Regelbesteuerung und Kleinunternehmerfall, Vorschau, Rechnung,
vollständiges Storno, korrigierte Neuausstellung, Abruf und Archiv. Typst mit
drei Vorlagen und optionaler eigener Vorlage. Die UI ist optional. Der Dienst
stellt Belege zum Abruf bereit. Den Versand und seinen Nachweis übernimmt zunächst
der aufrufende Client oder der Anwender.

**Danach** — Eingangsrechnungen, Teilkorrekturen, Vorschuss und Schlussrechnung,
Brutto-Festpreise, Auslandsfälle und B2G erst nach eigenen Referenzfällen.
Vor einer Kanzleiintegration müssen dabei insbesondere RVG, Vorschüsse,
Leistungszeitpunkt und externe Vergütungsvereinbarungen geklärt sein.
Kein automatischer Ersatz eines bestehenden Rechnungssystems durch Version 0.1.
Kundenverzeichnis, Leistungskatalog und wiederkehrende Aufträge können später
in einem Client entstehen.

## Architekturvorschlag

Ein Python-Paket, ein deploybarer Dienst, ein Image. FastAPI und Pydantic für
HTTP und JSON Schema, synchrones SQLAlchemy 2 und Alembic für Datenhaltung,
Typst für die Darstellung. Ein wiederanlaufender lokaler Job verarbeitet
offene Archivaufträge. Die erste Version braucht keinen separaten Broker.
Die API-Schicht und die optionale UI rufen dieselben Anwendungsfälle auf.

```text
API-Schlüssel → /v1/*     ─┐
                           ├→ Aussteller und Berechtigung → Anwendungsfall
Forward Auth  → /ui/*     ─┘                                 │
                                ┌────────────────────────────┼──────────────┐
                             Fachkern                 PDF und XML       Persistenz
                          Cent und Regeln             Validierung     Archivaufträge
                                                                            │
                                                                 Datei oder S3
```

## P0 · Gemeinsame Grundlage

- Projektstruktur mit uv, Python-Version, Lint, Typprüfung, pytest und CI anlegen.
  Lokale Befehle und Testdatenbanken dokumentieren. SQLite aus einer Datei sowie
  echte MariaDB und MySQL in der CI einrichten.
- Datenverträge und Schnittstellen aus [vertraege.md](vertraege.md) mit
  Beispielen festschreiben. Eine Quelle für Pydantic, JSON Schema und OpenAPI.
  Versionierte, reproduzierbar erzeugte Exporte im CI auf Abweichung prüfen.
- Früh den technischen Risikofall prüfen. Aus einem synthetischen Datensatz ein
  PDF/A-3 mit CII-XML, eingebetteten Schriften und ZUGFeRD-XMP erzeugen.
  Das Endprodukt mit unabhängigem PDF/A-Prüfer und Profilregeln prüfen.
  Rendering, Einbettung und Metadaten gegebenenfalls in getrennten Schritten.
  Welche Bibliotheken, Binärdateien und Regelpakete distributierbar sind, im
  Projekt dokumentieren. Keine Produktionsfreigabe anhand eines Mock-Validators.

**Abnahme** — Das Beispiel ist gültig, ein absichtlich defektes Dokument wird
abgewiesen. Vor paralleler Arbeit sind Funktionssignaturen, Fehlerklassen,
Referenzbelege und gemeinsame Dateien festgelegt.

## P1 · Eine Rechnung als flüchtige Vorschau

- Der Betreiber legt per lokaler CLI den ersten Aussteller und einen eingeschränkten
  API-Schlüssel an. Nur den Schlüssel-Hash speichern. Schlüssel bleiben widerrufbar.
  Name, Anschrift, Steuermerkmale, Zahlungsziel, Bankdaten, Logo und Vorgabe für
  die Gestaltung werden versioniert. Die Steuerregel hängt am Aussteller und
  am Umsatz. Unbekannte Kombinationen ablehnen.
- Pro Position Menge als Dezimalstring und Einzelpreis in Cent. Netto je Position
  kaufmännisch runden. Bemessungsgrundlage und Steuer je Steuergruppe berechnen.
  In den Kleinunternehmerfällen Befreiungsgrund und Pflichttext ausgeben. Kein
  bloßes Umschalten des Steuersatzes auf null. Regeln mit Referenzfällen abgleichen.
- Mit einer Standardvorlage starten. Vorschau ohne Nummernverbrauch, Belegzeile,
  Archivschreibzugriff oder persistierte Nutzdaten. Sichtbarer Entwurfsvermerk,
  keine produktive E-Rechnung. Keine Caches oder Request-Body-Logs. Temporäre
  Dateien nach jedem Lauf einschließlich Abbruch entfernen.

**Abnahme** — Aussteller A ändert sein Logo, Aussteller B bleibt unverändert.
Zehn Vorschauen verbrauchen keine Nummer. Der Fall aus der README und ein
Kleinunternehmerfall liefern die erwarteten Werte. Fremdzugriff scheitert.

## P2 · Verbindlich ausstellen, archivieren und wiederholen

1. Rechte, Eingabe, Steuerfall und Ressourcen vorprüfen. In einer kurzen
   DB-Transaktion Idempotenzschlüssel und Auftrags-Hash sichern, Nummer vergeben
   und unveränderlichen Ausstellungsauftrag mit Datenstand speichern.
   Der Datenstand enthält auch Logo, Vorlagenfassung und Regelversion.
2. Zähler atomar je Aussteller, Reihe und Jahr. Eindeutigkeit zusätzlich über
   Aussteller und vollständige Nummer absichern. SQLite schreibt kurz und
   serialisiert, mit aktivierten Fremdschlüsseln je Verbindung, begrenzter Wartezeit
   und gezieltem Wiederholen bei Belegung. InnoDB sperrt die betroffene Zählerzeile.
   Jahreswechsel, konkurrierende Erstvergabe und Abbruch auf allen Systemen testen.
3. Rendern und validieren außerhalb der Zählertransaktion. Endgültige Bytes,
   Hash und Archivauftrag zusammen dauerhaft sichern. Nach einem Absturz dieselbe
   Reservierung fortsetzen. Bereits erzeugte, gesicherte Originale nie neu rendern.
   Dauerhaft fehlgeschlagene Nummern mit Grund nachweisen.
4. Archivauftrag mit exklusiver, zeitlich begrenzter Übernahme ausführen.
   Nach Timeout vorhandene Version und Inhalt abgleichen. Nur bei bestätigter
   Sicherung ausliefern. Fehler sichtbar halten. Ereignisse je Zustandswechsel
   mit Akteur, Beleg-ID, Zeit, Anlass und Referenz gegen Manipulation schützen.
5. Einzelabruf, Listenfilter und Originaldownload umsetzen. Storno sperrt
   das Original gegen doppelte Gegenbuchung. Originalnummer und Datum referenzieren,
   neue Nummer vergeben. Je Steuergruppe exakt neutralisieren. Belegtyp und
   Vorzeichen anhand einer validierten Referenz prüfen. Neuausstellung separat verknüpfen.

**Abnahme** — Parallele Aufträge erzeugen eindeutige Nummern. Ein Client-Retry
nach Verbindungsabbruch liefert dasselbe Ergebnis. Kein S3-Zugriff innerhalb
einer Zählertransaktion. Das Original bleibt nach Storno und Änderungen an
Stammdaten, Logo und Vorlagen bytegleich.

## P3 · Vorlagen und optionale Oberfläche

Drei Designs mit gemeinsamer kontrollierter Ausgabe der Pflichtangaben
vorsehen. Klassisch, Modern und Minimal müssen kurze und mehrseitige Belege,
lange Namen, Umlaute und verschiedene Logos korrekt darstellen. Eigene Typst-
Vorlagen in einem isolierten Prozess ohne Netz, Secrets oder Hostzugriff
verarbeiten. Paketabruf unterbinden. Ressourcen, Eingabelänge, Bildgrößen,
Seiten und Laufzeit begrenzen. Benutzerdaten nie als Typst-Code interpolieren.
Freie Layouts können sichtbare Werte verfälschen. Deshalb zuerst eingeschränkte
Layout-Erweiterungen mit festem Rechnungsblock anbieten. Freie Vorlagen erst
nach isolierter Prüfung und Freigabe je Version produktiv zulassen.

### UI als zusätzlicher Zugang

| Konfiguration | Erwartetes Verhalten |
| --- | --- |
| `UI_ENABLED=false` oder nicht gesetzt | Kein UI-Router, keine Assets, keine UI-Schreibwege. |
| `UI_ENABLED=true`, Vertrauenskette fehlt | Start mit verständlichem Konfigurationsfehler abbrechen. |
| `UI_ENABLED=true`, vertrauenswürdiger Proxy und Zuordnung vorhanden | Nur extern authentifizierte, ausdrücklich berechtigte Nutzer erhalten Zugriff. |

- Als ersten Client eine kleine serverseitig gerenderte Oberfläche ohne separates
  Frontend-Deployment planen. Drei Ansichten genügen. Liste mit Status und Suche,
  Eingabe mit Formular oder JSON und Vorschau, Belegdetail mit Download und Storno.
  Diagnose zeigt nur bereinigte Prüfhinweise und eine Vorgangs-ID. Storno und
  Ausstellung benötigen jeweils eine bewusste Bestätigung.
- Proxy schützt alle UI-Pfade per Forward Auth, entfernt vom Client gelieferte
  Identitätsheader und setzt verifizierte Werte nach erfolgreicher Anmeldung.
  Backend über isoliertes Netz bzw. abgesicherten Proxykanal erreichbar machen.
  Dem Header allein niemals vertrauen. Auch ein zweiter API-Eingang darf den
  UI-Schutz nicht umgehen. Kein automatisch angelegter Standardmandant.
- Beispiel Tinyauth mit OIDC. Konfigurierten Identitätsanbieter und
  `Remote-Sub` gemeinsam einem Aussteller und Rollen zuordnen. Fehlt ein
  stabiler Identifikator, Zugriff verweigern. Andere Anmeldeverfahren benötigen
  eine explizite, geprüfte Zuordnung. Externes Login übernimmt Authentifizierung,
  der Dienst prüft jede Berechtigung.
- UI-Zustandsänderungen mit CSRF-Schutz und Origin-Prüfung. Bei Cookies
  Secure, HttpOnly und SameSite setzen. Keine API-Schlüssel im Browser.
  Nur Schlüssel erlauben Zugriff auf `/v1`. UI-Sitzungen gelten ausschließlich
  für `/ui`. Interaktive API-Dokumentation im Produktivbetrieb separat absichern.

**Abnahme** — UI aus ergibt 404. Direktzugriff, fehlendes Login, gefälschte
Header, fremde Beleg-ID und fehlender CSRF-Nachweis scheitern. Die Oberfläche
und der API-Client erzeugen aus derselben Eingabe denselben fachlichen Inhalt.

### P3.1 · Wiederaufnahme, Eingabe und Prüfläufe

Im selben Browser-Tab muss ein erneuter Aufruf nach verlorener Antwort den
vorhandenen Beleg finden. Ein laufendes Vollstorno bleibt über das Original
erreichbar. Bei geänderten Steuereinstellungen muss das Formular ohne
Datenverlust eine neue Vorschau erlauben. Optionale JSON-Felder und
Fehlerhinweise pro Position müssen in beiden Eingabearten funktionieren.
Host und Port werden vor der Prüfung des Ursprungs eindeutig behandelt.
Nicht zuverlässig darstellbarer bidirektionaler Text scheitert vor der
Nummernvergabe. Die [Prüfläufe](entwicklung.md) umfassen auch den Browser.

### P3.2 bis P3.4 · Profil, Vorschau und technische Diagnose

Die optionale UI verwendet für Profil und Logo dieselben Anwendungsfälle
wie die API. Nur Editoren mit dem Zusatzrecht `manage_issuer` können die
versionierten Daten pflegen. Die Vorschau erscheint auf breiten Bildschirmen
neben der Eingabe und mobil in einem eigenen Schritt. Technische Angaben,
Feldhinweise und Fehlercodes unterstützen die Integration. Der
[Frontend-Überblick](frontend.md) beschreibt die Abnahme.

Die eingeschränkte Gestaltung über `template.accent` belässt den
Rechnungsblock bei den drei geprüften Vorlagen. Das Ausführen fremden
Typst-Codes bleibt wie in [C2](agenten.md) als eigener Folgeauftrag
gesperrt. Vor einer Freigabe sind die oben beschriebenen Isolationsgrenzen,
Ressourcenlimits und ein Prüfverfahren je Vorlagenversion nachzuweisen.

## P4 · Betrieb und Freigabe

- SQLite mit lokalem persistentem Volume als einfacher Einstieg. Lokales
  Dateiarchiv mit atomarer Ablage, Prüfsummen, restriktiven Rechten,
  unabhängigen Sicherungen und Integritätsprüfung. Ein beschreibbares Volume
  allein belegt keine Unveränderbarkeit. Im Betrieb das ergänzende Verfahren
  dokumentieren. S3 je Aussteller konfigurierbar, Secrets nur über Referenzen.
- Bei Object Lock die erste Objektversion mit `COMPLIANCE` und absoluten
  Sperrfristen schreiben. Version-ID, SHA-256, Modus und Sperrende zurückprüfen.
  Geschützten Index und Ereignisnachweise unabhängig sichern. Löschmarker,
  zweite Version, Legal Hold, Schlüsselverlust und Providerwechsel im Test abdecken.
- Aufbewahrungsregeln nach Unterlagenart. Beispiel einer 2026 ausgestellten
  Rechnung, deren Buchungsbeleg ebenfalls 2026 entsteht, regulär bis Ende 2034.
  Vor Löschung längere Pflichten und offene Verfahren prüfen. Keine automatische
  Löschung allein aufgrund des Sperrendes. Speicherort und Zugriffsrechte klären.
- Export je Aussteller mit Original-PDF, XML, Daten, Korrekturkette, Manifest,
  Prüfsummen und Feldbeschreibung. Datenzugriff, Wiederherstellung, Migration,
  Ausstieg, Verfahrensdokumentation und Kontrollprotokolle praktisch testen.
  Die Betreiber ergänzen ihre eigenen Abläufe einschließlich Eingangsrechnungen.
- MIT-Hinweise und Rechte der mitgelieferten Komponenten prüfen. Compose-Beispiele
  für API allein sowie UI hinter Tinyauth. Keine echten Retentionssperren in CI.
  Versioniertes Image mit Migration, Backup und Wiederherstellungsanleitung.

## Referenzen für die Umsetzung

- [BMF zur E-Rechnung](https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html),
  [GoBD](https://amtliche-handbuecher.bundesfinanzministerium.de/ao/2026/Anhaenge/BMF-Schreiben-und-gleichlautende-Laendererlasse/Anhang-33/inhalt.html),
  [§ 14b UStG](https://www.gesetze-im-internet.de/ustg_1980/__14b.html) und
  [§ 147 AO](https://www.gesetze-im-internet.de/ao_1977/__147.html).
- [FeRD 2.5.2](https://www.ferd-net.de/publikationen-produkte/publikationen/detailseite/zugferd-252-deutsch)
  und [2.6 ab 04.01.2027](https://www.ferd-net.de/publikationen-produkte/publikationen/detailseite/zugferd-26-deutsch).
  Vor Release Gültigkeit und Codelisten erneut prüfen.
- [Typst PDF-Anhänge](https://typst.app/docs/reference/pdf/attach/),
  [Tinyauth-Header](https://tinyauth.app/docs/reference/headers/),
  [S3 Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html).
- [SQLite-Transaktionen](https://www.sqlite.org/lang_transaction.html),
  [SQLAlchemy für MySQL und MariaDB](https://docs.sqlalchemy.org/en/20/dialects/mysql.html)
  und [Alembic Batch-Migrationen](https://alembic.sqlalchemy.org/en/latest/batch.html).
