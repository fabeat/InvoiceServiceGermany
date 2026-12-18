// Named colors retain their original text and background colors.
#let palette = (
  teal: (strong: rgb("#17685e"), soft: rgb("#e9f1f0")),
  navy: (strong: rgb("#203c68"), soft: rgb("#e9eef6")),
  berry: (strong: rgb("#862852"), soft: rgb("#f6eaf0")),
)

#let luminance(color) = {
  let channels = color.components().slice(0, 3).map(channel => {
    let value = channel / 100%
    if value <= 0.04045 { value / 12.92 }
    else { calc.pow((value + 0.055) / 1.055, 2.4) }
  })
  0.2126 * channels.at(0) + 0.7152 * channels.at(1) + 0.0722 * channels.at(2)
}

#let accent-colors(name, default-strong, default-soft) = {
  if name == none {
    (strong: default-strong, soft: default-soft, decoration: default-strong, custom: false)
  } else if name.starts-with("#") {
    let original = rgb(name)
    let soft = original.lighten(90%)
    let strong = original
    // Text must have at least 4.5:1 contrast on the tinted background and white.
    for amount in (10%, 20%, 30%, 40%, 50%, 60%) {
      if luminance(soft) + 0.05 < 4.5 * (luminance(strong) + 0.05) {
        strong = original.darken(amount)
      }
    }
    (strong: strong, soft: soft, decoration: original, custom: true)
  } else {
    let named = palette.at(name)
    (strong: named.strong, soft: named.soft, decoration: named.strong, custom: false)
  }
}

// A neutral edge keeps even white and very pale rules visible on paper.
#let accent-rule(colors, thickness) = {
  if colors.custom {
    rect(width: 100%, height: thickness, fill: colors.decoration, stroke: 0.2pt + rgb("#767676"))
  } else {
    line(length: 100%, stroke: thickness + colors.decoration)
  }
}
