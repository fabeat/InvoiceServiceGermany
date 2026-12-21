#let issuer-tax(issuer, color) = {
  if issuer.tax_number != none {
    text(fill: color)[Steuernummer · #text(issuer.tax_number)]
  }
  if issuer.vat_id != none {
    if issuer.tax_number != none { linebreak() }
    text(fill: color)[USt-IdNr. · #text(issuer.vat_id)]
  }
  if issuer.tax_number == none and issuer.vat_id == none {
    text(fill: color)[Steuerangaben fehlen · Entwurf]
  }
}

// Keep each group's basis and tax together while allowing long summaries to paginate.
#let tax-summary(data) = {
  if data.groups.len() == 1 {
    text[Zwischensumme netto · #text(data.net)]
    linebreak()
    text[Umsatzsteuer #text(data.groups.first().rate) % · #text(data.groups.first().tax)]
  } else {
    for (index, group) in data.groups.enumerate() {
      block(breakable: false)[
        #text[Bemessungsgrundlage #text(group.rate) % · #text(group.net)]
        #linebreak()
        #text[Umsatzsteuer #text(group.rate) % · #text(group.tax)]
      ]
      if index < data.groups.len() - 1 { v(2mm) }
    }
    v(3mm)
    text[Zwischensumme netto · #text(data.net)]
    linebreak()
    text[Umsatzsteuer gesamt · #text(data.tax)]
  }
}
