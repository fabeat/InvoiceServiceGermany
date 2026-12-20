"""Tests for local invoice rendering and protected fields."""

from datetime import date
from io import BytesIO
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import pytest
import typst
from PIL import Image
from pydantic import ValidationError
from pypdf import PdfReader
from pypdf.generic import ContentStream, DictionaryObject, StreamObject

from invoices.contracts import (
    CalculatedInvoice,
    Customer,
    InvoiceLine,
    InvoiceRequest,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    OriginalReference,
    Preview,
    ServicePeriod,
    Template,
)
from invoices.documents import (
    DocumentRenderError,
    UnsupportedGlyph,
    assert_supported,
    render_invoice,
    render_preview,
    template_hash,
    validation,
)
from invoices.documents.cii import build_xml
from invoices.documents.validation import assemble, compact, embedded_xml
from invoices.domain import calculate


@pytest.fixture(params=["classic", "modern", "minimal", "plain"])
def vorschau(request: pytest.FixtureRequest) -> Preview:
    issuer = Issuer(
        name="Beispielstudio GmbH",
        street="Musterweg 1",
        postal_code="20095",
        city="Hamburg",
        country="DE",
        tax_number="22/123/45678",
        tax_category="standard",
    )
    invoice_request = InvoiceRequest(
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
        template=Template(id=request.param),
    )
    return Preview(
        issuer=IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=issuer),
        request=invoice_request,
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
    text = " ".join(reader.pages[0].extract_text().split())
    assert text.endswith("Seite 1 von 1")
    for expected in (
        "ENTWURF",
        "Beispielstudio GmbH",
        "Musterweg 1",
        "20095 Hamburg",
        "22/123/45678",
        "Musterfirma GmbH",
        "Beispielweg 5",
        "10115 Berlin",
        "Rechnungsnummer · VORSCHAU",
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


def test_ausgestellte_rechnung_traegt_nummer_und_pdfa_kennung(vorschau: Preview) -> None:
    snapshot = IssuanceSnapshot(**vorschau.model_dump(), number="RE-2026-001")
    reader = PdfReader(BytesIO(render_invoice(snapshot)))
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "ENTWURF" not in text
    assert "Rechnungsvorschau" not in text
    assert "VORSCHAU" not in text
    assert "Rechnungsnummer · RE-2026-001" in text
    assert "17.12.2026" in text
    assert "Zahlbar bis 31.12.2026" in text
    assert "3.808,00 €" in text
    root = cast(DictionaryObject, reader.trailer["/Root"])
    metadata = cast(StreamObject, root["/Metadata"]).get_data()
    assert b"<pdfaid:part>3</pdfaid:part>" in metadata
    assert b"<pdfaid:conformance>B</pdfaid:conformance>" in metadata
    assert root["/OutputIntents"]


def test_stornorechnung_zeigt_positive_betraege_mit_mindernder_wirkung(vorschau: Preview) -> None:
    issuer = vorschau.issuer.profile.model_copy(update={"iban": "DE36000000000000000000"})
    snapshot = IssuanceSnapshot(
        **vorschau.model_copy(
            update={"issuer": vorschau.issuer.model_copy(update={"profile": issuer})}
        ).model_dump(),
        number="ST-2026-002",
        original=OriginalReference(
            number="RE-2026-001", issue_date=date(2026, 12, 16), reason="Falscher Leistungszeitraum"
        ),
    )
    text = " ".join(
        " ".join(page.extract_text().split())
        for page in PdfReader(BytesIO(render_invoice(snapshot))).pages
    )
    for expected in (
        "Stornorechnung",
        "Rechnungsnummer · ST-2026-002",
        "Stornorechnung (381)",
        "RE-2026-001 vom 16.12.2026",
        "Falscher Leistungszeitraum",
        "3.808,00 €",
        "vermindern die Forderung",
        "keine Zahlung",
    ):
        assert expected in text
    for absent in ("ENTWURF", "VORSCHAU", "Zahlbar bis", "31.12.2026", "IBAN"):
        assert absent not in text


@pytest.mark.parametrize("vorschau", ["modern"], indirect=True)
@pytest.mark.parametrize("storno", [False, True])
def test_lange_rechnungsnummern_bleiben_in_der_modernen_vorlage_ganz(
    vorschau: Preview, storno: bool
) -> None:
    nummer = "WWW-WWW-WWWW-2026-000001"
    original = (
        OriginalReference(
            number="WWW-WWW-WWWW-2026-000002",
            issue_date=date(2026, 12, 16),
            reason="Falsche Zuordnung",
        )
        if storno
        else None
    )
    snapshot = IssuanceSnapshot(**vorschau.model_dump(), number=nummer, original=original)
    reader = PdfReader(BytesIO(render_invoice(snapshot)))
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert nummer in text
    if original:
        assert original.number in text


def test_nicht_darstellbare_zeichen_werden_vor_ausstellung_abgewiesen(vorschau: Preview) -> None:
    issuer = vorschau.issuer.profile.model_copy(update={"name": "李明 GmbH"})
    preview = vorschau.model_copy(
        update={"issuer": vorschau.issuer.model_copy(update={"profile": issuer})}
    )
    snapshot = IssuanceSnapshot(**preview.model_dump(), number="RE-2026-001")
    for render in (assert_supported, render_preview, render_invoice):
        with pytest.raises(UnsupportedGlyph) as error:
            render(snapshot)
        assert "李" not in str(error.value)
    with pytest.raises(UnsupportedGlyph):
        render_preview(preview)
    assert assert_supported(vorschau) is None


def test_stornogrund_wird_ebenfalls_auf_zeichen_geprueft(vorschau: Preview) -> None:
    snapshot = IssuanceSnapshot(
        **vorschau.model_dump(),
        number="ST-2026-002",
        original=OriginalReference(
            number="RE-2026-001", issue_date=date(2026, 12, 16), reason="理由"
        ),
    )
    with pytest.raises(UnsupportedGlyph):
        assert_supported(snapshot)
    with pytest.raises(UnsupportedGlyph):
        render_invoice(snapshot)


@pytest.mark.parametrize(
    "zeichen",
    ["שָׁלוֹם", "مرحبا", "١٢٣", "\u200e", "\u200f", "\u061c", "\u202e", "\u2067", "\u206a"],
)
@pytest.mark.parametrize(
    "feld", ["aussteller", "kunde", "leistung", "details", "referenz", "stornogrund"]
)
def test_bidirektionaler_text_wird_vor_dem_rendern_abgewiesen(
    vorschau: Preview, zeichen: str, feld: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    preview = vorschau
    if feld == "aussteller":
        profile = preview.issuer.profile.model_copy(update={"name": zeichen})
        preview = preview.model_copy(
            update={"issuer": preview.issuer.model_copy(update={"profile": profile})}
        )
    elif feld == "kunde":
        customer = preview.request.customer.model_copy(update={"name": zeichen})
        preview = preview.model_copy(
            update={"request": preview.request.model_copy(update={"customer": customer})}
        )
    elif feld == "leistung":
        line = preview.request.lines[0].model_copy(update={"description": zeichen})
        preview = preview.model_copy(
            update={"request": preview.request.model_copy(update={"lines": [line]})}
        )
    elif feld == "details":
        line = preview.request.lines[0].model_copy(update={"details": zeichen})
        preview = preview.model_copy(
            update={"request": preview.request.model_copy(update={"lines": [line]})}
        )
    elif feld == "referenz":
        preview = preview.model_copy(
            update={"request": preview.request.model_copy(update={"external_reference": zeichen})}
        )
    original = OriginalReference(
        number="RE-2026-001",
        issue_date=date(2026, 12, 16),
        reason="Falscher Auftrag",
    )
    if feld == "stornogrund":
        original = original.model_copy(update={"reason": zeichen})
    snapshot = IssuanceSnapshot(**vorschau.model_dump(), number="ST-2026-002", original=original)
    snapshot = snapshot.model_copy(update={"issuer": preview.issuer, "request": preview.request})

    def unerwartetes_rendern(*args: object, **kwargs: object) -> bytes:
        pytest.fail("Typst darf nicht aufgerufen werden")

    monkeypatch.setattr(typst, "compile", unerwartetes_rendern)
    renderings = [(assert_supported, snapshot), (render_invoice, snapshot)]
    if feld != "stornogrund":
        renderings.extend([(assert_supported, preview), (render_preview, preview)])
    for render, value in renderings:
        with pytest.raises(UnsupportedGlyph) as error:
            render(value)
        assert zeichen not in str(error.value)


def test_technischer_fehler_verraet_keine_belegdaten(
    vorschau: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fehler(*args: object, **kwargs: object) -> bytes:
        raise RuntimeError("Vertraulicher Beispielwert")

    monkeypatch.setattr(typst, "compile", fehler)
    with pytest.raises(DocumentRenderError) as error:
        render_preview(vorschau)
    assert "Vertraulicher Beispielwert" not in str(error.value)


def test_vorlagen_sind_versioniert_und_unbekannte_ids_werden_abgewiesen(
    vorschau: Preview,
) -> None:
    hashes = {template_hash(name) for name in ("classic", "modern", "minimal", "plain")}
    assert len(hashes) == 4
    assert (
        template_hash("classic")
        == "8ac58cdf840c4bf419eeff30524ef53d18da30fef4c67805412b5e79240b205e"
    )
    with pytest.raises(ValidationError):
        Template.model_validate({"id": "../classic"})
    with pytest.raises(ValueError, match="Unknown invoice template"):
        template_hash("../classic")
    invalid = vorschau.request.template.model_copy(update={"id": "../classic"})
    preview = vorschau.model_copy(
        update={"request": vorschau.request.model_copy(update={"template": invalid})}
    )
    with pytest.raises(DocumentRenderError, match="could not be rendered"):
        render_preview(preview)


def test_lange_namen_und_referenzen_bleiben_vollstaendig(vorschau: Preview) -> None:
    issuer = vorschau.issuer.profile.model_copy(update={"name": "Ä" * 160})
    customer = vorschau.request.customer.model_copy(update={"name": "Ü" * 160})
    request = vorschau.request.model_copy(
        update={"customer": customer, "external_reference": "Ö" * 160}
    )
    preview = vorschau.model_copy(
        update={
            "issuer": vorschau.issuer.model_copy(update={"profile": issuer}),
            "request": request,
        }
    )
    reader = PdfReader(BytesIO(render_preview(preview)))
    text = "".join(page.extract_text() for page in reader.pages)
    for character in ("Ä", "Ü", "Ö"):
        assert text.count(character) >= 160


@pytest.mark.parametrize("storno", [False, True])
def test_echte_xml_einbettung_bei_umlauten_und_seitenumbruechen(
    vorschau: Preview, storno: bool
) -> None:
    issuer = vorschau.issuer.profile.model_copy(
        update={"name": "Überprüfung & Söhne GmbH", "street": "Äußere Straße 42"}
    )
    customer = vorschau.request.customer.model_copy(
        update={"name": "Müller & Töchter", "street": "Grüner Weg 8"}
    )
    line = vorschau.request.lines[0].model_copy(update={"description": "Beratung für Qualität"})
    request = vorschau.request.model_copy(update={"customer": customer, "lines": [line] * 60})
    logo = BytesIO()
    Image.new("RGBA", (40, 20), (12, 72, 110, 255)).save(logo, format="PNG")
    snapshot = IssuanceSnapshot(
        issuer=vorschau.issuer.model_copy(update={"profile": issuer, "logo": logo.getvalue()}),
        request=request,
        totals=calculate(request, issuer),
        issue_date=vorschau.issue_date,
        due_date=vorschau.due_date,
        number="ST-2026-002" if storno else "RE-2026-001",
        original=OriginalReference(
            number="RE-2026-001", issue_date=date(2026, 12, 16), reason="Falsche Zuordnung"
        )
        if storno
        else None,
    )
    source = render_invoice(snapshot)
    xml = build_xml(snapshot)
    pdf = assemble(source, xml)
    assert embedded_xml(pdf) == xml
    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) > 2
    assert len(reader.pages[0].images) == 1
    text = " ".join(page.extract_text() for page in reader.pages)
    for expected in ("Überprüfung & Söhne GmbH", "Müller & Töchter", "Beratung für Qualität"):
        assert expected in text
    assert "ENTWURF" not in text


def _pdf_colors(reader: PdfReader) -> set[tuple[int, ...]]:
    colors = set()
    for page in reader.pages:
        content = ContentStream(page.get_contents(), reader)
        for operands, operator in content.operations:
            if operator in (b"scn", b"SCN") and len(operands) == 3:
                colors.add(tuple(round(float(component) * 255) for component in operands))
    return colors


def _text_positions(reader: PdfReader) -> list[tuple[str, float, float, float]]:
    positions: list[tuple[str, float, float, float]] = []

    def visit(text: str, cm: list[float], tm: list[float], _: object, size: float) -> None:
        if text.strip():
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            positions.append((text.strip(), x * 25.4 / 72, (height - y) * 25.4 / 72, size))

    for page in reader.pages:
        height = float(page.mediabox.height)
        page.extract_text(visitor_text=visit)
    return positions


@pytest.mark.parametrize("vorschau", ["modern"], indirect=True)
def test_ueberlange_altwerte_der_rechnungsnummer_bleiben_lesbar(vorschau: Preview) -> None:
    nummer = "W" * 80
    snapshot = IssuanceSnapshot(
        **vorschau.model_dump(),
        number=nummer,
        original=OriginalReference(
            number=nummer, issue_date=date(2026, 12, 16), reason="Falsche Zuordnung"
        ),
    )
    reader = PdfReader(BytesIO(render_invoice(snapshot)))
    positionen = [item for item in _text_positions(reader) if "W" in item[0]]
    assert sum(text.count("W") for text, _, _, _ in positionen) == 160
    assert len({round(y, 1) for _, _, y, _ in positionen}) > 2
    assert all(23 <= x < 187 for _, x, _, _ in positionen)


@pytest.mark.parametrize("vorschau", ["minimal", "plain"], indirect=True)
@pytest.mark.parametrize("groesse", [None, (200, 20), (20, 200), (100, 100)])
def test_briefkopf_und_fenster_bleiben_mit_und_ohne_logo_stabil(
    vorschau: Preview, groesse: tuple[int, int] | None
) -> None:
    logo = None
    if groesse:
        image = BytesIO()
        Image.new("RGBA", groesse, (20, 40, 60, 120)).save(image, format="PNG")
        logo = image.getvalue()
    preview = vorschau.model_copy(
        update={"issuer": vorschau.issuer.model_copy(update={"logo": logo})}
    )
    reader = PdfReader(BytesIO(render_preview(preview)))
    positions = _text_positions(reader)
    sender = next(item for item in positions if item[0] == "Beispielstudio GmbH")
    return_line = next(item for item in positions if "Beispielstudio GmbH ·" in item[0])
    recipient = next(item for item in positions if item[0] == "Musterfirma GmbH")
    title = next(item for item in positions if item[0] == "Rechnungsvorschau")
    number = next(item for item in positions if "Rechnungsnummer" in item[0])
    assert title[1] == pytest.approx(23, abs=0.1)
    assert number[1] > 100
    assert abs(title[2] - number[2]) < 5
    assert sender[1] > 100
    assert return_line[1] == pytest.approx(23, abs=0.1)
    assert 54 <= return_line[2] <= 57  # Text baselines are measured from the top.
    assert return_line[3] == 7
    assert recipient[1] == pytest.approx(23, abs=0.1)
    assert 64 <= recipient[2] <= 67
    assert 98 <= title[2] <= 105
    assert all("Empfänger" not in item[0] for item in positions)
    assert len(reader.pages[0].images) == int(logo is not None)
    if groesse is None:
        return
    page = reader.pages[0]
    operations = ContentStream(page.get_contents(), reader).operations
    matrices = [
        operations[index - 1][0]
        for index, (_, op) in enumerate(operations)
        if op == b"Do" and operations[index - 1][1] == b"cm"
    ]
    assert len(matrices) == 1
    width, _, _, height, x, y = map(float, matrices[0])
    assert width / height == pytest.approx(groesse[0] / groesse[1], rel=0.001)
    max_width = 44 if vorschau.request.template.id == "plain" else 36
    assert width <= max_width * 72 / 25.4 + 0.1
    assert height <= 18 * 72 / 25.4 + 0.1
    assert x == pytest.approx(23 * 72 / 25.4, abs=0.1)
    assert float(page.mediabox.height) - y - height == pytest.approx(20 * 72 / 25.4, abs=0.1)


@pytest.mark.parametrize("vorschau", ["minimal", "plain"], indirect=True)
def test_breiter_firmenname_bricht_im_anschriftfeld_um(vorschau: Preview) -> None:
    name = "W" * 30
    customer = vorschau.request.customer.model_copy(update={"name": name})
    request = vorschau.request.model_copy(update={"customer": customer})
    preview = vorschau.model_copy(update={"request": request})
    reader = PdfReader(BytesIO(render_preview(preview)))
    positions = _text_positions(reader)
    rows = {y for text, _, y, _ in positions if text.startswith("W")}
    assert len(rows) >= 2
    assert max(rows) < next(y for text, _, y, _ in positions if text == customer.street)
    assert name in compact(reader.pages[0].extract_text())


@pytest.mark.parametrize("vorschau", ["plain"], indirect=True)
def test_plain_verkleinert_nur_die_ruecksendezeile(vorschau: Preview) -> None:
    reader = PdfReader(BytesIO(render_preview(vorschau)))
    page = reader.pages[0]
    operations = ContentStream(page.get_contents(), reader).operations
    sizes = {float(args[1]) for args, op in operations if op == b"Tf"}
    assert sizes == {7, 10.5, 15}
    assert [text for text, _, _, size in _text_positions(reader) if size == 7] == [
        "Beispielstudio GmbH · Musterweg 1 · 20095 Hamburg"
    ]
    resources = cast(DictionaryObject, page["/Resources"])
    fonts = cast(DictionaryObject, resources["/Font"])
    assert all(
        any(name in str(font.get_object()["/BaseFont"]) for name in ("Arial", "LiberationSans"))
        for font in fonts.values()
    )
    assert all(red == green == blue for red, green, blue in _pdf_colors(reader))


@pytest.mark.parametrize(
    ("akzent", "farbe"),
    [
        ("teal", (23, 104, 94)),
        ("navy", (32, 60, 104)),
        ("berry", (134, 40, 82)),
        ("#fFeEdD", (255, 238, 221)),
    ],
)
@pytest.mark.parametrize("storno", [False, True])
def test_akzente_aendern_keine_rechnungsdaten_auf_mehreren_seiten(
    vorschau: Preview, akzent: str, farbe: tuple[int, int, int], storno: bool
) -> None:
    line = vorschau.request.lines[0].model_copy(update={"description": "Beratung für Qualität"})
    request = vorschau.request.model_copy(update={"lines": [line] * 60})
    totals = calculate(request, vorschau.issuer.profile)
    original = (
        OriginalReference(
            number="RE-2026-001", issue_date=date(2026, 12, 16), reason="Falsche Zuordnung"
        )
        if storno
        else None
    )
    snapshot = IssuanceSnapshot(
        **vorschau.model_copy(update={"request": request, "totals": totals}).model_dump(),
        number="ST-2026-002" if storno else "RE-2026-001",
        original=original,
    )
    selected = Template.model_validate({"id": request.template.id, "accent": akzent})
    accented = snapshot.model_copy(
        update={"request": request.model_copy(update={"template": selected})}
    )
    baseline = PdfReader(BytesIO(render_invoice(snapshot)))
    result = PdfReader(BytesIO(render_invoice(accented)))
    assert len(result.pages) == len(baseline.pages) > 2
    assert [page.extract_text() for page in result.pages] == [
        page.extract_text() for page in baseline.pages
    ]
    assert farbe in _pdf_colors(result)
    text = " ".join(page.extract_text() for page in result.pages)
    assert ("Stornorechnung (381)" if storno else "Rechnungsnummer · RE-2026-001") in text
    assert "else if" not in text


def test_akzente_erscheinen_auch_in_der_vorschau_und_ungueltige_werte_sind_verboten(
    vorschau: Preview,
) -> None:
    selected = Template(id=vorschau.request.template.id, accent="berry")
    preview = vorschau.model_copy(
        update={"request": vorschau.request.model_copy(update={"template": selected})}
    )
    reader = PdfReader(BytesIO(render_preview(preview)))
    assert (134, 40, 82) in _pdf_colors(reader)
    assert "ENTWURF" in reader.pages[0].extract_text()
    for value in ("#fff", "#gg0000", '#read("/etc/passwd")', "../palette.typ"):
        with pytest.raises(ValidationError):
            Template.model_validate({"id": vorschau.request.template.id, "accent": value})


def _contrast(first: tuple[int, ...], second: tuple[int, ...]) -> float:
    def luminance(rgb: tuple[int, ...]) -> float:
        channels = [value / 255 for value in rgb]
        linear = [
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in channels
        ]
        return sum(
            weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear, strict=True)
        )

    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


def _text_colors(reader: PdfReader) -> list[tuple[str, tuple[int, ...]]]:
    result: list[tuple[str, tuple[int, ...]]] = []
    color: tuple[int, ...] = (0, 0, 0)

    def before(operator: bytes, operands: list[object], *_: object) -> None:
        nonlocal color
        if operator == b"scn":
            components = tuple(round(float(str(value)) * 255) for value in operands)
            color = components * 3 if len(components) == 1 else components

    def visit(text: str, *_: object) -> None:
        if text.strip():
            result.append((text, color))

    for page in reader.pages:
        page.extract_text(visitor_operand_before=before, visitor_text=visit)
    return result


@pytest.mark.parametrize(
    ("accent", "rgb"),
    [
        ("#ffffff", (255, 255, 255)),
        ("#000000", (0, 0, 0)),
        ("#fEfDfC", (254, 253, 252)),
        ("#123456", (18, 52, 86)),
        ("#00FF00", (0, 255, 0)),
        ("#fF00aA", (255, 0, 170)),
    ],
)
def test_freie_akzente_in_vorschau_rechnung_und_storno(
    vorschau: Preview, accent: str, rgb: tuple[int, int, int]
) -> None:
    selected = Template.model_validate({"id": vorschau.request.template.id, "accent": accent})
    preview = vorschau.model_copy(
        update={"request": vorschau.request.model_copy(update={"template": selected})}
    )
    snapshots = [
        IssuanceSnapshot(**preview.model_dump(), number="RE-2026-001"),
        IssuanceSnapshot(
            **preview.model_dump(),
            number="ST-2026-002",
            original=OriginalReference(
                number="RE-2026-001", issue_date=date(2026, 12, 16), reason="Falsche Zuordnung"
            ),
        ),
    ]
    for pdf, expected in [
        (render_preview(preview), "ENTWURF"),
        *((render_invoice(snapshot), snapshot.number) for snapshot in snapshots),
    ]:
        reader = PdfReader(BytesIO(pdf))
        assert rgb in _pdf_colors(reader)
        assert expected in " ".join(page.extract_text() for page in reader.pages)


@pytest.mark.parametrize("akzent", ["#ffffff", "#000000", "#123456", "#00ff00", "#fF00aA"])
def test_freie_akzente_haben_lesbaren_text(vorschau: Preview, akzent: str) -> None:
    selected = Template.model_validate({"id": vorschau.request.template.id, "accent": akzent})
    preview = vorschau.model_copy(
        update={"request": vorschau.request.model_copy(update={"template": selected})}
    )
    reader = PdfReader(BytesIO(render_preview(preview)))
    totals = [color for text, color in _text_colors(reader) if "Gesamtbetrag" in text]
    assert len(totals) == 1
    if vorschau.request.template.id == "plain":
        # The plain design retains its neutral text.
        assert _contrast(totals[0], (255, 255, 255)) >= 4.5
        return
    rgb = tuple(int(akzent[index : index + 2], 16) for index in (1, 3, 5))
    # The modern design places the total on the tinted background.
    soft = tuple(round(component + (255 - component) * 0.9) for component in rgb)
    background = soft if vorschau.request.template.id == "modern" else (255, 255, 255)
    assert _contrast(totals[0], background) >= 4.5
    if _contrast(rgb, soft) >= 4.5:
        assert totals[0] == rgb


@pytest.mark.parametrize("art", ["vorschau", "rechnung", "storno"])
def test_positionsdetails_und_seitenzahlen_auf_mehreren_seiten(vorschau: Preview, art: str) -> None:
    basis = vorschau.request.lines[0]
    details = "Prüfung der Schnittstelle\nAbnahme & Übergabe " + "W" * 180
    lines = [
        basis.model_copy(
            update={"description": f"Leistung {index}", "details": details if index % 2 else None}
        )
        for index in range(1, 21)
    ]
    request = vorschau.request.model_copy(update={"lines": lines})
    preview = vorschau.model_copy(
        update={"request": request, "totals": calculate(request, vorschau.issuer.profile)}
    )
    if art == "vorschau":
        pdf = render_preview(preview)
    else:
        snapshot = IssuanceSnapshot(
            **preview.model_dump(),
            number="ST-2026-002" if art == "storno" else "RE-2026-001",
            original=OriginalReference(
                number="RE-2026-001", issue_date=date(2026, 12, 16), reason="Falsche Zuordnung"
            )
            if art == "storno"
            else None,
        )
        xml = build_xml(snapshot)
        pdf = assemble(render_invoice(snapshot), xml)
        assert embedded_xml(pdf) == xml

    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) > 2
    texts = [page.extract_text() for page in reader.pages]
    for index, text in enumerate(texts, start=1):
        assert text.rstrip().endswith(f"Seite {index} von {len(texts)}")
    visible = compact("".join(texts))
    assert visible.count(compact(details)) == 10
    assert "Leistung 2 32 Std." in " ".join(" ".join(text.split()) for text in texts)


