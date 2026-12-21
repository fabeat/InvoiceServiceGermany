"""Local Factur-X operations without logging document content."""

import logging
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

import facturx
import lxml.etree as etree

# Base64 in BT-125 can exceed libxml2's limit for a single text node.
# Keep the normal parser safeguards and collect its events in a local tree.
_LARGE_XML = 9_000_000


def _large_document(xml: bytes):
    if len(xml) > 32 * 1024 * 1024 or b"<!DOCTYPE" in xml:
        raise ValueError("Invalid invoice XML")
    parser = etree.XMLParser(target=etree.TreeBuilder(), resolve_entities=False, no_network=True)
    return etree.fromstring(xml, parser)


_private_call = ContextVar("facturx_private_call", default=False)


class _DocumentLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _private_call.get()


# factur-x uses this dedicated logger for its diagnostics, including XML and XMP.
logging.getLogger("factur-x").addFilter(_DocumentLogFilter())


@contextmanager
def private_document_logs() -> Generator[None]:
    # Context-local state keeps simultaneous, unrelated library calls visible.
    token = _private_call.set(True)
    try:
        yield
    finally:
        _private_call.reset(token)


def check_xsd(xml: bytes) -> None:
    """Validate against the bundled EN 16931 schema."""
    with private_document_logs():
        facturx.xml_check_xsd(
            _large_document(xml) if len(xml) >= _LARGE_XML else xml,
            flavor="factur-x",
            level="en16931",
        )


def generate(source: bytes, xml: bytes) -> bytes:
    """Embed the XML in the PDF without emitting document data to logs."""
    with private_document_logs():
        if len(xml) >= _LARGE_XML:
            # Give factur-x the original bytes and explicit metadata. Its default
            # metadata and schema paths would reparse the same long text node.
            root = _large_document(xml)
            facturx.xml_check_xsd(root, flavor="factur-x", level="en16931")
            return facturx.generate_from_binary(
                source,
                xml,
                flavor="factur-x",
                level="en16931",
                check_xsd=False,
                pdf_metadata={
                    "title": root.findtext("./{*}ExchangedDocument/{*}ID"),
                    "author": root.findtext(".//{*}SellerTradeParty/{*}Name"),
                },
                afrelationship="alternative",
            )
        return facturx.generate_from_binary(source, xml, afrelationship="alternative")
