#import "standard.typ": invoice
#let data = json(bytes(sys.inputs.at("payload")))
#invoice(data, "minimal")
