"""Local integrity and structure checks for downloaded documents."""

from io import BytesIO
from xml.parsers import expat

from pypdf import PdfReader
from pypdf.generic import DictionaryObject

from invoices.checksum import content_digest

_CII_ROOT = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100}CrossIndustryInvoice"


def _check_pdf(body: bytes) -> None:
    if not body.startswith(b"%PDF-") or not body.rstrip().endswith(b"%%EOF"):
        raise ValueError
    reader = PdfReader(BytesIO(body), strict=True)
    root = reader.trailer["/Root"].get_object()
    if (
        reader.is_encrypted
        or not isinstance(root, DictionaryObject)
        or root.get("/Type") != "/Catalog"
    ):
        raise ValueError
    if not reader.pages:
        raise ValueError
    for page in reader.pages:
        # Resolve page dimensions and streams because pypdf reads objects lazily.
        _ = page.mediabox
        contents = page.get_contents()
        if contents is not None:
            contents.get_data()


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


def check_document(body: bytes, extension: str, digest: str) -> None:
    """Reject missing, mismatched or structurally invalid documents without exposing data."""
    try:
        if digest != content_digest(body):
            raise ValueError
        if extension == "pdf":
            _check_pdf(body)
        elif extension == "xml":
            _check_xml(body)
        else:
            raise ValueError
    except Exception:
        # Parsers may include document fragments in their exception messages.
        raise ValueError("Invalid document") from None
