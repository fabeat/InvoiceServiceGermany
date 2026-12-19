"""Local Factur-X operations without logging document content."""

import logging
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

import facturx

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
        facturx.xml_check_xsd(xml, flavor="factur-x", level="en16931")


def generate(source: bytes, xml: bytes) -> bytes:
    """Embed the XML in the PDF without emitting document data to logs."""
    with private_document_logs():
        return facturx.generate_from_binary(source, xml, afrelationship="alternative")
