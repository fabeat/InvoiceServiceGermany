// Only these colors may be selected by invoice data.
#let palette = (
  teal: (strong: rgb("#17685e"), soft: rgb("#e9f1f0")),
  navy: (strong: rgb("#203c68"), soft: rgb("#e9eef6")),
  berry: (strong: rgb("#862852"), soft: rgb("#f6eaf0")),
)

#let accent-colors(name, default-strong, default-soft) = {
  if name == none { (strong: default-strong, soft: default-soft) }
  else { palette.at(name) }
}
