"""Local integrity and structure checks for downloaded documents."""

import logging
import subprocess
import sys
from io import BytesIO
from xml.etree import ElementTree as ET
from xml.parsers import expat

from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject

from invoices.checksum import content_digest

_CII_ROOT = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100}CrossIndustryInvoice"
_TRANSACTION = "{*}SupplyChainTradeTransaction"
_AGREEMENT = _TRANSACTION + "/{*}ApplicableHeaderTradeAgreement"
_SETTLEMENT = _TRANSACTION + "/{*}ApplicableHeaderTradeSettlement"
_AMOUNTS = _SETTLEMENT + "/{*}SpecifiedTradeSettlementHeaderMonetarySummation"
_LINE = _TRANSACTION + "/{*}IncludedSupplyChainTradeLineItem"


def _check_pdf(body: bytes, *, preview: bool) -> None:
    if not body.startswith(b"%PDF-") or not body.rstrip().endswith(b"%%EOF"):
        raise ValueError
    reader = PdfReader(BytesIO(body), strict=True)
    root = reader.trailer["/Root"].get_object()
    if (
        reader.is_encrypted
        or not isinstance(root, DictionaryObject)
        or root.get("/Type") != "/Catalog"
        or not reader.pages
    ):
        raise ValueError
    for page in reader.pages:
        # Resolve page dimensions and streams because pypdf reads objects lazily.
        _ = page.mediabox
        contents = page.get_contents()
        if contents is not None:
            contents.get_data()
        for annotation in page.get("/Annots", []):
            if annotation.get_object().get("/Subtype") == "/FileAttachment":
                raise ValueError

    attachments = list(reader.attachment_list)
    associated = root.get("/AF")
    if associated is not None:
        associated = associated.get_object()
        if not isinstance(associated, ArrayObject):
            raise ValueError
        if associated and (
            len(associated) != 1
            or len(attachments) != 1
            or associated[0].get_object() is not attachments[0].pdf_object
        ):
            raise ValueError
    if preview:
        if attachments or associated:
            raise ValueError
    else:
        if len(attachments) != 1 or attachments[0].name != "factur-x.xml":
            raise ValueError
        _check_xml(attachments[0].content)


def _check_xml(body: bytes) -> None:
    parser = expat.ParserCreate(namespace_separator="}")
    root: str | None = None

    def start_element(name: str, _: dict[str, str]) -> None:
        nonlocal root
        if root is None:
            root = name

    def reject_doctype(*_: object) -> None:
        raise ValueError

    # Reject the DTD before any entity declarations can be processed.
    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = start_element
    parser.Parse(body, True)
    if root != _CII_ROOT:
        raise ValueError

    # The packaged validator can log invalid values. It runs only in the isolated process.
    import facturx

    facturx.xml_check_xsd(body, flavor="factur-x", level="en16931")
    document = ET.fromstring(body)
    required = (
        "{*}ExchangedDocumentContext/{*}GuidelineSpecifiedDocumentContextParameter/{*}ID",
        "{*}ExchangedDocument/{*}ID",
        "{*}ExchangedDocument/{*}TypeCode",
        "{*}ExchangedDocument/{*}IssueDateTime/{*}DateTimeString",
        _AGREEMENT + "/{*}SellerTradeParty/{*}Name",
        _AGREEMENT + "/{*}BuyerTradeParty/{*}Name",
        _SETTLEMENT + "/{*}InvoiceCurrencyCode",
        _AMOUNTS + "/{*}TaxTotalAmount",
        _AMOUNTS + "/{*}GrandTotalAmount",
    )
    lines = document.findall(_LINE)
    line_fields = (
        "{*}SpecifiedTradeProduct/{*}Name",
        "{*}SpecifiedLineTradeSettlement/{*}SpecifiedTradeSettlementLineMonetarySummation/{*}LineTotalAmount",
    )
    if not lines or any(not (document.findtext(path) or "").strip() for path in required):
        raise ValueError
    if any(not (line.findtext(path) or "").strip() for line in lines for path in line_fields):
        raise ValueError


class _ParserWarnings(logging.Handler):
    """Record warnings without formatting potentially confidential parser values."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.seen = False

    def emit(self, record: logging.LogRecord) -> None:
        self.seen = True


def _parse_document(body: bytes, extension: str, *, preview: bool) -> None:
    # Logging is configured exclusively in the disposable parser process.
    warnings = _ParserWarnings()
    logger = logging.getLogger("pypdf")
    logger.handlers = [warnings]
    logger.setLevel(logging.WARNING)
    logger.propagate = False
    if extension == "pdf":
        _check_pdf(body, preview=preview)
    elif extension == "xml" and not preview:
        _check_xml(body)
    else:
        raise ValueError
    if warnings.seen:
        raise ValueError


def check_document(body: bytes, extension: str, digest: str, *, preview: bool = False) -> None:
    """Reject missing, mismatched or structurally invalid documents without exposing data."""
    try:
        if digest != content_digest(body) or extension not in {"pdf", "xml"}:
            raise ValueError
        # Parsers may log document fragments. Keep their output and environment isolated.
        result = subprocess.run(
            [sys.executable, "-I", "-m", "invoices.document_check", extension, str(int(preview))],
            input=body,
            capture_output=True,
            env={},
            timeout=30,
            check=False,
        )
        if result.returncode or result.stdout or result.stderr:
            raise ValueError
    except Exception:
        raise ValueError("Invalid document") from None


if __name__ == "__main__":
    try:
        _parse_document(sys.stdin.buffer.read(), sys.argv[1], preview=sys.argv[2] == "1")
    except Exception:
        sys.exit(1)
