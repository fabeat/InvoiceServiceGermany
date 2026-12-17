import argparse
from pathlib import Path

import typst

from invoices.documents.validation import assemble, check_pdfa, check_xml

ROOT = Path(__file__).resolve().parents[1]


def build() -> bytes:
    source = (ROOT / "examples/reference.typ").read_bytes()
    pdf = typst.compile(source, pdf_standards=["a-3b"], ignore_system_fonts=True)
    xml = (ROOT / "examples/reference.xml").read_bytes()
    result = assemble(pdf, xml)
    bad = xml.replace(b">3808.00</ram:GrandTotalAmount>", b">3809.00</ram:GrandTotalAmount>")
    if not check_xml(bad):
        raise ValueError("Inconsistent totals accepted")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    document = build()
    check_pdfa(document)
    target.write_bytes(document)
    print("PASS", target, "3b")
