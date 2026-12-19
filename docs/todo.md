# Offene Aufgaben

## 1. Buchhaltungsexport je Unternehmen

- [ ] **Monat, Quartal und Jahr** als Zeitraum anbieten. Der Export soll den
  jeweiligen Zeitraum vollständig abdecken und sich bei Bedarf wiederholen lassen.
- [ ] Mit der Buchhaltung klären, welches Datum die Zuordnung bestimmt.
  Vorschlag für die erste Version ist das Ausstellungsdatum in `Europe/Berlin`.
  Den Beginn einschließen und den ersten Tag des Folgezeitraums ausschließen.
  Ein abweichendes Wirtschaftsjahr gesondert klären.
- [ ] Rechnungen, Vollstornos und Neuausstellungen mit ihren Bezügen
  berücksichtigen. Ein Storno im Folgequartal darf die bereits exportierte
  Rechnung nicht stillschweigend aus dem früheren Zeitraum entfernen.
- [ ] Format mit der Buchhaltung abstimmen. Vorschlag ist ein ZIP mit
  unveränderten Original-PDFs, extrahiertem XML und einer CSV-Übersicht mit
  Belegnummer, Datum, Empfänger, Referenzen, Netto, Steuer und Brutto.
  Vorzeichen und Steuerschlüssel festlegen. Bei Bedarf DATEV-Anforderungen klären.
- [ ] Automatisierung und Zustellung separat entscheiden. Ein Export auf
  Abruf und ein automatisch wiederkehrender Versand haben unterschiedliche
  Berechtigungen und Fehlerrisiken.
- [ ] Zugriff auf ein Unternehmen begrenzen. Auch verschlüsselte Originale nur
  nach erfolgreicher Prüfung ausgeben. Bei ausstehender Archivierung oder
  fehlenden Belegen einen unvollständigen Export eindeutig melden.
- [ ] Tests für leere Zeiträume, Monats- und Jahreswechsel, Schaltjahre,
  periodenübergreifende Korrekturen und Summenabgleich ergänzen.

## 2. Betriebs- und Prüfungsnachweise

- [ ] Den periodischen Buchhaltungsexport und den umfassenderen
  [Prüfungsexport](freigabe.md#export-und-wiederherstellung) auf eine
  gemeinsame, kontogebundene Belegauswahl und Integritätsprüfung stützen.
- [ ] Geschützte Ereignisnachweise, Verfahrensdokumentation, Aufbewahrung
  und unabhängige Bestandsprüfung gemäß [Freigabecheckliste](freigabe.md) abschließen.
- [ ] Wiederherstellung einschließlich Schlüsselversionen und Altbeständen
  praktisch nachweisen. Anbieterbedingungen und SMTP-Betrieb separat prüfen.
- [ ] Abgrenzung des Verschlüsselungsschutzes für die Originalkopie in der
  Datenbank, Sicherungen und exportierte Dateien im Betrieb festlegen.

## 3. Veröffentlichung

- [ ] Lizenzprüfung, Versionsabgleich und Prüfbericht aus der
  [Freigabecheckliste](freigabe.md#prüfbericht-und-veröffentlichung) abschließen.
- [ ] Migrationsanleitung und versioniertes Image mit dem geprüften Stand bereitstellen.

## 4. Weitere Randfälle prüfen

- [ ] Bildanlagen mit ICC-Profil und sehr große 16-Bit-PNGs prüfen.
- [ ] Wiederholte Ausstellung nach einem Profilwechsel mit impliziter und
  explizit gewählter Vorlage `classic` vergleichen.
- [ ] Beim Wechsel der Farbsteuerung ungültige Hex-Eingaben und bei weißer
  Akzentfarbe die Sichtbarkeit der Tabellenlinien prüfen.
