"""Tests for issued CII documents against the bundled local rules."""

from datetime import date
from io import BytesIO
from typing import Any
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from pypdf import PdfReader

import invoices.documents as documents
from invoices.contracts import (
    Attachment,
    Customer,
    InvoiceLine,
    InvoiceRequest,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    OriginalReference,
    Preview,
    ServicePeriod,
    TaxCategory,
    Template,
)
from invoices.document_check import _check_pdf
from invoices.documents import DocumentRenderError, assert_supported, render_invoice, render_preview
from invoices.documents.cii import build_xml
from invoices.documents.facturx_adapter import generate
from invoices.documents.units import display_quantity, quantity_unit_label
from invoices.documents.validation import (
    _header_blocks,
    _visible_lines,
    _visible_tax_identifiers,
    assemble,
    check_hybrid,
    check_xml,
    compact,
    embedded_xml,
)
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


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_tage_erscheinen_im_pdf_und_als_einheit_im_cii(template: str) -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    days = [
        ("Ganzer Tag", "1", "Tag"),
        ("Ganzer Tag mit Dezimalstelle", "1.0", "Tag"),
        ("Ganzer Tag mit vier Dezimalstellen", "1.0000", "Tag"),
        ("Halber Tag", "0.5", "Tage"),
        ("Kleinste Tagesmenge", "0.0001", "Tage"),
        ("Zwei Tage", "2", "Tage"),
        ("Tagesbruchteil", "1.0001", "Tage"),
        ("Grenzmenge", "999999.9999", "Tage"),
    ]
    lines = [
        InvoiceLine(
            description=name,
            quantity=quantity,
            unit="DAY",
            unit_net_cents=5000,
            tax_category="standard",
        )
        for name, quantity, _ in days
    ] + snapshot.request.lines
    request = snapshot.request.model_copy(
        update={"lines": lines, "template": Template.model_validate({"id": template})}
    )
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": calculate(request, snapshot.issuer.profile)}
    )
    xml = build_xml(snapshot)
    quantities = ET.fromstring(xml).findall(".//{*}BilledQuantity")
    assert [(node.text, node.get("unitCode")) for node in quantities] == [
        (quantity, "DAY") for _, quantity, _ in days
    ] + [("1.5", "HUR"), ("0.5", "C62")]
    pdf = assemble(render_invoice(snapshot), xml)
    assert embedded_xml(pdf) == xml
    visible = compact("".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages))
    for name, quantity, label in days:
        assert compact(f"{name}{quantity.replace('.', ',')} {label} 50,00 €") in visible
    assert compact("Entwicklung & Beratung1,5 Std.") in visible
    assert compact("Dokumentation0,5 Stk.") in visible


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("quantity", ["1", "1.0"])
@pytest.mark.parametrize("price", [10000, 999999999])
def test_pauschale_bleibt_im_cii_erhalten_und_erscheint_im_pdf(
    template: str, quantity: str, price: int
) -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    line = InvoiceLine(
        description="Pauschalberatung",
        quantity=quantity,
        unit="LS",
        unit_net_cents=price,
        tax_category="standard",
    )
    request = snapshot.request.model_copy(
        update={"lines": [line], "template": Template.model_validate({"id": template})}
    )
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": calculate(request, snapshot.issuer.profile)}
    )
    xml = build_xml(snapshot)
    billed = ET.fromstring(xml).find(".//{*}BilledQuantity")
    assert billed is not None and (billed.text, billed.get("unitCode")) == (quantity, "LS")
    pdf = assemble(render_invoice(snapshot), xml)
    assert embedded_xml(pdf) == xml
    amount = "100,00" if price == 10000 else "9.999.999,99"
    # Layout extraction preserves visual rows, including a wrapped quantity cell.
    layout = PdfReader(BytesIO(pdf)).pages[0].extract_text(extraction_mode="layout")
    row = next(line for line in layout.splitlines() if "Pauschalberatung" in line)
    assert row.split() == ["Pauschalberatung", "Pauschale", amount, "€", amount, "€"]


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_alte_pauschalenanzeige_wird_fuer_neue_belege_abgewiesen(
    template: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    line = InvoiceLine(
        description="Pauschalberatung",
        quantity="1",
        unit="LS",
        unit_net_cents=10000,
        tax_category="standard",
    )
    request = snapshot.request.model_copy(
        update={"lines": [line], "template": Template.model_validate({"id": template})}
    )
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": calculate(request, snapshot.issuer.profile)}
    )
    payload = documents._payload

    def legacy_payload(preview: Preview) -> dict[str, Any]:
        data = payload(preview)
        data["lines"][0]["quantity"] = "1 Pauschale"
        return data

    monkeypatch.setattr(documents, "_payload", legacy_payload)
    xml = build_xml(snapshot)
    pdf = generate(render_invoice(snapshot), xml)
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    assert "1 Pauschale" in " ".join(text.split())
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        check_hybrid(pdf, xml)
    # Previously issued PDFs remain readable by the archive integrity check.
    assert _check_pdf(pdf, preview=False) == xml


