// All invoice values are decoded as data and passed to text(), never evaluated.
#let data = json(bytes(sys.inputs.at("payload")))
#import "palette.typ": accent-colors, accent-rule
#import "position.typ": position-columns, position-text, position-width
#import "tax.typ": issuer-tax, tax-summary
#import "contacts.typ": contacts
#import "annex.typ": annexes
#let ink = rgb("#19364a")
#let muted = rgb("#526675")
#let colors = accent-colors(data.accent, rgb("#17685e"), rgb("#e9f1f0"))
#let accent = colors.strong
#let pale = colors.soft

#let issued = data.number != none
#let cancellation = data.original != none
#let title = if cancellation { "Stornorechnung" } else if issued { "Rechnung" } else { "Rechnungsvorschau" }
#set document(title: title, author: "Rechnungsdienst")
#set text(font: "Libertinus Serif", lang: "de", size: 10.5pt, fill: ink)
#set page(
  paper: "a4",
  margin: (top: 27mm, bottom: 23mm, x: 23mm),
  header: [
    #if not issued [
      #align(right)[#text(size: 10pt, weight: "bold", fill: accent)[ENTWURF]]
    ]
    #v(2mm)
    #accent-rule(colors, 0.6pt)
  ],
  footer: context [
    #line(length: 100%, stroke: 0.4pt + muted)
    #v(2mm)
    #align(right)[#text(size: 9pt, fill: muted)[Seite #counter(page).display("1") von #counter(page).final().first()]]
  ],
)
#set par(leading: 0.65em)

#grid(
  columns: (1fr, auto),
  align: horizon,
  [
    #text(size: 21pt, weight: "bold", fill: ink, data.issuer.name)
    #v(1mm)
    #text(fill: muted, data.issuer.street)
    #linebreak()
    #text(fill: muted, data.issuer.city + ", Deutschland")
  ],
  if data.logo != none {
    image(bytes(data.logo), format: "png", width: 30mm, height: 18mm, fit: "contain")
  } else { [] },
)
#v(8mm)
#text(size: 9pt, fill: muted)[Empfänger]
#v(1mm)
#text(weight: "bold", data.customer.name)
#linebreak()
#text(data.customer.street)
#linebreak()
#text(data.customer.city + ", Deutschland")
#v(8mm)
#text(size: 19pt, weight: "bold", fill: ink, title)
#v(2mm)
#if issued [
  #text(fill: muted)[Rechnungsnummer · #text(data.number)]
] else [
  #text(fill: muted)[Rechnungsnummer · VORSCHAU]
]
#linebreak()
#text[Ausstellungsdatum · #text(data.issue_date)]
#linebreak()
#text[Leistungszeitraum · #text(data.period_start) bis #text(data.period_end)]
#if cancellation [
  #linebreak()
  #text[Belegart · Stornorechnung (381)]
  #linebreak()
  #text[Originalrechnung · #text(data.original.number) vom #text(data.original.issue_date)]
  #linebreak()
  #text[Stornogrund · #text(data.original.reason)]
]
#if data.reference != none [
  #linebreak()
  #text[Referenz · #text(data.reference)]
]
#contacts(data)
#v(5mm)

#let wide-values = data.lines.any(item => item.net.len() > 15 or item.quantity.len() > 12)
#let long-quantity = data.lines.any(item => item.quantity.len() > 9)
#let value-size = if wide-values { 8pt } else { 10.5pt }
#let label-width = position-width(wide-values, long-quantity: long-quantity)
#let cells = data.lines.map(item => (
  table.cell(breakable: false)[
    #position-text(item.description, label-width)
    #if item.details != none [
      #linebreak()
      #text(size: 9pt, fill: muted)[#position-text(item.details, label-width)]
    ]
    #if item.discount != none [
      #linebreak()
      #text(size: 9pt, fill: muted, item.discount)
    ]
  ],
  [#box(text(size: value-size, item.quantity))],
  [#text(size: value-size, item.unit_price)],
  [
    #text(size: value-size, item.net)
    #if data.mixed [
      #linebreak()
      #text(size: 8pt, fill: muted)[USt. #text(item.rate) %]
    ]
  ],
)).flatten()
#table(
  columns: position-columns(wide-values, long-quantity: long-quantity),
  align: (left, right, right, right),
  inset: (x: 4pt, y: 7pt),
  stroke: (x, y) => (bottom: 0.4pt + rgb("#c9d6d7")),
  fill: (x, y) => if y == 0 { pale } else { none },
  table.header(
    [#text(weight: "bold")[Leistung]],
    [#text(weight: "bold")[Menge]],
    [#text(weight: "bold")[Einzelpreis]],
    [#text(weight: "bold")[Netto]],
  ),
  ..cells,
)
#v(4mm)
#align(right)[
  #tax-summary(data)
  #linebreak()
  #text(size: 15pt, weight: "bold", fill: accent)[Gesamtbetrag · #text(data.gross)]
]
#if data.small_business [
  #v(3mm)
  #text[Gemäß § 19 UStG wird keine Umsatzsteuer berechnet.]
]
#v(5mm)
#if cancellation [
  #text[Die angegebenen Beträge vermindern die Forderung aus der Originalrechnung. Es ist keine Zahlung erforderlich.]
] else [
  #text[Zahlbar bis #text(data.due_date).]
  #if data.issuer.iban != none [
    #linebreak()
    #text[IBAN · #text(data.issuer.iban)]
  ]
]
#linebreak()
#issuer-tax(data.issuer, muted)
#annexes(data.attachments, color: accent)
