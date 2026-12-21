#import "position.typ": position-text

#let contact-block(label, contact) = {
  if contact != none {
    block(breakable: true)[
      #text(weight: "bold")[Kontakt · #text(label)]
      #for (key, title) in (("name", "Name"), ("email", "E-Mail"), ("phone", "Telefon")) {
        if contact.at(key) != none {
          linebreak()
          text[#text(title) · #position-text(contact.at(key), 135mm)]
        }
      }
    ]
  }
}

#let contacts(data) = {
  if data.seller_contact != none or data.buyer_contact != none {
    v(3mm)
    contact-block("Aussteller", data.seller_contact)
    contact-block("Empfänger", data.buyer_contact)
  }
}
