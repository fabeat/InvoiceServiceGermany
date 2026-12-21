#set page(
  paper: "a4",
  margin: 24mm,
  footer: context align(right)[Seite #counter(page).display("1") von #counter(page).final().first()],
)
#set text(font: "Libertinus Serif", lang: "de", size: 12pt)
#set document(title: "Testrechnung TEST-2026-001", author: "Beispielstudio GmbH")
#let ink = rgb("#12364b")
#let accent = rgb("#136950")
#text(size: 19pt, fill: ink, weight: "bold")[Beispielstudio GmbH]
#h(1fr)#text(fill: accent)[Synthetischer Testbeleg]
#line(length: 100%, stroke: 1pt + ink)
#v(6mm)
Musterweg 1 · 20095 Hamburg · Deutschland \
Steuernummer · 22/123/45678
#v(14mm)
Musterfirma GmbH \
Beispielweg 5 \
10115 Berlin, Deutschland
#v(15mm)
#text(size: 20pt, weight: "bold", fill: ink)[Rechnung TEST-2026-001] #h(1fr)17.12.2026
#v(2mm)
Leistungszeitraum 01.11.2026 bis 30.11.2026
#v(5mm)
#table(columns: (1fr, auto, auto, auto), align: (left, right, right, right),
  stroke: none, inset: 8pt, fill: (_, y) => if y == 0 { rgb("#e3efef") },
  [Leistung], [Menge], [Einzelpreis], [Netto],
  [Softwareentwicklung], [32 Std.], [100,00 €], [3.200,00 €],
)
#line(length: 100%, stroke: 0.5pt + ink)
#align(right)[Zwischensumme netto · 3.200,00 € \
Umsatzsteuer 19 % · 608,00 € \
#text(size: 15pt, weight: "bold", fill: accent)[Gesamtbetrag 3.808,00 €]]
#v(7mm)
Zahlbar innerhalb von 14 Tagen ohne Abzug bis 31.12.2026.
