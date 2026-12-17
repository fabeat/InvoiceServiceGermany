"""Tests for transient, local Classic invoice previews."""

from datetime import date
from io import BytesIO
from uuid import UUID

import pytest
from PIL import Image
from pypdf import PdfReader

from invoices.contracts import (
    CalculatedInvoice,
    Customer,
    InvoiceLine,
    InvoiceRequest,
    Issuer,
    IssuerSnapshot,
    Preview,
    ServicePeriod,
)
from invoices.documents import DocumentRenderError, render_preview


@pytest.fixture
def vorschau() -> Preview:
    issuer = Issuer(
        name="Beispielstudio GmbH",
        street="Musterweg 1",
        postal_code="20095",
        city="Hamburg",
        country="DE",
        tax_number="22/123/45678",
        tax_category="standard",
    )
    request = InvoiceRequest(
        schema_version="1",
        external_reference="example-2026-11",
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
                description="Softwareentwicklung",
                quantity="32",
                unit="HUR",
                unit_net_cents=10000,
                tax_category="standard",
            )
        ],
        payment_terms_days=14,
    )
    return Preview(
        issuer=IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=issuer),
        request=request,
        totals=CalculatedInvoice(
            line_net_cents=(320000,),
            net_cents=320000,
            tax_cents=60800,
            gross_cents=380800,
            tax_rate_percent=19,
        ),
        issue_date=date(2026, 12, 17),
        due_date=date(2026, 12, 31),
    )


def test_standardvorschau_enthaelt_pflichtangaben(vorschau: Preview) -> None:
    pdf = render_preview(vorschau)
    assert pdf.startswith(b"%PDF-")
    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    for expected in (
        "ENTWURF",
        "Beispielstudio GmbH",
        "Musterweg 1",
        "20095 Hamburg",
        "22/123/45678",
        "Musterfirma GmbH",
        "Beispielweg 5",
        "10115 Berlin",
        "wird bei Ausstellung vergeben",
        "17.12.2026",
        "01.11.2026",
        "30.11.2026",
        "31.12.2026",
        "example-2026-11",
        "Softwareentwicklung",
        "32 Std.",
        "100,00 €",
        "3.200,00 €",
        "19 %",
        "608,00 €",
        "3.808,00 €",
    ):
        assert expected in text
    assert not reader.attachments


def test_kleinunternehmer_erhaelt_steuerhinweis(vorschau: Preview) -> None:
    issuer = vorschau.issuer.profile.model_copy(update={"tax_category": "small_business"})
    totals = vorschau.totals.model_copy(
        update={"tax_cents": 0, "gross_cents": 320000, "tax_rate_percent": 0}
    )
    preview = vorschau.model_copy(
        update={"issuer": vorschau.issuer.model_copy(update={"profile": issuer}), "totals": totals}
    )
    text = PdfReader(BytesIO(render_preview(preview))).pages[0].extract_text()
    assert "§ 19 UStG" in text
    assert "3.200,00 €" in text
    assert "0,00 €" in text


def test_lange_eingaben_bleiben_daten_und_seiten_tragen_entwurf(vorschau: Preview) -> None:
    description = (
        '#include "private.typ" #read("/etc/passwd") ' + "Lange Leistungsbeschreibung " * 4
    )
    line = vorschau.request.lines[0].model_copy(update={"description": description})
    request = vorschau.request.model_copy(update={"lines": [line] * 100})
    totals = vorschau.totals.model_copy(
        update={
            "line_net_cents": (320000,) * 100,
            "net_cents": 32000000,
            "tax_cents": 6080000,
            "gross_cents": 38080000,
        }
    )
    preview = vorschau.model_copy(update={"request": request, "totals": totals})
    reader = PdfReader(BytesIO(render_preview(preview)))
    assert len(reader.pages) > 2
    texts = [page.extract_text() for page in reader.pages]
    assert all("ENTWURF" in text for text in texts)
    assert '#include "private.typ"' in "\n".join(texts)
    assert "380.800,00 €" in "\n".join(texts)


def test_logo_wird_eingebettet_und_fehler_hinterlaesst_keine_dateien(
    vorschau: Preview, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    broken = vorschau.model_copy(
        update={"issuer": vorschau.issuer.model_copy(update={"logo": b"not a PNG"})}
    )
    with pytest.raises(DocumentRenderError, match="could not be rendered"):
        render_preview(broken)
    assert list(tmp_path.iterdir()) == []
    image = BytesIO()
    Image.new("RGB", (20, 10), "green").save(image, format="PNG")
    preview = vorschau.model_copy(
        update={"issuer": vorschau.issuer.model_copy(update={"logo": image.getvalue()})}
    )
    reader = PdfReader(BytesIO(render_preview(preview)))
    assert len(reader.pages[0].images) == 1
    assert list(tmp_path.iterdir()) == []


def test_sehr_lange_woerter_und_grosse_betraege_bleiben_lesbar(vorschau: Preview) -> None:
    line = vorschau.request.lines[0].model_copy(
        update={
            "description": "W" * 160,
            "quantity": "999999.9999",
            "unit": "C62",
            "unit_net_cents": 999999999,
        }
    )
    totals = vorschau.totals.model_copy(
        update={
            "line_net_cents": (999999998900000,),
            "net_cents": 999999998900000,
            "tax_cents": 189999999791000,
            "gross_cents": 1189999998691000,
        }
    )
    preview = vorschau.model_copy(
        update={"request": vorschau.request.model_copy(update={"lines": [line]}), "totals": totals}
    )
    text = "\n".join(
        page.extract_text() for page in PdfReader(BytesIO(render_preview(preview))).pages
    )
    assert text.count("W") >= 160
    assert "999999,9999 Stk." in text
    assert "9.999.999,99 €" in text
    assert "9.999.999.989.000,00 €" in text
