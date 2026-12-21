"""Tests for the accounting archive using synthetic documents."""

import csv
import json
from dataclasses import replace
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO, StringIO
from unittest.mock import Mock
from uuid import UUID
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from invoices.contracts import (
    CalculatedInvoice,
    Customer,
    InvoiceLine,
    InvoiceRequest,
    InvoiceView,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    OriginalReference,
    ServicePeriod,
    TaxCategory,
)
from invoices.documents import accounting
from invoices.documents.accounting import AccountingZip, check_export_values
from invoices.documents.cii import build_xml
from invoices.domain import calculate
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
        totals=CalculatedInvoice(
            line_net_cents=(10001,),
            net_cents=10001,
            tax_cents=1900,
            gross_cents=11901,
            tax_rate_percent=19,
        ),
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


def _original(
    *,
    category: TaxCategory = "standard",
    discount: str | None = None,
    cancellation: bool = False,
    replacement: bool = False,
    reference: str | None = "Auftrag 42",
) -> tuple[ET.Element, ExportEntry]:
    entry = _entry(
        cancellation=cancellation,
        replacement=replacement,
        reference=reference,
        related_number="RE-2026-000009" if cancellation or replacement else None,
    )
    profile = Issuer(
        name="Beispiel GmbH",
        street="Musterweg 1",
        postal_code="20095",
        city="Hamburg",
        country="DE",
        tax_number="22/123/45678",
        tax_category=category,
    )
    request = InvoiceRequest(
        schema_version="1",
        external_reference=entry.info.reference,
        customer=Customer(
            name=entry.customer,
            street="Beispielweg 5",
            postal_code="10115",
            city="Berlin",
            country="DE",
            capacity="business",
        ),
        currency="EUR",
        service_period=ServicePeriod(start=entry.service_start, end=entry.service_end),
        lines=[
            InvoiceLine(
                description="Beratung",
                quantity="1",
                unit="HUR",
                unit_net_cents=10001,
                discount_percent=discount,
                tax_category=category,
            )
        ],
    )
    totals = calculate(request, profile)
    sign = -1 if cancellation else 1
    entry = replace(
        entry,
        info=entry.info.model_copy(
            update={
                "net_cents": sign * totals.net_cents,
                "tax_cents": sign * totals.tax_cents,
                "gross_cents": sign * totals.gross_cents,
            }
        ),
        totals=totals,
        discount_rates=(discount,) if discount else (),
    )
    snapshot = IssuanceSnapshot(
        issuer=IssuerSnapshot(issuer_id=_ISSUER, version=1, profile=profile),
        request=request,
        totals=totals,
        issue_date=entry.info.issue_date,
        due_date=entry.info.issue_date,
        number=entry.info.number,
        original=OriginalReference(
            number="RE-2026-000009", issue_date=date(2026, 3, 31), reason="Falscher Auftrag"
        )
        if cancellation
        else None,
    )
    return ET.fromstring(build_xml(snapshot)), entry


@pytest.mark.parametrize(
    "field", ["Indicator", "BasisAmount", "ActualAmount", "CalculationPercent", "missing", "extra"]
)
def test_export_prueft_positionsrabatte_auch_bei_gleicher_summe(field: str) -> None:
    document, entry = _original(discount="12.50")
    check_export_values(document, entry)
    parent = document.find(".//{*}SpecifiedLineTradeSettlement")
    assert parent is not None
    allowance = parent.find("{*}SpecifiedTradeAllowanceCharge")
    assert allowance is not None
    if field == "missing":
        parent.remove(allowance)
    elif field == "extra":
        parent.append(allowance)
    else:
        element = allowance.find(".//{*}" + field)
        assert element is not None
        element.text = "true" if field == "Indicator" else "0.01"
    with pytest.raises(ValueError, match="Export values"):
        check_export_values(document, entry)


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


@pytest.mark.parametrize("category", ["standard", "small_business"])
@pytest.mark.parametrize("kind", ["invoice", "cancellation", "replacement"])
def test_exportwerte_stimmen_mit_original_ueberein(category: TaxCategory, kind: str) -> None:
    document, entry = _original(
        category=category, cancellation=kind == "cancellation", replacement=kind == "replacement"
    )
    check_export_values(document, entry)
    if kind == "replacement":
        # A replacement link is not encoded in the CII invoice.
        check_export_values(document, replace(entry, related_number="RE-2026-000008"))


@pytest.mark.parametrize("cancellation", [False, True])
def test_in_sich_stimmige_falsche_betraege_werden_abgewiesen(cancellation: bool) -> None:
    document, entry = _original(cancellation=cancellation)
    sign = -1 if cancellation else 1
    wrong = entry.info.model_copy(
        update={
            "net_cents": entry.info.net_cents + sign * 100,
            "tax_cents": entry.info.tax_cents + sign * 19,
            "gross_cents": entry.info.gross_cents + sign * 119,
        }
    )
    with pytest.raises(ValueError) as error:
        check_export_values(document, replace(entry, info=wrong))
    assert str(error.value) == "Export values do not match the original document"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("customer", "Andere Kanzlei"),
        ("service_start", date(2026, 3, 2)),
        ("service_end", date(2026, 3, 30)),
    ],
)
def test_abweichende_exportfelder_werden_abgewiesen(field: str, value: object) -> None:
    document, entry = _original()
    with pytest.raises(ValueError, match="^Export values do not match the original document$"):
        check_export_values(document, replace(entry, **{field: value}))


