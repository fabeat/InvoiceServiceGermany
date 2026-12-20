"""Tests for tax rates in visible and electronic invoices."""

from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from pypdf import PdfReader

from invoices import documents
from invoices.contracts import (
    InvoiceRequest,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    OriginalReference,
    Preview,
    Template,
)
from invoices.documents.cii import build_xml
from invoices.documents.validation import assemble, compact, embedded_xml
from invoices.domain import calculate


@pytest.fixture
def mischbeleg() -> Preview:
    example = Path(__file__).resolve().parents[2] / "examples/invoice-mixed.json"
    request = InvoiceRequest.model_validate_json(example.read_text())
    issuer = Issuer(
        name="Beispielstudio GmbH",
        street="Musterweg 1",
        postal_code="20095",
        city="Hamburg",
        country="DE",
        tax_number="22/123/45678",
        tax_category="standard",
    )
    return Preview(
        issuer=IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=issuer),
        request=request,
        totals=calculate(request, issuer),
        issue_date=date(2026, 12, 17),
        due_date=date(2026, 12, 31),
    )


@pytest.mark.parametrize("design", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("art", ["vorschau", "rechnung", "storno"])
def test_mischbeleg_zeigt_und_uebertraegt_alle_steuersaetze(
    mischbeleg: Preview, design: str, art: str
) -> None:
    request = mischbeleg.request.model_copy(
        update={"template": Template.model_validate({"id": design})}
    )
    # A repeated rate must be merged into the first group.
    request = request.model_copy(update={"lines": [*request.lines, request.lines[0]]})
    preview = mischbeleg.model_copy(
        update={"request": request, "totals": calculate(request, mischbeleg.issuer.profile)}
    )
    assert preview.totals.rates == ("19", "5.5", "7.8", "19")
    assert [(g.rate_percent, g.net_cents, g.tax_cents) for g in preview.totals.groups] == [
        ("19", 200000, 38000),
        ("5.5", 20000, 1100),
        ("7.8", 50000, 3900),
    ]
    if art == "vorschau":
        pdf = documents.render_preview(preview)
    else:
        snapshot = IssuanceSnapshot(
            **preview.model_dump(),
            number="ST-2026-002" if art == "storno" else "RE-2026-001",
            original=OriginalReference(
                number="RE-2026-001", issue_date=date(2026, 12, 16), reason="Auftrag aufgehoben"
            )
            if art == "storno"
            else None,
        )
        xml = build_xml(snapshot)
        root = ET.fromstring(xml)
        assert root.findtext(".//{*}ExchangedDocument/{*}TypeCode") == (
            "381" if art == "storno" else "380"
        )
        lines = root.findall(".//{*}IncludedSupplyChainTradeLineItem")
        assert [line.findtext(".//{*}RateApplicablePercent") for line in lines] == [
            "19",
            "5.5",
            "7.8",
            "19",
        ]
        groups = root.findall(".//{*}ApplicableHeaderTradeSettlement/{*}ApplicableTradeTax")
        assert [
            tuple(
                group.findtext(f"{{*}}{field}")
                for field in (
                    "RateApplicablePercent",
                    "BasisAmount",
                    "CalculatedAmount",
                    "CategoryCode",
                )
            )
            for group in groups
        ] == [
            ("19", "2000.00", "380.00", "S"),
            ("5.5", "200.00", "11.00", "S"),
            ("7.8", "500.00", "39.00", "S"),
        ]
        pdf = assemble(documents.render_invoice(snapshot), xml)
        assert embedded_xml(pdf) == xml
    text = compact("".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages))
    for rate in ("19", "5,5", "7,8"):
        assert compact(f"USt. {rate} %") in text
        assert compact(f"Bemessungsgrundlage {rate} %") in text
        assert compact(f"Umsatzsteuer {rate} %") in text
    assert "Stornorechnung" in text if art == "storno" else "Stornorechnung" not in text