@pytest.mark.parametrize(
    "quantity", ["0", "0.00", "1.5", "2.01", "1000000", "-1", "02", "2\n", "NaN"]
)
def test_pauschale_mit_ungueltiger_menge_wird_im_abgleich_abgewiesen(quantity: str) -> None:
    with pytest.raises(ValueError, match="Invalid lump sum quantity"):
        quantity_unit_label("LS", quantity)


@pytest.mark.parametrize(
    ("unit", "quantity", "expected"),
    [
        ("LS", "1", "Pauschale"),
        ("LS", "1.0000", "Pauschale"),
        ("LS", "2.00", "2 Pauschalen"),
        ("LS", "999999", "999999 Pauschalen"),
        ("WEE", "1.00", "1,00 Woche"),
        ("WEE", "2", "2 Wochen"),
        ("MON", "1", "1 Monat"),
        ("MON", "0.5", "0,5 Monate"),
        ("ANN", "1", "1 Jahr"),
        ("ANN", "2", "2 Jahre"),
        ("KMT", "2.5", "2,5 km"),
        ("MIN", "2", "2 Min."),
    ],
)
def test_mengeneinheiten_werden_deutsch_angezeigt(unit: str, quantity: str, expected: str) -> None:
    assert display_quantity(unit, quantity) == expected
    assert quantity_unit_label(unit, quantity) == expected.rsplit(" ", 1)[-1]


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("quantity", ["0.25", "999999.9999"])
def test_menge_und_einheit_bleiben_zusammen_auch_ohne_pauschale(
    template: str, quantity: str
) -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    units = ["WEE", "MON", "ANN", "KMT", "MIN"]
    lines = [
        snapshot.request.lines[0].model_copy(
            update={"unit": unit, "description": unit, "quantity": quantity}
        )
        for unit in units
    ]
    request = snapshot.request.model_copy(
        update={"lines": lines, "template": Template.model_validate({"id": template})}
    )
    preview = Preview(
        issuer=snapshot.issuer,
        request=request,
        totals=calculate(request, snapshot.issuer.profile),
        issue_date=snapshot.issue_date,
        due_date=snapshot.due_date,
    )
    page = PdfReader(BytesIO(render_preview(preview))).pages[0]
    rows = page.extract_text(extraction_mode="layout").splitlines()
    for unit in units:
        row = next(row for row in rows if row.strip().startswith(unit))
        assert row.split()[1:3] == display_quantity(unit, quantity).split()


@pytest.mark.parametrize("other_unit", ["HUR", "C62"])
def test_hybridpruefung_erkennt_falsche_tagesseinheit(other_unit: str) -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    line = snapshot.request.lines[0]
    day_request = snapshot.request.model_copy(
        update={"lines": [line.model_copy(update={"unit": "DAY"})]}
    )
    other_request = day_request.model_copy(
        update={"lines": [line.model_copy(update={"unit": other_unit})]}
    )
    day_snapshot = snapshot.model_copy(
        update={"request": day_request, "totals": calculate(day_request, snapshot.issuer.profile)}
    )
    other_snapshot = day_snapshot.model_copy(update={"request": other_request})
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(other_snapshot), build_xml(day_snapshot))