def test_referenzen_werden_mit_original_abgeglichen() -> None:
    document, entry = _original(cancellation=True)
    for wrong in (
        replace(entry, info=entry.info.model_copy(update={"reference": None})),
        replace(entry, related_number=None),
        replace(entry, related_number="RE-2026-000008"),
    ):
        with pytest.raises(ValueError, match="^Export values do not match the original document$"):
            check_export_values(document, wrong)


def test_fehlende_externe_referenz_und_falscher_stornobezug() -> None:
    document, entry = _original(reference=None)
    check_export_values(document, entry)
    settlement = document.find(".//{*}ApplicableHeaderTradeSettlement")
    assert settlement is not None
    namespace = settlement.tag.removesuffix("ApplicableHeaderTradeSettlement")
    reference = ET.SubElement(settlement, f"{namespace}InvoiceReferencedDocument")
    ET.SubElement(reference, f"{namespace}IssuerAssignedID").text = "RE-2026-000009"
    with pytest.raises(ValueError, match="^Export values do not match the original document$"):
        check_export_values(document, entry)

    document, entry = _original(cancellation=True)
    settlement = document.find(".//{*}ApplicableHeaderTradeSettlement")
    assert settlement is not None
    reference = settlement.find("{*}InvoiceReferencedDocument")
    assert reference is not None
    settlement.remove(reference)
    with pytest.raises(ValueError, match="^Export values do not match the original document$"):
        check_export_values(document, entry)
    settlement.extend((reference, reference))
    with pytest.raises(ValueError, match="^Export values do not match the original document$"):
        check_export_values(document, entry)


@pytest.mark.parametrize(
    "tag",
    [
        "LineTotalAmount",
        "TaxBasisTotalAmount",
        "TaxTotalAmount",
        "GrandTotalAmount",
        "DuePayableAmount",
        "BasisAmount",
        "CalculatedAmount",
        "RateApplicablePercent",
        "CategoryCode",
    ],
)
def test_abweichende_xml_betragsfelder_werden_abgewiesen(tag: str) -> None:
    document, entry = _original()
    group = (
        "SpecifiedTradeSettlementHeaderMonetarySummation"
        if tag
        in (
            "LineTotalAmount",
            "TaxBasisTotalAmount",
            "TaxTotalAmount",
            "GrandTotalAmount",
            "DuePayableAmount",
        )
        else "ApplicableTradeTax"
    )
    node = document.find(f".//{{*}}ApplicableHeaderTradeSettlement/{{*}}{group}/{{*}}{tag}")
    assert node is not None
    node.text = "ungueltig"
    with pytest.raises(ValueError, match="^Export values do not match the original document$"):
        check_export_values(document, entry)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "1e2", "", "100.001"])
def test_ungueltige_dezimalwerte_werden_abgewiesen(value: str) -> None:
    document, entry = _original()
    node = document.find(".//{*}GrandTotalAmount")
    assert node is not None
    node.text = value
    with pytest.raises(ValueError, match="^Export values do not match the original document$"):
        check_export_values(document, entry)


def test_fremdwaehrung_wird_abgewiesen() -> None:
    document, entry = _original()
    currency = document.find(".//{*}InvoiceCurrencyCode")
    assert currency is not None
    currency.text = "USD"
    with pytest.raises(ValueError):
        check_export_values(document, entry)


def test_fehlende_und_doppelte_xml_felder_werden_abgewiesen() -> None:
    document, entry = _original()
    customer = document.find(".//{*}BuyerTradeParty")
    assert customer is not None
    name = customer.find("{*}Name")
    assert name is not None
    customer.remove(name)
    with pytest.raises(ValueError):
        check_export_values(document, entry)
    customer.append(name)
    ET.SubElement(customer, name.tag).text = entry.customer
    with pytest.raises(ValueError):
        check_export_values(document, entry)


def test_kleinunternehmer_ohne_steuer_und_falsche_stornovorzeichen() -> None:
    document, entry = _original(category="small_business", cancellation=True)
    check_export_values(document, entry)
    wrong = entry.info.model_copy(update={"net_cents": -entry.info.net_cents})
    with pytest.raises(ValueError):
        check_export_values(document, replace(entry, info=wrong))


def test_changed_tax_rate_and_line_amounts_are_rejected() -> None:
    document, entry = _original()
    for changes in ({"tax_rate_percent": 16}, {"line_net_cents": (10002,)}):
        with pytest.raises(ValueError, match="Export values do not match"):
            check_export_values(
                document, replace(entry, totals=entry.totals.model_copy(update=changes))
            )


@pytest.mark.parametrize("part", ["group", "line", "tax", "rate", "type"])
def test_tax_structure_must_match_original(part: str) -> None:
    document, entry = _original()
    line = document.find(".//{*}IncludedSupplyChainTradeLineItem")
    header = document.find(".//{*}ApplicableHeaderTradeSettlement")
    assert line is not None and header is not None
    settlement = line.find("{*}SpecifiedLineTradeSettlement")
    assert settlement is not None
    if part == "group":
        node = header.find("{*}ApplicableTradeTax")
        assert node is not None
        header.append(node)
    elif part == "line":
        transaction = document.find("{*}SupplyChainTradeTransaction")
        assert transaction is not None
        transaction.append(line)
    elif part == "tax":
        node = settlement.find("{*}ApplicableTradeTax")
        assert node is not None
        settlement.append(node)
    else:
        tag = "RateApplicablePercent" if part == "rate" else "TypeCode"
        node = settlement.find(f"{{*}}ApplicableTradeTax/{{*}}{tag}")
        assert node is not None
        node.text = "7.8" if part == "rate" else "OTH"
    with pytest.raises(ValueError, match="Export values do not match"):
        check_export_values(document, entry)