@pytest.mark.parametrize("design", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("kleinunternehmer", [False, True])
def test_einheitliche_gebrochene_saetze_und_kleinunternehmer(
    mischbeleg: Preview, design: str, kleinunternehmer: bool
) -> None:
    issuer = mischbeleg.issuer.profile.model_copy(
        update={"tax_category": "small_business" if kleinunternehmer else "standard"}
    )
    line = mischbeleg.request.lines[0].model_copy(
        update={
            "tax_category": issuer.tax_category,
            "tax_rate": None if kleinunternehmer else "7.8",
        }
    )
    request = mischbeleg.request.model_copy(
        update={"lines": [line], "template": Template.model_validate({"id": design})}
    )
    preview = mischbeleg.model_copy(
        update={
            "issuer": mischbeleg.issuer.model_copy(update={"profile": issuer}),
            "request": request,
            "totals": calculate(request, issuer),
        }
    )
    snapshot = IssuanceSnapshot(**preview.model_dump(), number="RE-2026-001")
    xml = build_xml(snapshot)
    pdf = assemble(documents.render_invoice(snapshot), xml)
    text = compact("".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages))
    assert compact("Umsatzsteuer 0 %" if kleinunternehmer else "Umsatzsteuer 7,8 %") in text
    assert ("§19UStG" in text) == kleinunternehmer
    assert b">E</ram:CategoryCode>" in xml if kleinunternehmer else b">S</ram:CategoryCode>" in xml


def test_hybridpruefung_erkennt_falschen_satz_und_falsche_bemessungsgrundlage(
    mischbeleg: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = IssuanceSnapshot(**mischbeleg.model_dump(), number="RE-2026-001")
    xml = build_xml(snapshot)
    original_payload = documents._payload
    for section, key, wrong in (("lines", "rate", "8"), ("groups", "net", "9,99 €")):
        altered = original_payload(snapshot)
        altered[section][1][key] = wrong
        monkeypatch.setattr(documents, "_payload", lambda _, data=altered: data)
        with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
            assemble(documents.render_invoice(snapshot), xml)


def test_kleine_werte_werden_je_steuergruppe_gerundet_und_ausgegeben(mischbeleg: Preview) -> None:
    line = mischbeleg.request.lines[0]
    lines = [
        line.model_copy(update={"unit_net_cents": 5, "tax_rate": "10"}),
        line.model_copy(update={"unit_net_cents": 3, "tax_rate": "7.8"}),
    ]
    request = mischbeleg.request.model_copy(update={"lines": lines})
    totals = calculate(request, mischbeleg.issuer.profile)
    assert [(g.net_cents, g.tax_cents) for g in totals.groups] == [(5, 1), (3, 0)]
    snapshot = IssuanceSnapshot(
        **mischbeleg.model_copy(update={"request": request, "totals": totals}).model_dump(),
        number="RE-2026-001",
    )
    xml = build_xml(snapshot)
    pdf = assemble(documents.render_invoice(snapshot), xml)
    text = compact("".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages))
    assert compact("Umsatzsteuer 10 % · 0,01 €") in text
    assert compact("Umsatzsteuer 7,8 % · 0,00 €") in text


@pytest.mark.parametrize("design", ["classic", "modern", "minimal", "plain"])
def test_viele_steuergruppen_werden_ueber_mehrere_seiten_verteilt(
    mischbeleg: Preview, design: str
) -> None:
    line = mischbeleg.request.lines[0]
    lines = [
        line.model_copy(update={"description": f"Leistung {index}", "tax_rate": f"1.{index:02d}"})
        for index in range(1, 100)
    ]
    request = mischbeleg.request.model_copy(
        update={"lines": lines, "template": Template.model_validate({"id": design})}
    )
    preview = mischbeleg.model_copy(
        update={"request": request, "totals": calculate(request, mischbeleg.issuer.profile)}
    )
    snapshot = IssuanceSnapshot(**preview.model_dump(), number="RE-2026-001")
    xml = build_xml(snapshot)
    pdf = assemble(documents.render_invoice(snapshot), xml)
    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) > 3
    text = compact("".join(page.extract_text() for page in reader.pages))
    assert compact("Bemessungsgrundlage 1,01 %") in text
    assert compact("Umsatzsteuer 1,99 %") in text
