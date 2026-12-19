"""Tests for private local Factur-X operations."""

import logging
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event

import facturx
import pytest
from pypdf import PdfReader, PdfWriter

from invoices.documents.facturx_adapter import check_xsd, generate, private_document_logs

_REFERENCE = Path(__file__).resolve().parents[2] / "examples/reference.xml"
_MARKER = "VertraulicherPruefwert731"


def test_erfolgreiche_pruefung_und_einbettung_protokollieren_keine_belegdaten(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    xml = _REFERENCE.read_bytes().replace(b"Beispielstudio GmbH", _MARKER.encode())
    check_xsd(xml)
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    source = BytesIO()
    writer.write(source)

    result = generate(source.getvalue(), xml)
    assert PdfReader(BytesIO(result)).attachments["factur-x.xml"] == [xml]
    assert _MARKER not in caplog.text
    assert not any(record.name == "factur-x" for record in caplog.records)


def test_fehlerhafte_schemawerte_bleiben_auch_bei_debug_vertraulich(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    xml = _REFERENCE.read_bytes().replace(b">3200.00<", f">{_MARKER}<".encode())
    with pytest.raises(Exception, match="not valid against the official XML Schema Definition"):
        check_xsd(xml)
    assert not caplog.records

    # A separate caller retains the library's original logging behavior.
    with pytest.raises(Exception, match="not valid against the official XML Schema Definition"):
        facturx.xml_check_xsd(xml, flavor="factur-x", level="en16931")
    assert _MARKER in caplog.text


def test_gleichzeitige_fremde_aufrufe_bleiben_sichtbar(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    entered, release = Event(), Event()
    logger = logging.getLogger("factur-x")

    def blocked_check(*args: object, **kwargs: object) -> bool:
        logger.debug("private diagnostic")
        entered.set()
        assert release.wait(timeout=5)
        raise ValueError("synthetic failure")

    monkeypatch.setattr(facturx, "xml_check_xsd", blocked_check)
    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(check_xsd, b"synthetic")
        try:
            assert entered.wait(timeout=5)
            logger.debug("external diagnostic")
        finally:
            release.set()
        with pytest.raises(ValueError, match="synthetic failure"):
            result.result(timeout=5)
    logger.debug("after failure")
    assert "private diagnostic" not in caplog.text
    assert "external diagnostic" in caplog.text
    assert "after failure" in caplog.text


def test_verschachtelte_aufrufe_stellen_den_kontext_wieder_her(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    logger = logging.getLogger("factur-x")
    with private_document_logs():
        with pytest.raises(ValueError), private_document_logs():
            raise ValueError
        logger.error("private diagnostic")
    logger.error("external diagnostic")
    assert "private diagnostic" not in caplog.text
    assert "external diagnostic" in caplog.text