def test_unbekannte_einheit_hat_keine_pdf_bezeichnung() -> None:
    with pytest.raises(ValueError, match="Unsupported invoice unit"):
        quantity_unit_label("KGM", "1")


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("kind", ["preview", "invoice", "cancellation"])
def test_einheiten_und_rabatte_in_vorschau_rechnung_und_storno(template: str, kind: str) -> None:
    snapshot = _snapshot("standard", cancellation=kind == "cancellation", iban=None)
    lines = [
        InvoiceLine(
            description="Pauschalberatung",
            quantity="2.00",
            unit="LS",
            unit_net_cents=10000,
            discount_percent="12.5",
            tax_category="standard",
        ),
        InvoiceLine(
            description="Rabatt · 3 % · −1,00 €",
            details="Rabatt · 12,5 % · −25,00 €",
            quantity="1",
            unit="WEE",
            unit_net_cents=10000,
            tax_category="standard",
            tax_rate="reduced",
        ),
    ] + [
        InvoiceLine(
            description=name,
            quantity=quantity,
            unit=unit,
            unit_net_cents=999999999 if unit == "LS" else 10000,
            discount_percent=percent,
            tax_category="standard",
        )
        for name, quantity, unit, percent in [
            ("Laufzeit", "2", "MON", None),
            ("Vertragsdauer", "1", "ANN", None),
            ("Fahrt", "2.5", "KMT", None),
            ("Wartezeit", "2", "MIN", None),
            ("Grenzpauschale", "999999", "LS", "0.01"),
        ]
    ]
    request = snapshot.request.model_copy(
        update={"lines": lines, "template": Template.model_validate({"id": template})}
    )
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": calculate(request, snapshot.issuer.profile)}
    )
    xml = build_xml(snapshot)
    assert check_xml(xml) == []
    root = ET.fromstring(xml)
    items = root.findall(".//{*}IncludedSupplyChainTradeLineItem")
    assert [item.findtext(".//{*}BilledQuantity") for item in items] == [
        "2.00",
        "1",
        "2",
        "1",
        "2.5",
        "2",
        "999999",
    ]
    assert [item.findtext(".//{*}NetPriceProductTradePrice/{*}ChargeAmount") for item in items] == [
        "100.00",
        "100.00",
        "100.00",
        "100.00",
        "100.00",
        "100.00",
        "9999999.99",
    ]
    allowances = [item.find(".//{*}SpecifiedTradeAllowanceCharge") for item in items]
    assert [index for index, value in enumerate(allowances) if value is not None] == [0, 6]
    first = allowances[0]
    assert first is not None
    assert first.findtext("{*}ChargeIndicator/{*}Indicator") == "false"
    assert first.findtext("{*}CalculationPercent") == "12.5"
    assert first.findtext("{*}BasisAmount") == "200.00"
    assert first.findtext("{*}ActualAmount") == "25.00"
    assert first.findtext("{*}Reason") == "Rabatt"
    if kind == "preview":
        source = render_preview(snapshot)
    else:
        source = render_invoice(snapshot)
        assert embedded_xml(assemble(source, xml)) == xml
    reader = PdfReader(BytesIO(source))
    visible = compact("".join(page.extract_text() for page in reader.pages))
    for label in (
        "2 Pauschalen",
        "1 Woche",
        "2 Monate",
        "1 Jahr",
        "2,5 km",
        "2 Min.",
        "999999 Pauschalen",
        "Rabatt · 12,5 % · −25,00 €",
    ):
        assert compact(label) in visible
    layout = "".join(page.extract_text(extraction_mode="layout") for page in reader.pages)
    assert any("2 Pauschalen" in row for row in layout.splitlines())
    assert any("999999 Pauschalen" in row for row in layout.splitlines())


@pytest.mark.parametrize("change", ["missing", "percent", "amount"])
def test_hybridpruefung_erkennt_abweichenden_positionsrabatt(
    change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    line = snapshot.request.lines[0].model_copy(update={"discount_percent": "10"})
    request = snapshot.request.model_copy(update={"lines": [line]})
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": calculate(request, snapshot.issuer.profile)}
    )
    xml = build_xml(snapshot)
    assert check_xml(xml) == []
    payload = documents._payload

    def altered_payload(preview: Preview) -> dict[str, Any]:
        data = payload(preview)
        if change == "missing":
            data["lines"][0]["discount"] = None
        elif change == "percent":
            data["lines"][0]["discount"] = "Rabatt · 11 % · −0,15 €"
        else:
            data["lines"][0]["discount"] = "Rabatt · 10 % · −0,16 €"
        return data

    monkeypatch.setattr(documents, "_payload", altered_payload)
    pdf = generate(render_invoice(snapshot), xml)
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        check_hybrid(pdf, xml)


@pytest.mark.parametrize("change", ["basis", "indicator", "reason", "duplicate"])
def test_hybridpruefung_verwirft_ungueltige_rabattstruktur(change: str) -> None:
    snapshot = _snapshot("standard", cancellation=False, iban=None)
    line = snapshot.request.lines[0].model_copy(update={"discount_percent": "10"})
    request = snapshot.request.model_copy(update={"lines": [line]})
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": calculate(request, snapshot.issuer.profile)}
    )
    root = ET.fromstring(build_xml(snapshot))
    allowance = root.find(".//{*}SpecifiedTradeAllowanceCharge")
    assert allowance is not None
    if change == "duplicate":
        settlement = root.find(".//{*}SpecifiedLineTradeSettlement")
        assert settlement is not None
        settlement.append(allowance)
    else:
        path, value = {
            "basis": ("{*}BasisAmount", "1.53"),
            "indicator": ("{*}ChargeIndicator/{*}Indicator", "true"),
            "reason": ("{*}Reason", "Zuschlag"),
        }[change]
        node = allowance.find(path)
        assert node is not None
        node.text = value
    with pytest.raises(ValueError, match="Invalid line allowance"):
        _visible_lines(root)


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


