"""Tests for the accounting archive using synthetic documents."""

import csv
import json
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO, StringIO
from unittest.mock import Mock
from uuid import UUID
from zipfile import ZipFile

import pytest

from invoices.contracts import InvoiceView
from invoices.documents import accounting
from invoices.documents.accounting import AccountingZip
from invoices.export_contracts import ExportEntry, ExportSummary

_ISSUER = UUID(int=1)


def _entry(
    number: str = "RE-2026-000001",
    *,
    cancellation: bool = False,
    replacement: bool = False,
    customer: str = "Musterfirma GmbH",
    reference: str | None = None,
    related_number: str | None = None,
) -> ExportEntry:
    sign = -1 if cancellation else 1
    return ExportEntry(
        info=InvoiceView(
            id=UUID(int=2),
            number=number,
            status="issued",
            issue_date=date(2026, 4, 2),
            reference=reference,
            original_id=UUID(int=3) if cancellation else None,
            cancellation_id=None,
            replaces_invoice_id=UUID(int=3) if replacement else None,
            net_cents=10001 * sign,
            tax_cents=1900 * sign,
            gross_cents=11901 * sign,
            sha256=None,
            error=None,
            rules="synthetic",
        ).model_copy(update={"number": number, "reference": reference}),
        customer=customer,
        service_start=date(2026, 3, 1),
        service_end=date(2026, 3, 31),
        tax_rate=19,
        related_number=related_number,
    )


def _summary() -> ExportSummary:
    return ExportSummary(
        period="2026-04",
        created_at=datetime.fromisoformat("2026-04-03T10:30:00+02:00"),
        interim=True,
        invoice_count=2,
        cancellation_count=1,
        net_cents=10001,
        tax_cents=1900,
        gross_cents=11901,
    )


def test_archiv_enthaelt_originale_csv_und_geprueftes_manifest() -> None:
    output = BytesIO()
    archive = AccountingZip(output)
    archive.add(_entry(customer='Muster; "Nord"', reference="Auftrag 42"), b"pdf-1", b"xml-1")
    archive.add(
        _entry("RE-2026-000002", cancellation=True, related_number="RE-2026-000001"),
        b"pdf-2",
        b"xml-2",
    )
    archive.add(
        _entry("RE-2026-000003", replacement=True, related_number="RE-2026-000001"),
        b"pdf-3",
        b"xml-3",
    )
    archive.finish(_ISSUER, _summary(), include_xml=True)
    archive.close()
    assert not output.closed
    with ZipFile(output) as result:
        names = set(result.namelist())
        assert names == {
            "Rechnungen/RE-2026-000001.pdf",
            "Rechnungen/RE-2026-000002.pdf",
            "Rechnungen/RE-2026-000003.pdf",
            "XML/RE-2026-000001.xml",
            "XML/RE-2026-000002.xml",
            "XML/RE-2026-000003.xml",
            "Rechnungsuebersicht.csv",
            "manifest.json",
        }
        assert result.read("Rechnungen/RE-2026-000001.pdf") == b"pdf-1"
        assert result.read("XML/RE-2026-000001.xml") == b"xml-1"
        manifest = json.loads(result.read("manifest.json"))
        assert manifest["issuer_id"] == str(_ISSUER)
        assert manifest["include_xml"] is True
        assert manifest["summary"]["gross_cents"] == 11901
        assert manifest["files"] == {
            name: sha256(result.read(name)).hexdigest() for name in names - {"manifest.json"}
        }
        csv_bytes = result.read("Rechnungsuebersicht.csv")
        assert csv_bytes.startswith(b"\xef\xbb\xbf")
        rows = list(csv.DictReader(StringIO(csv_bytes.decode("utf-8-sig")), delimiter=";"))
        assert len(rows) == 3
        assert rows[0] == {
            "Belegnummer": "RE-2026-000001",
            "Belegart": "Rechnung",
            "Ausstellungsdatum": "02.04.2026",
            "Leistungsbeginn": "01.03.2026",
            "Leistungsende": "31.03.2026",
            "Empfänger": 'Muster; "Nord"',
            "Externe Referenz": "Auftrag 42",
            "Bezugsbeleg": "",
            "Netto": "100,01",
            "Steuersatz (%)": "19",
            "Steuer": "19,00",
            "Brutto": "119,01",
            "PDF-Pfad": "Rechnungen/RE-2026-000001.pdf",
        }
        assert rows[1]["Belegart"] == "Storno"
        assert rows[1]["Bezugsbeleg"] == "RE-2026-000001"
        assert [rows[1][key] for key in ("Netto", "Steuer", "Brutto")] == [
            "-100,01",
            "-19,00",
            "-119,01",
        ]
        assert rows[2]["Belegart"] == "Neuausstellung"
        assert rows[2]["Bezugsbeleg"] == "RE-2026-000001"


