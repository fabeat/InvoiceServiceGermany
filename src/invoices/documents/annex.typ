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
    // Reserve the actual heading height and give the rest of each page to the source.
    let inset = 14mm
    for (index, attachment) in attachments.enumerate() {
      let title = if attachment.description != none { attachment.description } else { attachment.filename }
      for (page-index, path) in attachment.pages.enumerate() {
        let heading = [
          #text(size: 14pt, weight: "bold", fill: color)[Anlage #(index + 1)]
          #text[ · ]
          #position-text(title, 210mm - 2 * inset)
          #if attachment.pages.len() > 1 [
            #linebreak()
            #text(size: 9pt)[Blatt #(page-index + 1) von #attachment.pages.len()]
          ]
        ]
        page(
          margin: (top: 20mm, bottom: 19mm, x: inset),
          grid(
            rows: (auto, 1fr),
            columns: (100%,),
            row-gutter: 2mm,
            heading,
            image(path, width: 100%, height: 100%, fit: "contain"),
          ),
        )
      }
    }
  }
}
