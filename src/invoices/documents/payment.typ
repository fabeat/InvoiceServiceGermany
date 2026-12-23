#import "position.typ": position-text

#let payment-account(issuer) = {
  if issuer.iban != none {
    linebreak()
    text[IBAN · #text(issuer.iban)]
    if issuer.bank_name != none {
      linebreak()
      text[Bank · #position-text(issuer.bank_name, 135mm)]
    }
    if issuer.bic != none {
      linebreak()
      text[BIC · #text(issuer.bic)]
    }
  }
}
