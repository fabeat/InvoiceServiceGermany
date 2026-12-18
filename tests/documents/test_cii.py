"""Tests for issued CII documents against the bundled local rules."""

from datetime import date
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest

from invoices.contracts import (
    Attachment,
    Customer,
    InvoiceLine,
    InvoiceRequest,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    OriginalReference,
    ServicePeriod,
    TaxCategory,
)
from invoices.documents.cii import build_xml
from invoices.documents.validation import check_xml
from invoices.domain import calculate

_NS = {
    "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
    "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
    "qdt": "urn:un:unece:uncefact:data:standard:QualifiedDataType:100",
}
_TRANSACTION = "rsm:SupplyChainTradeTransaction"
_SETTLEMENT = f"{_TRANSACTION}/ram:ApplicableHeaderTradeSettlement"


def _snapshot(category: TaxCategory, *, cancellation: bool, iban: str | None) -> IssuanceSnapshot:
    profile = Issuer(
        name="Beispiel & Partner GmbH",
        street="Musterweg 1",
        postal_code="20095",
        city="Hamburg",
        country="DE",
        tax_number="22/123/45678",
        tax_category=category,
        iban=iban,
    )
    request = InvoiceRequest(
        schema_version="1",
        external_reference="Auftrag <42>",
        customer=Customer(
            name="Musterfirma GmbH",
            street="Beispielweg 5",
            postal_code="10115",
            city="Berlin",
            country="DE",
            capacity="business",
        ),
        currency="EUR",
        service_period=ServicePeriod(start=date(2026, 11, 1), end=date(2026, 11, 30)),
        lines=[
            InvoiceLine(
                description="Entwicklung & Beratung",
                quantity="1.5",
                unit="HUR",
                unit_net_cents=101,
                tax_category=category,
            ),
            InvoiceLine(
                description="Dokumentation",
                quantity="0.5",
                unit="C62",
                unit_net_cents=97,
                tax_category=category,
            ),
        ],
    )
    return IssuanceSnapshot(
        issuer=IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=profile),
        request=request,
        totals=calculate(request, profile),
        issue_date=date(2026, 12, 17),
        due_date=date(2026, 12, 31),
        number="ST-2026-001" if cancellation else "RE-2026-001",
        original=OriginalReference(
            number="RE-2026-001", issue_date=date(2026, 12, 17), reason="Falscher Auftrag"
        )
        if cancellation
        else None,
    )


@pytest.mark.parametrize("category", ["standard", "small_business"])
@pytest.mark.parametrize("cancellation", [False, True])
def test_beleg_und_vollstorno_erfuellen_xsd_und_profil(
    category: TaxCategory, cancellation: bool
) -> None:
    checksum = 98 - int("0" * 18 + "131400") % 97
    iban = f"DE{checksum:02d}{'0' * 18}" if cancellation else None
    snapshot = _snapshot(category, cancellation=cancellation, iban=iban)
    xml = build_xml(snapshot)
    assert check_xml(xml) == []
    root = ET.fromstring(xml)

    def value(path: str) -> str | None:
        return root.findtext(path, namespaces=_NS)

    assert value("rsm:ExchangedDocument/ram:ID") == snapshot.number
    assert value("rsm:ExchangedDocument/ram:TypeCode") == ("381" if cancellation else "380")
    assert (
        value(f"{_TRANSACTION}/ram:ApplicableHeaderTradeAgreement/ram:BuyerReference")
        == "Auftrag <42>"
    )
    seller = f"{_TRANSACTION}/ram:ApplicableHeaderTradeAgreement/ram:SellerTradeParty"
    assert value(f"{seller}/ram:ID") == str(snapshot.issuer.issuer_id)
    assert value(f"{seller}/ram:Name") == "Beispiel & Partner GmbH"
    assert value(f"{seller}/ram:SpecifiedTaxRegistration/ram:ID") == "22/123/45678"
    items = root.findall(f"{_TRANSACTION}/ram:IncludedSupplyChainTradeLineItem", _NS)
    assert len(items) == 2
    assert [
        item.findtext("ram:SpecifiedTradeProduct/ram:Name", namespaces=_NS) for item in items
    ] == ["Entwicklung & Beratung", "Dokumentation"]
    assert [
        item.findtext(
            "ram:SpecifiedLineTradeSettlement/ram:SpecifiedTradeSettlementLineMonetarySummation/"
            "ram:LineTotalAmount",
            namespaces=_NS,
        )
        for item in items
    ] == ["1.52", "0.49"]
    assert value(f"{_SETTLEMENT}/ram:ApplicableTradeTax/ram:CategoryCode") == (
        "E" if category == "small_business" else "S"
    )
    assert value(f"{_SETTLEMENT}/ram:ApplicableTradeTax/ram:ExemptionReason") == (
        "Steuerbefreiung für Kleinunternehmer gemäß § 19 UStG."
        if category == "small_business"
        else None
    )
    assert (
        value(f"{_SETTLEMENT}/ram:BillingSpecifiedPeriod/ram:StartDateTime/udt:DateTimeString")
        == "20261101"
    )
    assert (
        value(f"{_SETTLEMENT}/ram:BillingSpecifiedPeriod/ram:EndDateTime/udt:DateTimeString")
        == "20261130"
    )
    assert value(
        f"{_SETTLEMENT}/ram:SpecifiedTradeSettlementHeaderMonetarySummation/ram:GrandTotalAmount"
    ) == ("2.01" if category == "small_business" else "2.39")
    if cancellation:
        assert (
            value("rsm:ExchangedDocument/ram:IncludedNote/ram:Content")
            == "Stornogrund: Falscher Auftrag"
        )
        assert (
            value(f"{_SETTLEMENT}/ram:InvoiceReferencedDocument/ram:IssuerAssignedID")
            == "RE-2026-001"
        )
        assert (
            value(
                f"{_SETTLEMENT}/ram:InvoiceReferencedDocument/ram:FormattedIssueDateTime/qdt:DateTimeString"
            )
            == "20261217"
        )
        assert (
            value(
                f"{_SETTLEMENT}/ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString"
            )
            is None
        )
        assert (
            value(
                f"{_SETTLEMENT}/ram:SpecifiedTradeSettlementPaymentMeans/"
                "ram:PayeePartyCreditorFinancialAccount/ram:IBANID"
            )
            == iban
        )
    else:
        assert value(f"{_SETTLEMENT}/ram:InvoiceReferencedDocument/ram:IssuerAssignedID") is None
        assert (
            value(
                f"{_SETTLEMENT}/ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString"
            )
            == "20261231"
        )