def _with_identifiers(
    snapshot: IssuanceSnapshot, template: str, tax_number: str | None, vat_id: str | None
) -> IssuanceSnapshot:
    profile = snapshot.issuer.profile.model_copy(
        update={"tax_number": tax_number, "vat_id": vat_id}
    )
    request = snapshot.request.model_copy(
        update={"template": Template.model_validate({"id": template})}
    )
    return snapshot.model_copy(
        update={
            "issuer": snapshot.issuer.model_copy(update={"profile": profile}),
            "request": request,
        }
    )


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("category", ["standard", "small_business"])
@pytest.mark.parametrize(
    ("tax_number", "vat_id"),
    [("22/123/45678", None), (None, "DE123456788"), ("22/123/45678", "DE123456788")],
)
def test_steuerkennungen_stimmen_in_pdf_und_validiertem_cii_ueberein(
    template: str, category: TaxCategory, tax_number: str | None, vat_id: str | None
) -> None:
    snapshot = _with_identifiers(
        _snapshot(category, cancellation=False, iban=None), template, tax_number, vat_id
    )
    xml = build_xml(snapshot)
    root = ET.fromstring(xml)
    registrations = root.findall(
        f"{_TRANSACTION}/ram:ApplicableHeaderTradeAgreement/ram:SellerTradeParty/"
        "ram:SpecifiedTaxRegistration/ram:ID",
        _NS,
    )
    assert [(node.get("schemeID"), node.text) for node in registrations] == [
        (scheme, value) for scheme, value in (("FC", tax_number), ("VA", vat_id)) if value
    ]
    pdf = assemble(render_invoice(snapshot), xml)
    assert embedded_xml(pdf) == xml
    text = " ".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    for label, value in (("Steuernummer", tax_number), ("USt-IdNr.", vat_id)):
        if value:
            assert f"{label} · {value}" in text
        else:
            assert label not in text


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize(
    ("tax_number", "vat_id"),
    [("22/123/45678", None), (None, "DE123456788"), ("22/123/45678", "DE123456788")],
)
def test_steuerkennungsfoermige_namen_und_strassen_sind_adressdaten(
    template: str, tax_number: str | None, vat_id: str | None
) -> None:
    snapshot = _with_identifiers(
        _snapshot("standard", cancellation=False, iban=None), template, tax_number, vat_id
    )
    profile = snapshot.issuer.profile.model_copy(
        update={"name": "Steuernummer · 22/123/45678", "street": "USt-IdNr. · DE123456788"}
    )
    customer = snapshot.request.customer.model_copy(
        update={"name": "USt-IdNr. · DE123456788", "street": "Steuernummer · 22/123/45678"}
    )
    snapshot = snapshot.model_copy(
        update={
            "issuer": snapshot.issuer.model_copy(update={"profile": profile}),
            "request": snapshot.request.model_copy(update={"customer": customer}),
        }
    )
    xml = build_xml(snapshot)
    assert check_xml(xml) == []
    assert embedded_xml(assemble(render_invoice(snapshot), xml)) == xml


def test_unvollstaendige_adresse_reicht_nicht_zum_ausblenden_einer_steuerzeile() -> None:
    document = ET.fromstring(
        "<CrossIndustryInvoice><SupplyChainTradeTransaction><ApplicableHeaderTradeAgreement>"
        "<BuyerTradeParty><Name>Steuernummer · 22/123/45678</Name></BuyerTradeParty>"
        "</ApplicableHeaderTradeAgreement></SupplyChainTradeTransaction></CrossIndustryInvoice>"
    )
    assert _header_blocks("Steuernummer·22/123/45678", document) == []


