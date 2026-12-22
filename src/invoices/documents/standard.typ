// Required invoice fields are rendered here for both standard designs.
// Values arrive as JSON and are always passed to text(), never evaluated.
#import "palette.typ": accent-colors, accent-rule
#import "position.typ": position-columns, position-text, position-width
#import "tax.typ": issuer-tax, tax-summary
#import "contacts.typ": contacts
#import "annex.typ": annexes
#let ink = rgb("#172c40")
#let blue = rgb("#156b83")
#let light = rgb("#eaf3f6")
#let gray = rgb("#52606b")
#let black = rgb("#222222")
#let rule = rgb("#d5d9dc")
#let mono = "DejaVu Sans Mono"

#let colors(data) = accent-colors(data.accent, blue, light)

#let logo(data) = {
  if data.logo != none {
    image(bytes(data.logo), format: "png", width: 30mm, height: 18mm, fit: "contain")
  } else { [] }
}

#let modern-logo(data) = {
  if data.logo != none {
    box(fill: white, inset: 5pt, radius: 2pt, logo(data))
  } else { [] }
}

#let issuer-address(data, color) = [
  #text(fill: color, data.issuer.street)
  #linebreak()
  #text(fill: color, data.issuer.city + ", Deutschland")
]

#let brand(data) = {
  block(width: 100%, fill: ink, inset: 12pt, radius: 3pt)[
    #grid(columns: (1fr, auto), align: horizon,
      [
        #text(font: mono, size: 8pt, fill: rgb("#b8e3ee"))[AUSSTELLER]
        #v(2mm)
        #text(size: 19pt, weight: "bold", fill: white, data.issuer.name)
        #v(1mm)
        #issuer-address(data, white)
      ],
      modern-logo(data),
    )
  ]
}

#let heading(data, modern) = {
  let issued = data.number != none
  let title = if data.original != none { "Stornorechnung" } else if issued { "Rechnung" } else { "Rechnungsvorschau" }
  text(
    font: if modern { mono } else { "New Computer Modern" },
    size: if modern { 18pt } else { 25pt },
    weight: if modern { "bold" } else { "regular" },
    fill: if modern or data.accent != none { colors(data).strong } else { black },
    title,
  )
}

#let recipient(data) = {
  text(size: 8.5pt, fill: gray)[Empfänger]
  v(1mm)
  text(weight: "bold", data.customer.name)
  linebreak()
  text(data.customer.street)
  linebreak()
  text(data.customer.city + ", Deutschland")
}

// The window starts at a fixed position for ordinary addresses. Measure the
// preceding content so unusually long addresses can still grow in the flow.
#let letterhead(data, plain: false) = context {
  set par(spacing: 0pt)
  let muted = if plain { rgb("#555555") } else { gray }
  let logo-width = if plain { 44mm } else { 36mm }
  let mark = box(width: logo-width, height: 18mm, {
    if data.logo != none {
      let source = bytes(data.logo)
      let native = measure(image(source, format: "png"))
      let scale = calc.min(logo-width / native.width, 18mm / native.height)
      align(left + top, image(source, format: "png", width: native.width * scale))
    }
  })
  let sender = grid(
    columns: (logo-width, 1fr),
    column-gutter: 8mm,
    align: (left + top, right + top),
    mark,
    [
      #text(size: if plain { 10.5pt } else { 15pt }, weight: if plain { "bold" } else { "regular" })[
        #position-text(data.issuer.name, 164mm - logo-width - 8mm)
      ]
      #linebreak()
      #text(fill: muted, data.issuer.street)
      #linebreak()
      #text(fill: muted, data.issuer.city)
    ],
  )
  let top = block(width: 100%, spacing: 0pt)[
    #sender
    #if plain [
      #v(3mm)
      #accent-rule(accent-colors(data.accent, rgb("#d5d5d5"), white), 0.4pt)
    ]
  ]
  let address = block(width: 80mm, breakable: true, spacing: 0pt)[
    #text(size: 7pt, fill: muted)[
      #text(data.issuer.name) · #text(data.issuer.street) · #text(data.issuer.city)
    ]
    #v(7mm)
    #position-text(data.customer.name, 80mm)
    #linebreak()
    #position-text(data.customer.street, 80mm)
    #linebreak()
    #position-text(data.customer.city, 80mm)
  ]
  top
  v(calc.max(3mm, (if plain { 38mm } else { 34mm }) - measure(top, width: 164mm).height))
  address
  v(calc.max(6mm, 46mm - measure(address, width: 80mm).height))
}