def test_abweichender_gesamtbetrag_wird_abgewiesen() -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    xml = build_xml(snapshot)
    corrupted = xml.replace(b">2.39</ram:GrandTotalAmount>", b">2.40</ram:GrandTotalAmount>")
    assert corrupted != xml
    assert check_xml(corrupted)


def test_positionsdetails_folgen_dem_namen_und_sind_optional() -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    first, second = snapshot.request.lines
    details = "Prüfung der Schnittstelle\nAbnahme & Übergabe"
    request = snapshot.request.model_copy(
        update={"lines": [first.model_copy(update={"details": details}), second]}
    )
    xml = build_xml(snapshot.model_copy(update={"request": request}))
    assert check_xml(xml) == []
    root = ET.fromstring(xml)
    products = root.findall(
        f"{_TRANSACTION}/ram:IncludedSupplyChainTradeLineItem/ram:SpecifiedTradeProduct", _NS
    )
    assert [element.tag.rsplit("}", 1)[-1] for element in products[0]] == ["Name", "Description"]
    assert products[0].findtext("ram:Description", namespaces=_NS) == details
    assert products[1].find("ram:Description", namespaces=_NS) is None


def test_halbe_cent_werden_auf_pos_und_steuergruppenebene_gerundet() -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    lines = [
        InvoiceLine(
            description="Kleine Leistung",
            quantity="0.5",
            unit="HUR",
            unit_net_cents=1,
            tax_category="standard",
        ),
        InvoiceLine(
            description="Weitere Leistung",
            quantity="1",
            unit="C62",
            unit_net_cents=49,
            tax_category="standard",
        ),
    ]
    request = snapshot.request.model_copy(update={"lines": lines, "external_reference": None})
    totals = calculate(request, snapshot.issuer.profile)
    assert totals.line_net_cents == (1, 49)
    assert (totals.net_cents, totals.tax_cents, totals.gross_cents) == (50, 10, 60)
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": totals, "due_date": snapshot.issue_date}
    )
    xml = build_xml(snapshot)
    assert check_xml(xml) == []
    root = ET.fromstring(xml)
    assert (
        root.findtext(
            f"{_SETTLEMENT}/ram:SpecifiedTradePaymentTerms/ram:Description", namespaces=_NS
        )
        == "Zahlbar sofort ohne Abzug."
    )
    assert (
        root.find(f"{_TRANSACTION}/ram:ApplicableHeaderTradeAgreement/ram:BuyerReference", _NS)
        is None
    )


@pytest.mark.parametrize("field", ["Name", "AttachmentBinaryObject"])
def test_one_field_per_document(field: str) -> None:
    data = _snapshot("standard", cancellation=False, iban=None)
    items = [
        Attachment(id=str(i), filename=f"Anlage{i}.pdf", description=f"Beleg {i}").with_content(
            b"%PDF-1.4"
        )
        for i in range(2)
    ]
    invoice = data.model_copy(
        update={"request": data.request.model_copy(update={"attachments": items})}
    )
    xml = build_xml(invoice)
    assert check_xml(xml) == []
    root = ET.fromstring(xml)
    docs = root.findall(".//{*}AdditionalReferencedDocument")
    tag = "{*}" + field
    second = docs[1].find(tag)
    assert second is not None
    docs[1].remove(second)
    docs[0].insert(3 if field == "Name" else 4, second)
    with pytest.raises(Exception, match="not valid against the official XML Schema Definition"):
        check_xml(ET.tostring(root, encoding="utf-8"))
