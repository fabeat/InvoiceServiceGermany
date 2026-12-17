"""Offline PDF/A-3 and EN 16931 feasibility check, exclusively for synthetic data."""

import argparse
import subprocess
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

import facturx
import typst
from pypdf import PdfReader
from pypdf.generic import StreamObject
from saxonche import PySaxonProcessor

ROOT = Path(__file__).resolve().parents[1]
RULES = Path(facturx.__file__).parent / "xsd_and_schematron/facturx-en16931/FACTUR-X_EN16931.xslt"


def check_xml(xml: bytes) -> list[str]:
    facturx.xml_check_xsd(xml, flavor="factur-x", level="en16931")
    # facturx's network client is optional. Execute the packaged stylesheet locally.
    with PySaxonProcessor(license=False) as processor:
        stylesheet = processor.new_xslt30_processor().compile_stylesheet(stylesheet_file=str(RULES))
        result = stylesheet.transform_to_string(xdm_node=processor.parse_xml(xml_text=xml.decode()))
    report = ET.fromstring(result)
    if not report.findall(".//{*}fired-rule"):
        raise ValueError("Schematron did not run")
    return [" ".join(n.itertext()).strip() for n in report.findall(".//{*}failed-assert")]


def build() -> bytes:
    source = (ROOT / "examples/reference.typ").read_bytes()
    pdf = typst.compile(source, pdf_standards=["a-3b"], ignore_system_fonts=True)
    xml = (ROOT / "examples/reference.xml").read_bytes()
    result = facturx.generate_from_binary(pdf, xml, afrelationship="alternative")
    reader = PdfReader(BytesIO(result))
    if dict(reader.attachments) != {"factur-x.xml": [xml]}:
        raise ValueError("Unexpected embedded file")
    metadata = reader.root_object["/Metadata"].get_object()
    if not isinstance(metadata, StreamObject):
        raise ValueError("Missing XMP stream")
    xmp = metadata.get_data()
    visible = " ".join(page.extract_text() for page in reader.pages)
    for expected in (
        "TEST-2026-001",
        "Beispielstudio GmbH",
        "Musterfirma GmbH",
        "3.200,00",
        "608,00",
        "3.808,00",
    ):
        if expected not in visible:
            raise ValueError(f"Missing visible reference value: {expected}")
    if b"factur-x.xml" not in xmp or b"EN 16931" not in xmp:
        raise ValueError("Missing Factur-X metadata")
    errors = check_xml(reader.attachments["factur-x.xml"][0])
    if errors:
        raise ValueError(errors)
    bad = xml.replace(b">3808.00</ram:GrandTotalAmount>", b">3809.00</ram:GrandTotalAmount>")
    if not check_xml(bad):
        raise ValueError("Inconsistent totals accepted")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    target.write_bytes(build())
    report = subprocess.run(
        ["verapdf", "--format", "text", "-f", "3b", str(target.resolve())],
        check=True,
        capture_output=True,
        text=True,
        timeout=90,
    )
    print(report.stdout)
    if not report.stdout.strip().startswith("PASS "):
        raise SystemExit("PDF/A-3b validation failed")
