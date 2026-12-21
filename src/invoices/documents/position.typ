// Measure tokens in the active font before adding discretionary breaks.
#let numeric-widths(wide, long-quantity: false) = if wide {
  (if long-quantity { 38mm } else { 29mm }, 33mm, 37mm)
} else { (if long-quantity { 33mm } else { 22mm }, 30mm, 30mm) }
#let position-columns(wide, long-quantity: false) = (1fr, ..numeric-widths(wide, long-quantity: long-quantity))
// All designs use A4 with 23 mm side margins and 4 pt cell insets.
#let position-width(wide, long-quantity: false) = 164mm - numeric-widths(wide, long-quantity: long-quantity).sum() - 8pt

#let position-text(value, width) = context {
  let wrapped = value.replace(regex("\\S{16,}"), match => {
    let token = match.text
    if measure(text(token)).width > width {
      token.clusters().chunks(4).map(chunk => chunk.join()).join("\u{200b}")
    } else { token }
  })
  text(wrapped)
}
