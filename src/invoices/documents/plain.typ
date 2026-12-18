// Invoice values are passed to text() as data and are never evaluated.
#import "standard.typ": issuer-address, metadata, positions
#import "palette.typ": accent-colors
#import "annex.typ": annexes

#let data = json(bytes(sys.inputs.at("payload")))
#let issued = data.number != none
#let title = if data.original != none { "Stornorechnung" } else if issued { "Rechnung" } else { "Rechnungsvorschau" }
#let ink = rgb("#222222")
#let muted = rgb("#555555")
#let rule = rgb("#d5d5d5")
#let accent = if data.accent != none { accent-colors(data.accent, ink, white).strong } else { rule }

#set document(title: title, author: "Rechnungsdienst")
#set text(font: ("Arial", "Liberation Sans"), fallback: false, lang: "de", size: 10.5pt, fill: ink)
#set par(leading: 0.65em)
#set page(
  paper: "a4",
  margin: (top: 27mm, bottom: 23mm, x: 23mm),
  header: [
    #if not issued [
      #align(right)[#text(weight: "bold", fill: muted)[ENTWURF]]
    ]
  ],
  footer: context [
    #line(length: 100%, stroke: 0.4pt + rule)
    #v(2mm)
    #align(right)[#text(fill: muted)[Seite #counter(page).display("1") von #counter(page).final().first()]]
  ],
)

#let issuer = [
  #text(weight: "bold", data.issuer.name)
  #v(1mm)
  #issuer-address(data, muted)
]

#let summary = [
  #align(right)[
    #text[Zwischensumme netto · #text(data.net)]
    #linebreak()
    #text[Umsatzsteuer #text(str(data.tax_rate)) % · #text(data.tax)]
    #v(2mm)
    #text(size: 15pt, weight: "bold")[Gesamtbetrag · #text(data.gross)]
  ]
  #if data.small_business [
    #v(3mm)
    #text[Gemäß § 19 UStG wird keine Umsatzsteuer berechnet.]
  ]
  #v(5mm)
  #if data.original != none [
    #text[Die angegebenen Beträge vermindern die Forderung aus der Originalrechnung. Es ist keine Zahlung erforderlich.]
  ] else [
    #text[Zahlbar bis #text(data.due_date).]
    #if data.issuer.iban != none [
      #linebreak()
      #text[IBAN · #text(data.issuer.iban)]
    ]
  ]
  #linebreak()
  #text(fill: muted)[Steuernummer · #text(data.issuer.tax_number)]
]

#if data.logo != none [
  #grid(
    columns: (1fr, 52mm),
    column-gutter: 8mm,
    align: (left + top, right + horizon),
    issuer,
    image(bytes(data.logo), format: "png", width: 52mm, height: 24mm, fit: "contain"),
  )
] else [
  #issuer
]
#v(4mm)
#line(length: 100%, stroke: 0.4pt + accent)
#v(8mm)
#text(fill: muted)[Empfänger]
#v(1mm)
#text(weight: "bold", data.customer.name)
#linebreak()
#text(data.customer.street)
#linebreak()
#text(data.customer.city + ", Deutschland")
#v(8mm)
#text(size: 15pt, weight: "bold", title)
#v(2mm)
#metadata(data)
#v(5mm)
#positions(data, false, plain: true)
#v(4mm)
#summary
#annexes(data.attachments, color: ink)