#let metadata(data, width: none, number-width: none) = {
  let wrap(value) = if width == none { text(value) } else { position-text(value, width) }
  // Keep a number together when it fits the column, including at hyphens.
  let number(value) = if number-width == none { text(value) } else { context {
    if measure(text(value)).width <= number-width { box(text(value)) }
    else { position-text(value, number-width) }
  } }
  if data.number != none {
    text[Rechnungsnummer · #number(data.number)]
  } else {
    text[Rechnungsnummer · VORSCHAU]
  }
  linebreak()
  text[Ausstellungsdatum · #text(data.issue_date)]
  linebreak()
  text[Leistungszeitraum · #text(data.period_start) bis #text(data.period_end)]
  if data.original != none {
    linebreak()
    text[Belegart · Stornorechnung (381)]
    linebreak()
    text[Originalrechnung · #number(data.original.number) vom #text(data.original.issue_date)]
    linebreak()
    text[Stornogrund · #wrap(data.original.reason)]
  }
  if data.reference != none {
    linebreak()
    text[Referenz · #wrap(data.reference)]
  }
}

#let modern-details(data) = {
  heading(data, true)
  v(3mm)
  grid(
    columns: (1fr, 1fr),
    column-gutter: 9mm,
    align: top,
    recipient(data),
    layout(size => metadata(data, number-width: size.width)),
  )
}

#let invoice-heading(data, title) = {
  grid(
    columns: (auto, 1fr),
    column-gutter: 6mm,
    align: (left + top, right + top),
    title,
    layout(size => metadata(data, width: size.width)),
  )
}

#let positions(data, modern, plain: false) = {
  let wide = data.lines.any(item => item.net.len() > 15 or item.quantity.len() > 12)
  let long-quantity = data.lines.any(item => item.quantity.len() > 9)
  let value-size = if wide { 8pt } else { 10.5pt }
  let label-width = position-width(wide, long-quantity: long-quantity)
  let cells = data.lines.map(item => (
    table.cell(breakable: false)[
      #position-text(item.description, label-width)
      #if item.details != none [
        #linebreak()
        #text(size: if plain { 10.5pt } else { 9pt }, fill: gray)[#position-text(item.details, label-width)]
      ]
      #if item.discount != none [
        #linebreak()
        #text(size: if plain { 10.5pt } else { 9pt }, fill: gray, item.discount)
      ]
    ],
    [#box(text(size: value-size, item.quantity))],
    [#text(size: value-size, item.unit_price)],
    [
      #text(size: value-size, item.net)
      #if data.mixed [
        #linebreak()
        #text(size: 8pt, fill: gray)[USt. #text(item.rate) %]
      ]
    ],
  )).flatten()
  table(
    columns: position-columns(wide, long-quantity: long-quantity),
    align: (left, right, right, right),
    inset: (x: 4pt, y: if modern { 7pt } else { 5pt }),
    stroke: (x, y) => if modern { (bottom: 0.4pt + rule) } else if y == 0 { (bottom: 0.6pt + if data.accent != none { colors(data).decoration } else { black }) } else { none },
    fill: (x, y) => if modern and y == 0 { ink } else if modern and calc.odd(y) { colors(data).soft } else { none },
    table.header(
      ..("Leistung", "Menge", "Einzelpreis", "Netto").map(label =>
        text(weight: "bold", fill: if modern { white } else { black }, label)
      ),
    ),
    ..cells,
  )
}

#let totals(data, modern) = {
  let summary = [
    #tax-summary(data)
    #v(2mm)
    #text(size: 15pt, weight: "bold", fill: if modern or data.accent != none { colors(data).strong } else { black })[Gesamtbetrag · #text(data.gross)]
  ]
  if modern {
    align(right, block(fill: colors(data).soft, inset: 9pt, radius: 3pt, breakable: true, summary))
  } else {
    align(right, summary)
  }
  if data.small_business {
    v(3mm)
    text[Gemäß § 19 UStG wird keine Umsatzsteuer berechnet.]
  }
  v(5mm)
  if data.original != none {
    text[Die angegebenen Beträge vermindern die Forderung aus der Originalrechnung. Es ist keine Zahlung erforderlich.]
  } else {
    text[Zahlbar bis #text(data.due_date).]
    if data.issuer.iban != none {
      linebreak()
      text[IBAN · #text(data.issuer.iban)]
    }
  }
  linebreak()
  issuer-tax(data.issuer, gray)
}

#let invoice(data, design) = {
  let modern = design == "modern"
  let issued = data.number != none
  let title = if data.original != none { "Stornorechnung" } else if issued { "Rechnung" } else { "Rechnungsvorschau" }
  set document(title: title, author: "Rechnungsdienst")
  set text(font: if modern { "Libertinus Serif" } else { "New Computer Modern" }, lang: "de", size: 10.5pt, fill: if modern { ink } else { black })
  set par(leading: 0.65em)
  set page(
    paper: "a4",
    margin: (top: if modern { 27mm } else { 20mm }, bottom: 23mm, x: 23mm),
    header: [
      #if not issued [
        #align(right)[#text(font: mono, size: 9pt, weight: "bold", fill: if modern { blue } else { gray })[ENTWURF]]
      ]
      #v(2mm)
      #if modern { accent-rule(colors(data), 1.4pt) } else if data.accent != none {
        accent-rule(colors(data), 0.4pt)
      } else { line(length: 100%, stroke: 0.4pt + rule) }
    ],
    footer: context [
      #line(length: 100%, stroke: 0.4pt + rule)
      #v(2mm)
      #align(right)[#text(size: 9pt, fill: gray)[Seite #counter(page).display("1") von #counter(page).final().first()]]
    ],
  )
  if modern {
    brand(data)
    v(8mm)
    modern-details(data)
  } else {
    letterhead(data)
    invoice-heading(data, heading(data, false))
  }
  contacts(data)
  v(5mm)
  positions(data, modern)
  v(4mm)
  totals(data, modern)
  annexes(data.attachments, color: if modern { colors(data).strong } else { black })
}
