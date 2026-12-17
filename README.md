# Invoice Service Germany

Ein selbst hostbarer Rechnungsdienst für Deutschland. Aus einem JSON-Auftrag
soll eine validierte ZUGFeRD-Rechnung als PDF/A-3 entstehen. Ein Freelancer
kann denselben Dienst mit einer kleinen Weboberfläche oder einem LLM-Client
verwenden, den eine andere Anwendung über HTTP integriert.

**Stand: Planung.** Es gibt noch keinen lauffähigen Server. Der Verzeichnisname
`InvoiceServiceGermany` ist ein Arbeitsname. Paket- und Imagenamen sind offen.

## Ein Beispiel für den ersten durchgängigen Ablauf

1. Ein Aussteller pflegt einmalig seine Anschrift, Steuerdaten, Zahlungsbedingungen und sein Logo.
2. Ein Client übergibt Empfänger und 32 Stunden Entwicklung zu je 100,00 € netto.
3. Der Dienst zeigt eine Vorschau mit 3.200,00 € netto, 608,00 € Umsatzsteuer und
   3.808,00 € brutto. Der Entwurf bleibt flüchtig.
4. Nach ausdrücklicher Freigabe erhält die Rechnung eine Nummer. Der Dienst
   prüft PDF und XML und bestätigt die Archivierung vor der Auslieferung.
5. Die Rechnung ist einzeln und in der Liste auffindbar. Ein späterer Logowechsel
   verändert sie nicht. Ein Storno erzeugt einen eigenen verknüpften Beleg.

## Einstieg

- [Umsetzung, Reihenfolge und Abnahme](docs/umsetzung.md)
- [Schnittstellen und Beispieldaten für die parallele Entwicklung](docs/vertraege.md)
- [Arbeitspakete und Startaufträge für Codex](docs/agenten.md)
- [Konventionen für Beiträge](AGENTS.md)

Die HTTP-API ist der primäre Zugang. Die optionale deutsche Oberfläche benötigt
eine externe Anmeldung. Kundenstamm, Leistungskatalog und Buchhaltung bleiben
außerhalb des Dienstes. Das Projekt ist eigenständig und hat keine Abhängigkeit
zu einer bestimmten aufrufenden Anwendung.

## Lizenz

[MIT](LICENSE). Vor der Distribution sind die Rechte für mitgelieferte
Schriftarten, Vorlagen, Validatoren und Regeldateien getrennt zu prüfen.
