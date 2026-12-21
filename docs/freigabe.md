# Betriebs- und Freigabeprüfung

Die folgende Checkliste bündelt die noch nachzuweisenden Punkte für eine
Freigabe. Sie ersetzt weder den Prüfbericht noch die betrieblichen Entscheidungen
des Betreibers. Der Einsatz eines Speicherprodukts oder eine bestandene
Dokumentvalidierung allein belegt keine GoBD-Konformität.

## Verfahren und Verantwortung

- [ ] Verfahren für Ausstellung, Korrektur, Archivierung, Zugriff und Kontrolle
  dokumentieren. Rollen, Rechte, Speicherorte und Zuständigkeiten mit dem
  Betreiber klären. Der Betreiber ergänzt seine eigenen Abläufe einschließlich
  der Eingangsrechnungen.
- [ ] Aufbewahrung je Unterlagenart und erforderliche Kontrollen mit dem
  Betreiber festlegen. Vor einer Löschung längere Pflichten und offene
  Verfahren prüfen. Ein abgelaufenes Sperrende löst keine automatische
  Löschung aus.
- [ ] Die [lokale Bestandsprüfung](archiv.md#lokalen-bestand-prüfen) je Aussteller
  regelmäßig starten, Ergebnisse überwachen und die Berichte getrennt vor
  Änderungen schützen. Vergleich nach Wiederherstellung protokollieren.
- [ ] Grenzen lokaler Rechte, verketteter Ereignisprüfsummen und der jeweiligen
  Speicherlösung dokumentieren. Geschützten Index und Ereignisnachweise
  unabhängig sichern. Tatsächliche Anbieterbedingungen und erforderliche
  betriebliche Kontrollen gesondert prüfen.

## Archivverträglichkeit bei Updates

- [ ] Vor jedem Update mit `just check` auch den eingefrorenen
  [Altbeleg](../tests/acceptance/fixtures/legacy.json) prüfen. Die zugehörige
  PDF und der gespeicherte Auftrag stammen aus dem Stand `00bc1860` vor
  Einführung der Kontaktfelder und der Einheit Tag. Der Altbeleg dokumentiert
  den früheren automatischen Satz von 16 %. Sein Storno muss auch nach dem
  Update genau die ursprünglich gebuchte Steuer umkehren. Diese Testdaten dürfen
  nicht mit einer neuen Vorlage neu erzeugt werden.
- [ ] Der [S3-Test](../tests/acceptance/test_s3_archive.py) muss die ausstehende
  Archivierung nach dem Versionswechsel einmal abschließen. Wiederholungen
  dürfen kein weiteres Original erzeugen. Nach Profiländerung und neuer
  Rechnung müssen PDF und XML des Altbelegs beim Abruf und im Buchhaltungsexport
  bytegleich bleiben. Der Test simuliert den Speicher lokal.
- [ ] Bei Änderungen am Speicherformat oder an der Dokumentprüfung weitere
  Altbelege ergänzen und bisherige Fälle beibehalten. Bei einem Fehler das
  Update zurückhalten und die Kompatibilität im Dienst wiederherstellen.
  Bereits gespeicherte Originale bleiben unverändert.

## Export und Wiederherstellung

- [ ] Den [Prüfungsexport je Unternehmen](pruefungsexport.md) bereitstellen
  und prüfen. Er umfasst
  Original-PDF, extrahiertes Original-XML, Belegdaten, Korrekturkette, Manifest,
  Prüfsummen und Feldbeschreibung. Export und
  Beschreibung müssen ohne laufenden Dienst auswertbar sein. Kontogrenzen
  gelten auch beim Export.
- [ ] Datenbank und Archiv gemeinsam sichern. Benötigte Schlüssel und
  Schlüsselreferenzen gesondert berücksichtigen. In einer isolierten
  Umgebung Belege, Beziehungen und Nachweise mit passenden Hashes
  wiederherstellen und den Datenzugriff prüfen.
- [ ] Migration, Wiederanlauf und Ausstieg praktisch prüfen und die Schritte
  samt Ergebnissen dokumentieren. Bestehende Originale und Nummern erhalten.
  Für die vorhandenen Betriebsabläufe siehe [Archiv](archiv.md),
  [Installation](installation.md) und [Entwicklung](entwicklung.md).

## Prüfbericht und Veröffentlichung

- [ ] CI-Matrix und tatsächlich ausgeführte Prüfungen mit Ergebnissen
  festhalten. Validatoren und Versionen, fehlgeschlagene oder nicht mögliche
  Prüfungen sowie offene Entscheidungen nennen. Simulationen und reale
  Anbieterprüfungen getrennt ausweisen. Keine Freigabe allein anhand von
  Mock-Validatoren oder simulierten Anbieterprüfungen.
- [ ] Gültigkeit der eingesetzten ZUGFeRD-Version und Codelisten vor der
  Veröffentlichung erneut prüfen. Lizenzrechte und Hinweise der tatsächlich
  mitgelieferten Komponenten prüfen, einschließlich Schriften, Validatoren,
  Regelpaketen und Codelisten.
- [ ] Versioniertes Image sowie Migrations- und Wiederherstellungsanleitung
  mit dem Prüfbericht zur Freigabe bereitstellen. Nicht geprüfte
  Anbieterbedingungen und verbleibende Betreiberaufgaben ausdrücklich nennen.

## Grenzen und Entscheidungen

Die konkrete Aufbewahrungsregel, der Speicherort, die Zugriffsrechte, die
unabhängige Sicherung und Verankerung sowie die Prüfung des tatsächlich
eingesetzten Anbieters bleiben betriebliche Entscheidungen. Für weitere
Steuer- und Belegfälle wie Teilkorrekturen, Vorschuss und Schlussrechnung,
Brutto-Festpreise, Auslandsfälle und B2G sind eigene Referenzfälle nötig.
Vor einer Kanzleiintegration insbesondere RVG, Vorschüsse, Leistungszeitpunkt
und externe Vergütungsvereinbarungen klären. Eigene Typst-Vorlagen erfordern
isolierte Verarbeitung ohne Netz, Geheimnisse oder Hostzugriff,
Ressourcenlimits und eine Prüfung je Version. Der Rechnungsblock muss
vor Änderungen durch Vorlagen geschützt bleiben.

Die erste Veröffentlichung umfasst Ausgangsrechnungen. Eingangsrechnungen,
eigene Vorlagen, MCP, Webhooks und Helm sind für diese Freigabe ausgenommen.

## Quellen zur Prüfung

- [BMF zur E-Rechnung](https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html),
  [GoBD](https://amtliche-handbuecher.bundesfinanzministerium.de/ao/2026/Anhaenge/BMF-Schreiben-und-gleichlautende-Laendererlasse/Anhang-33/inhalt.html),
  [§ 14b UStG](https://www.gesetze-im-internet.de/ustg_1980/__14b.html) und
  [§ 147 AO](https://www.gesetze-im-internet.de/ao_1977/__147.html).
- [FeRD ZUGFeRD 2.5.2](https://www.ferd-net.de/publikationen-produkte/publikationen/detailseite/zugferd-252-deutsch)
  und [FeRD ZUGFeRD 2.6](https://www.ferd-net.de/publikationen-produkte/publikationen/detailseite/zugferd-26-deutsch)
  für Version und Codelisten.
- [S3 Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html),
  [Typst PDF-Anhänge](https://typst.app/docs/reference/pdf/attach/),
  [Tinyauth-Header](https://tinyauth.app/docs/reference/headers/).
- [SQLite-Transaktionen](https://www.sqlite.org/lang_transaction.html),
  [SQLAlchemy für MySQL und MariaDB](https://docs.sqlalchemy.org/en/20/dialects/mysql.html)
  und [Alembic Batch-Migrationen](https://alembic.sqlalchemy.org/en/latest/batch.html).