@pytest.mark.parametrize("cancellation", [False, True])
def test_ausstellername_wiederholt_das_gesamte_freitextfeld(cancellation: bool) -> None:
    snapshot = _with_identifiers(
        _snapshot("standard", cancellation=cancellation, iban=None), "modern", "22/123/45678", None
    )
    text = "Wort " * (4 if cancellation else 5) + "Steuernummer · 22/123/45678"
    if snapshot.original:
        label = "Stornogrund"
        original = snapshot.original.model_copy(update={"reason": text})
        snapshot = snapshot.model_copy(update={"original": original})
    else:
        label = "Referenz"
        request = snapshot.request.model_copy(update={"external_reference": text})
        snapshot = snapshot.model_copy(update={"request": request})
    profile = snapshot.issuer.profile.model_copy(update={"name": f"{label} · {text}"})
    issuer = snapshot.issuer.model_copy(update={"profile": profile})
    snapshot = snapshot.model_copy(update={"issuer": issuer})
    xml = build_xml(snapshot)
    assert embedded_xml(assemble(render_invoice(snapshot), xml)) == xml


@pytest.mark.parametrize(
    ("template", "reference_words", "reason_words"),
    [("classic", 15, 14), ("modern", 5, 4), ("minimal", 9, 6), ("plain", 11, 8)],
)
@pytest.mark.parametrize("cancellation", [False, True])
def test_umgebrochene_referenz_und_stornogrund_sind_keine_steuerzeilen(
    template: str, reference_words: int, reason_words: int, cancellation: bool
) -> None:
    snapshot = _with_identifiers(
        _snapshot("standard", cancellation=cancellation, iban=None), template, "22/123/45678", None
    )
    label = "Steuernummer · 22/123/45678"
    if snapshot.original:
        original = snapshot.original.model_copy(update={"reason": "Wort " * reason_words + label})
        snapshot = snapshot.model_copy(update={"original": original})
    else:
        request = snapshot.request.model_copy(
            update={"external_reference": "Wort " * reference_words + label}
        )
        snapshot = snapshot.model_copy(update={"request": request})

    pdf = render_invoice(snapshot)
    lines = PdfReader(BytesIO(pdf)).pages[0].extract_text().splitlines()
    assert sum(line.strip().startswith("Steuernummer ·") for line in lines) == 2
    xml = build_xml(snapshot)
    assert embedded_xml(assemble(pdf, xml)) == xml
    # Without a matching XML field the continuation must still count as an extra tax line.
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(pdf, xml.replace(b"Wort ", b"Text ", 1))


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("category", ["standard", "small_business"])
def test_gruendung_ohne_steuerkennung_bleibt_vorschau(template: str, category: TaxCategory) -> None:
    snapshot = _with_identifiers(
        _snapshot(category, cancellation=False, iban=None), template, None, None
    )
    preview = Preview.model_validate(snapshot.model_dump(exclude={"number", "original"}))
    pdf = render_preview(preview)
    reader = PdfReader(BytesIO(pdf))
    text = " ".join(page.extract_text() for page in reader.pages)
    assert "ENTWURF" in text
    assert "Steuerangaben fehlen · Entwurf" in text
    assert "Steuernummer" not in text and "USt-IdNr." not in text
    assert not reader.attachments
    for render in (assert_supported, render_invoice, render_preview):
        with pytest.raises(DocumentRenderError, match="no tax identifier"):
            render(snapshot)
    with pytest.raises(ValueError, match="no tax identifier"):
        build_xml(snapshot)


def test_hybridpruefung_erkennt_abweichende_umsatzsteuer_id() -> None:
    snapshot = _with_identifiers(
        _snapshot("standard", cancellation=False, iban=None), "classic", None, "DE123456788"
    )
    changed = _with_identifiers(snapshot, "classic", None, "DE987654321")
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(snapshot), build_xml(changed))


@pytest.mark.parametrize("fehler", ["fehlt", "doppelt", "unbekannt", "ohne_schema", "leer"])
def test_ungueltige_steuerregistrierungen_werden_abgewiesen(fehler: str) -> None:
    root = ET.fromstring(build_xml(_snapshot("standard", cancellation=False, iban=None)))
    seller = root.find(".//{*}SellerTradeParty")
    assert seller is not None
    registration = seller.find("{*}SpecifiedTaxRegistration")
    assert registration is not None
    identifier = registration.find("{*}ID")
    assert identifier is not None
    if fehler == "fehlt":
        seller.remove(registration)
    elif fehler == "doppelt":
        seller.append(ET.fromstring(ET.tostring(registration)))
    elif fehler == "unbekannt":
        identifier.set("schemeID", "XX")
    elif fehler == "ohne_schema":
        del identifier.attrib["schemeID"]
    else:
        identifier.text = None
    with pytest.raises(ValueError, match="seller tax registration"):
        _visible_tax_identifiers(root)
