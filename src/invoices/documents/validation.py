import subprocess
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock
from unicodedata import normalize
from xml.etree import ElementTree as ET

import facturx
from pypdf import PdfReader
from pypdf.generic import StreamObject
from saxonche import PySaxonProcessor

RULES = Path(facturx.__file__).parent / "xsd_and_schematron/facturx-en16931/FACTUR-X_EN16931.xslt"


_lock = Lock()
_pdf_slots = BoundedSemaphore(2)


def check_xml(xml: bytes) -> list[str]:
    with _lock:
        return _validate(xml)


def _validate(xml: bytes) -> list[str]:
    facturx.xml_check_xsd(xml, flavor="factur-x", level="en16931")
    # facturx's network client is optional. Execute the packaged stylesheet locally.
    with PySaxonProcessor(license=False) as processor:
        stylesheet = processor.new_xslt30_processor().compile_stylesheet(stylesheet_file=str(RULES))
        result = stylesheet.transform_to_string(xdm_node=processor.parse_xml(xml_text=xml.decode()))
    report = ET.fromstring(result)
    if not report.findall(".//{*}fired-rule"):
        raise ValueError("Schematron did not run")
    return [
        " ".join(node.itertext()).strip()
        for node in report.findall(".//{*}failed-assert")
        if not _valid_document_multiplicity(node, xml)
    ]


def _valid_document_multiplicity(assertion: ET.Element, xml: bytes) -> bool:
    # factur-x 7.10 counts these fields across all BG-24s. EN 16931 v1.3.17
    # (ConnectingEurope #508) applies the cardinality to each document.
    field = {"CII-SR-475": "Name", "CII-SR-476": "AttachmentBinaryObject"}.get(
        assertion.get("id", "")
    )
    if not field or assertion.get("flag") != "warning":
        return False
    legacy = f"count(ram:AdditionalReferencedDocument[normalize-space(ram:TypeCode) = '916']/ram:{field}) <= 1"
    if assertion.get("test") != legacy:
        return False
    documents = [
        document
        for document in ET.fromstring(xml).findall(
            "./{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeAgreement/{*}AdditionalReferencedDocument"
        )
        if (document.findtext("{*}TypeCode") or "").strip() == "916"
    ]
    return len(documents) > 1 and all(len(node.findall("{*}" + field)) <= 1 for node in documents)


def compact(value: str) -> str:
    value = value.replace("\u200b", "").replace("\xad", "")
    return "".join(normalize("NFKC", value).split())


def embedded_xml(pdf: bytes) -> bytes:
    return PdfReader(BytesIO(pdf)).attachments["factur-x.xml"][0]


def _amount(value: str) -> str:
    return f"{Decimal(value):,.2f}".translate(str.maketrans(",.", ".,"))


def _visible_lines(document: ET.Element) -> str:
    rows = []
    for line in document.findall(".//{*}IncludedSupplyChainTradeLineItem"):
        name = line.findtext(".//{*}SpecifiedTradeProduct/{*}Name")
        details = line.findtext(".//{*}SpecifiedTradeProduct/{*}Description") or ""
        quantity = line.find(".//{*}BilledQuantity")
        price = line.findtext(".//{*}NetPriceProductTradePrice/{*}ChargeAmount")
        net = line.findtext(".//{*}LineTotalAmount")
        if not name or quantity is None or not quantity.text or not price or not net:
            raise ValueError("Missing line item")
        unit = {"HUR": "Std.", "C62": "Stk."}[quantity.attrib["unitCode"]]
        count = quantity.text.replace(".", ",")
        rows.append(f"{name}{details}{count}{unit}{_amount(price)}€{_amount(net)}€")
    return "".join(rows)


def check_hybrid(pdf: bytes, xml: bytes) -> None:
    reader = PdfReader(BytesIO(pdf))
    if dict(reader.attachments) != {"factur-x.xml": [xml]}:
        raise ValueError("Unexpected embedded file")
    metadata = reader.root_object["/Metadata"].get_object()
    if not isinstance(metadata, StreamObject):
        raise ValueError("Missing XMP stream")
    xmp = metadata.get_data()
    if b"factur-x.xml" not in xmp or b"EN 16931" not in xmp:
        raise ValueError("Invalid Factur-X metadata")
    if check_xml(xml):
        raise ValueError("Invalid EN 16931 document")
    document = ET.fromstring(xml)
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text().replace("\u200b", "").replace("\xad", "").rstrip()
        footer = f"\nSeite {index} von {len(reader.pages)}"
        if not text.endswith(footer):
            raise ValueError("Inconsistent page numbering")
        pages.append(text[: -len(footer)])
    if not pages:
        raise ValueError("Missing pages")
    header = "LeistungMengeEinzelpreisNetto"
    visible = ""
    seen_header = False
    for page in pages:
        text = compact(page)
        # A table can start on a later page when the first row is tall.
        if seen_header:
            text = text.removeprefix(header)
        elif header in text:
            seen_header = True
        visible += text
    required = ["ExchangedDocument/{*}ID", "SellerTradeParty/{*}Name", "BuyerTradeParty/{*}Name"]
    labels = [document.findtext(".//{*}" + field) for field in required]
    labels.append(header + _visible_lines(document))
    for tag in ("TaxBasisTotalAmount", "TaxTotalAmount", "GrandTotalAmount"):
        amount = document.findtext(
            ".//{*}SpecifiedTradeSettlementHeaderMonetarySummation/{*}" + tag
        )
        if not amount:
            raise ValueError("Missing total")
        labels.append(_amount(amount) + "€")
    if any(not text or compact(text) not in visible for text in labels):
        raise ValueError("Inconsistent visible invoice data")


def check_pdfa(pdf: bytes) -> None:
    with _pdf_slots, TemporaryDirectory() as work:
        path = Path(work) / "document.pdf"
        path.write_bytes(pdf)
        report = subprocess.run(
            ["verapdf", "--format", "text", "-f", "3b", str(path)],
            check=False,
            capture_output=True,
            timeout=90,
        )
        if report.stdout.strip().startswith(b"FAIL "):
            raise ValueError("Not PDF/A-3b")
        if report.returncode or not report.stdout.strip().startswith(b"PASS "):
            raise OSError("PDF/A validator unavailable")


def assemble(source: bytes, xml: bytes) -> bytes:
    result = facturx.generate_from_binary(source, xml, afrelationship="alternative")
    check_hybrid(result, xml)
    return result