@pytest.mark.parametrize(
    "value", ["=1+1", "+SUM(A1)", "-2+3", "@SUM(A1)", "  =1", "\ufeff  =1", "\ttext"]
)
def test_tabellenformeln_werden_als_text_ausgegeben(value: str) -> None:
    output = BytesIO()
    archive = AccountingZip(output)
    archive.add(_entry(customer=value, reference=value), b"pdf", None)
    archive.finish(_ISSUER, _summary(), include_xml=False)
    with ZipFile(output) as result:
        data = result.read("Rechnungsuebersicht.csv").decode("utf-8-sig")
        row = next(csv.DictReader(StringIO(data), delimiter=";"))
        assert row["Empfänger"] == "'" + value
        assert row["Externe Referenz"] == "'" + value
        assert not any(name.startswith("XML/") for name in result.namelist())


def test_leeres_archiv_enthaelt_kopfzeile_und_manifest() -> None:
    output = BytesIO()
    archive = AccountingZip(output)
    summary = _summary().model_copy(
        update={
            "invoice_count": 0,
            "cancellation_count": 0,
            "net_cents": 0,
            "tax_cents": 0,
            "gross_cents": 0,
        }
    )
    archive.finish(_ISSUER, summary, include_xml=True)
    with ZipFile(output) as result:
        assert set(result.namelist()) == {"Rechnungsuebersicht.csv", "manifest.json"}
        rows = list(
            csv.reader(
                StringIO(result.read("Rechnungsuebersicht.csv").decode("utf-8-sig")), delimiter=";"
            )
        )
        assert len(rows) == 1
        assert json.loads(result.read("manifest.json"))["summary"]["gross_cents"] == 0


@pytest.mark.parametrize(
    "number", ["../RE-2026-000001", "RE-2026-000001\n", "RE-2026-12", "RE-2026-１２３４５６"]
)
def test_ungueltige_dateinamen_schliessen_das_archiv(number: str) -> None:
    output = BytesIO()
    archive = AccountingZip(output)
    with pytest.raises(ValueError, match="Invalid invoice number"):
        archive.add(_entry(number), b"pdf", None)
    archive.close()
    assert not output.closed
    with pytest.raises(ValueError, match="closed"):
        archive.finish(_ISSUER, _summary(), include_xml=False)


def test_doppelte_nummer_und_fehlender_bezug_werden_abgewiesen() -> None:
    output = BytesIO()
    archive = AccountingZip(output)
    archive.add(_entry(), b"pdf", None)
    with pytest.raises(ValueError, match="Duplicate"):
        archive.add(_entry(), b"pdf", None)
    archive.close()
    archive = AccountingZip(BytesIO())
    with pytest.raises(ValueError, match="Missing related"):
        archive.add(_entry(cancellation=True), b"pdf", None)
    archive.close()


@pytest.mark.parametrize(("xml", "requested"), [(None, True), (b"xml", False)])
def test_falsche_xml_option_verhindert_abschluss(xml: bytes | None, requested: bool) -> None:
    output = BytesIO()
    archive = AccountingZip(output)
    archive.add(_entry(), b"pdf", xml)
    with pytest.raises(ValueError, match="XML option"):
        archive.finish(_ISSUER, _summary(), include_xml=requested)
    archive.close()
    assert not output.closed
    with pytest.raises(ValueError, match="closed"):
        archive.add(_entry(), b"pdf", xml)


@pytest.mark.parametrize("stage", ["temporary", "wrapper"])
def test_initialisierungsfehler_lassen_ausgabe_offen(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    output = BytesIO()
    temporary = BytesIO()
    failure = OSError("Temporary storage unavailable")
    if stage == "temporary":
        monkeypatch.setattr(accounting, "TemporaryFile", Mock(side_effect=failure))
    else:
        monkeypatch.setattr(accounting, "TemporaryFile", Mock(return_value=temporary))
        monkeypatch.setattr(accounting, "TextIOWrapper", Mock(side_effect=failure))
    with pytest.raises(OSError, match="Temporary storage unavailable"):
        AccountingZip(output)
    assert not output.closed
    assert temporary.closed == (stage == "wrapper")
