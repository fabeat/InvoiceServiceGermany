#import "position.typ": position-text

// Uploaded names are rendered as text. Only generated page paths reach image().
#let annexes(attachments, color: black) = {
  if attachments.len() > 0 {
    v(5mm)
    text(weight: "bold", fill: color)[Anlagenverzeichnis]
    v(2mm)
    for (index, attachment) in attachments.enumerate() {
      let title = if attachment.description != none { attachment.description } else { attachment.filename }
      block(width: 100%, above: 2pt, below: 2pt)[
        #text(weight: "bold")[Anlage #(index + 1)]
        #text[ · ]
        #position-text(title, 164mm)
        #if attachment.description != none and attachment.filename != title [
          #linebreak()
          #position-text(attachment.filename, 164mm)
        ]
      ]
    }
    for (index, attachment) in attachments.enumerate() {
      for (page-index, path) in attachment.pages.enumerate() {
        pagebreak()
        context {
          let title = if attachment.description != none { attachment.description } else { attachment.filename }
          let heading = [
            #text(size: 14pt, weight: "bold", fill: color)[Anlage #(index + 1)]
            #text[ · ]
            #position-text(title, 164mm)
            #if attachment.pages.len() > 1 [
              #linebreak()
              #text(size: 9pt)[Blatt #(page-index + 1) von #attachment.pages.len()]
            ]
          ]
          let heading-height = measure(block(width: 100%, heading)).height
          block(width: 100%, heading)
          v(3mm)
          // All invoice designs use the same A4 margins (27 mm top, 23 mm bottom).
          image(path, width: 100%, height: 247mm - heading-height - 5mm, fit: "contain")
        }
      }
    }
  }
}
