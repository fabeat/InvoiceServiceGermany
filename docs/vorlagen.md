# Rechnungsvorlagen im Vergleich

Die acht Abbildungen zeigen denselben synthetischen Auftrag als A4-Entwurf.
Ein Klick auf eine Vorschau öffnet die vollständige Seite. Alle Varianten ergeben
2.110,00 € netto und 2.510,90 € brutto.

| Vorlage | Mit Logo | Ohne Logo |
| --- | --- | --- |
| **Klassisch** · `classic`<br>Serifenschrift, Absender links, Logo rechts | [![Klassisch mit Logo](vorlagen/classic-logo.png)](vorlagen/classic-logo.png) | [![Klassisch ohne Logo](vorlagen/classic.png)](vorlagen/classic.png) |
| **Modern** · `modern`<br>Dunkler Kopf, Empfänger und Rechnungsdaten nebeneinander | [![Modern mit Logo](vorlagen/modern-logo.png)](vorlagen/modern-logo.png) | [![Modern ohne Logo](vorlagen/modern.png)](vorlagen/modern.png) |
| **Minimal** · `minimal`<br>Serifenschrift, feine Linien, große Überschrift | [![Minimal mit Logo](vorlagen/minimal-logo.png)](vorlagen/minimal-logo.png) | [![Minimal ohne Logo](vorlagen/minimal.png)](vorlagen/minimal.png) |
| **Schlicht** · `plain`<br>Serifenlose Schrift und neutrale Grautöne | [![Schlicht mit Logo](vorlagen/plain-logo.png)](vorlagen/plain-logo.png) | [![Schlicht ohne Logo](vorlagen/plain.png)](vorlagen/plain.png) |

## Briefkopf und Fensterumschlag

Bei **Minimal** und **Schlicht** sitzt das Firmenlogo links oben. Ohne Logo
bleibt dieser Platz frei. Die Absenderanschrift steht rechts oben, die
Rücksendezeile direkt über der Empfängeranschrift. Beide Anschriften enden
mit Postleitzahl und Ort. Der Dienst verarbeitet ausschließlich deutsche
Anschriften. Das Rechnungs-XML enthält weiterhin das Länderkürzel `DE`.

Bei den gezeigten Beispielen beginnt der Empfängername etwa 62 mm unter
der Blattoberkante. Lange Namen und Adressen können zusätzliche Zeilen
beanspruchen und nachfolgende Inhalte verschieben. Vor dem ersten Versand
die PDF in Originalgröße auf A4 drucken, falten und im vorgesehenen
Fensterumschlag prüfen.

## Gestaltung wählen

1. Im **Ausstellerprofil** unter **Gestaltung** die Vorlage und optional eine
   Akzentfarbe wählen. **Profil speichern** übernimmt die Auswahl für neue
   Rechnungen.
2. Das Firmenlogo separat als PNG hochladen. Es gilt für alle Vorlagen des
   Unternehmens. Die [Profilanleitung](oberflaeche.md#ausstellerprofil-freischalten)
   nennt Größenlimits und Zugriffsrechte.
3. Für eine einzelne Rechnung **Gestaltung für diese Rechnung anpassen**
   öffnen. Vor der Bestätigung den Entwurf prüfen.

## Beispiel für CLI und API

Ohne `template` gilt die Profilvorgabe, ohne Profilvorgabe **Klassisch**.
Ein mitgesendetes Objekt ersetzt die gesamte Gestaltung für diesen Beleg,
einschließlich der Akzentfarbe. Mit einem eingerichteten
[CLI-Zugang](cli.md#verbindung-und-rechte) und `jq` lässt sich der
[Beispielauftrag](../examples/invoice.json) als **Minimal** in Marineblau
anzeigen.

```bash
jq '.template = {"id":"minimal","accent":"navy"}' examples/invoice.json |
  invoices preview - --output entwurf-minimal.pdf
```

Der Ausgabepfad muss frei sein. Die Vorschau reserviert keine Rechnungsnummer.
Weitere [Farbwerte und Profiloptionen](vertraege.md#gestaltung) gelten auch
für die REST-API.