@pytest.mark.parametrize("changed", [None, "Abweichende Details"])
def test_hybridpruefung_erkennt_fehlende_oder_abweichende_details(
    vorschau: Preview, changed: str | None
) -> None:
    line = vorschau.request.lines[0].model_copy(update={"details": "Originaldetails"})
    request = vorschau.request.model_copy(update={"lines": [line]})
    snapshot = IssuanceSnapshot(
        **vorschau.model_copy(update={"request": request}).model_dump(), number="RE-2026-001"
    )
    source = render_invoice(snapshot)
    altered_line = line.model_copy(update={"details": changed})
    altered = snapshot.model_copy(
        update={"request": request.model_copy(update={"lines": [altered_line]})}
    )
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(source, build_xml(altered))


def test_hybridpruefung_erkennt_falsche_seitenzahl(
    vorschau: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = IssuanceSnapshot(**vorschau.model_dump(), number="RE-2026-001")
    xml = build_xml(snapshot)
    pdf = assemble(render_invoice(snapshot), xml)
    reader = PdfReader(BytesIO(pdf))
    text = reader.pages[0].extract_text().replace("Seite 1 von 1", "Sei\u200bte 1 von 1\xad")
    damaged = SimpleNamespace(
        attachments=reader.attachments,
        root_object=reader.root_object,
        pages=[SimpleNamespace(extract_text=lambda: text)],
    )
    monkeypatch.setattr(validation, "PdfReader", lambda _: damaged)
    validation.check_hybrid(pdf, xml)
    text = text.replace("von 1", "von 2")
    with pytest.raises(ValueError, match="Inconsistent page numbering"):
        validation.check_hybrid(pdf, xml)


@pytest.mark.parametrize(
    "details",
    [
        ("Leistungsabrechnungs\xadverarbeitung " * 10).strip(),
        "Ueberpru\u0308fungsdokumentation" * 12,
        "Prüfung der E-Mail und der Schnittstelle\u200bmit Abnahme",
    ],
)
def test_unicode_positionsdetails_im_hybriden_beleg(vorschau: Preview, details: str) -> None:
    line = vorschau.request.lines[0].model_copy(
        update={"description": "E-Mail zur Überpru\u0308fung", "details": details}
    )
    request = vorschau.request.model_copy(update={"lines": [line]})
    snapshot = IssuanceSnapshot(
        **vorschau.model_copy(update={"request": request}).model_dump(), number="RE-2026-001"
    )
    xml = build_xml(snapshot)
    assert details.encode() in xml
    pdf = assemble(render_invoice(snapshot), xml)
    assert embedded_xml(pdf) == xml
    text = "".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    assert compact(details) in compact(text)
    assert "E-Mail" in text


def test_vergleich_normalisiert_nach_entfernung_der_trennzeichen() -> None:
    assert compact("u\u200b\u0308") == "ü"
    assert compact("u\xad\u0308") == "ü"
    assert compact("E-Mail") == "E-Mail"


@pytest.mark.parametrize("feld", ["description", "details"])
def test_nicht_zusammensetzbare_zeichen_werden_vor_ausgabe_abgewiesen(
    vorschau: Preview, feld: str
) -> None:
    line = vorschau.request.lines[0].model_copy(update={feld: "W" * 20 + "q\u0308" + "W" * 50})
    request = vorschau.request.model_copy(update={"lines": [line]})
    preview = vorschau.model_copy(update={"request": request})
    snapshot = IssuanceSnapshot(**preview.model_dump(), number="RE-2026-001")
    for render in (assert_supported, render_preview):
        with pytest.raises(UnsupportedGlyph):
            render(preview)
    with pytest.raises(UnsupportedGlyph):
        render_invoice(snapshot)


def test_maximale_positionsdetails_bleiben_vollstaendig(vorschau: Preview) -> None:
    details = "\n".join(["W" * 63] * 7 + ["W" * 52])
    line = vorschau.request.lines[0].model_copy(
        update={
            "description": "W" * 160,
            "details": details,
            "quantity": "999999.9999",
            "unit_net_cents": 999999999,
        }
    )
    request = vorschau.request.model_copy(update={"lines": [line]})
    snapshot = IssuanceSnapshot(
        **vorschau.model_copy(
            update={"request": request, "totals": calculate(request, vorschau.issuer.profile)}
        ).model_dump(),
        number="RE-2026-001",
    )
    source = render_invoice(snapshot)
    reader = PdfReader(BytesIO(source))
    assert sum(page.extract_text().count("W") for page in reader.pages) == 653
    assert embedded_xml(assemble(source, build_xml(snapshot))) == build_xml(snapshot)
