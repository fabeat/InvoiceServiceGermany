"""Local integrity and structure checks for downloaded documents."""

import logging
import subprocess
import sys
from io import BytesIO
from xml.etree import ElementTree as ET
from xml.parsers import expat

from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, StreamObject

from invoices.checksum import content_digest

_CII_ROOT = "{urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100}CrossIndustryInvoice"
_XMP = "{adobe:ns:meta/}"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_FX = "{urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#}"


def _check_pdf(body: bytes, *, preview: bool, schema_only: bool = False) -> bytes | None:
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
    if preview:
        if attachments or associated:
            raise ValueError
    else:
        if (
            len(attachments) != 1
            or attachments[0].name != "factur-x.xml"
            or associated is None
            or len(associated) != 1
            or not isinstance(associated[0], IndirectObject)
            or associated[0].get_object() is not attachments[0].pdf_object
        ):
            raise ValueError
        spec = attachments[0].pdf_object
        if (
            spec.get("/Type") != "/Filespec"
            or spec.get("/F") != "factur-x.xml"
            or spec.get("/UF") != "factur-x.xml"
            or spec.get("/AFRelationship") != "/Alternative"
        ):
            raise ValueError
        metadata = root.get("/Metadata")
        if metadata is None or not isinstance(metadata.get_object(), StreamObject):
            raise ValueError
        metadata = metadata.get_object()
        if metadata.get("/Type") != "/Metadata" or metadata.get("/Subtype") != "/XML":
            raise ValueError
        _check_xmp(metadata.get_data())
        xml = attachments[0].content
        _check_xml(xml, schema_only=schema_only)
        return xml
    return None


def _safe_xml(body: bytes) -> ET.Element:
    parser = expat.ParserCreate(namespace_separator="}")

    def reject_doctype(*_: object) -> None:
        raise ValueError

    # Reject the DTD before any entity declarations can be processed.
    parser.StartDoctypeDeclHandler = reject_doctype
    parser.Parse(body, True)
    return ET.fromstring(body)


def _check_xmp(body: bytes) -> None:
    document = _safe_xml(body)
    if document.tag != _XMP + "xmpmeta":
        raise ValueError
    descriptions = document.findall(f"{_RDF}RDF/{_RDF}Description")
    if len(document.findall(_RDF + "RDF")) != 1:
        raise ValueError
    for name, value in (
        ("DocumentType", "INVOICE"),
        ("DocumentFileName", "factur-x.xml"),
        ("Version", "1.0"),
        ("ConformanceLevel", "EN 16931"),
    ):
        tag = _FX + name
        matches = [
            child for description in descriptions for child in description if child.tag == tag
        ]
        if (
            len(matches) != 1
            or len(list(document.iter(tag))) != 1
            or any(tag in element.attrib for element in document.iter())
            or matches[0].attrib
            or len(matches[0])
            or matches[0].text != value
        ):
            raise ValueError


def _check_xml(body: bytes, *, schema_only: bool = False) -> None:
    document = _safe_xml(body)
    if (
        document.tag != _CII_ROOT
        or document.findtext(
            "{*}ExchangedDocumentContext/{*}GuidelineSpecifiedDocumentContextParameter/{*}ID"
        )
        != "urn:cen.eu:en16931:2017"
        or document.findtext("{*}ExchangedDocument/{*}TypeCode") not in {"380", "381"}
    ):
        raise ValueError

    if schema_only:
        import facturx

        facturx.xml_check_xsd(body, flavor="factur-x", level="en16931")
        return

    # The shared local validator runs both the packaged XSD and EN 16931 rules.
    # Its diagnostics stay inside the isolated process.
    from invoices.documents.validation import check_xml

    if check_xml(body):
        raise ValueError


class _ParserWarnings(logging.Handler):
    """Record warnings without formatting potentially confidential parser values."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.seen = False

    def emit(self, record: logging.LogRecord) -> None:
        self.seen = True


def parser_warnings() -> _ParserWarnings:
    # Logging is configured exclusively in the disposable parser process.
    warnings = _ParserWarnings()
    logger = logging.getLogger("pypdf")
    logger.handlers = [warnings]
    logger.setLevel(logging.WARNING)
    logger.propagate = False
    return warnings


def _parse_document(body: bytes, extension: str, *, preview: bool) -> None:
    warnings = parser_warnings()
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
