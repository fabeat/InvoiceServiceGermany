from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
import typst
from PIL import Image
from pypdf import PdfReader
from pypdf.generic import ContentStream

from invoices import documents
from invoices.contracts import (
    Attachment,
    AttachmentError,
    CalculatedInvoice,
    Customer,
    InvoiceLine,
    InvoiceRequest,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    Preview,
    ServicePeriod,
    Template,
)


def _png(size: tuple[int, int], color: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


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
                description="Beratung",
                quantity="1",
                unit="HUR",
                unit_net_cents=10000,
                tax_category="standard",
            )
        ],
        attachments=[
            Attachment(
                id="a1", filename="Leistung.pdf", description="Nachweis für März"
            ).with_content(b"synthetic-first"),
            Attachment(id="a2", filename="Zusatz.pdf").with_content(b"synthetic-second"),
        ],
    )
    return Preview(
        issuer=IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=issuer),
        request=request,
        totals=CalculatedInvoice(
            line_net_cents=(10000,),
            net_cents=10000,
            tax_cents=1900,
            gross_cents=11900,
            tax_rate_percent=19,
        ),
        issue_date=date(2026, 12, 17),
        due_date=date(2026, 12, 31),
    )


@pytest.mark.parametrize("vorlage", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("ausgestellt", [False, True])
def test_anlagenverzeichnis_und_bildseiten_in_allen_vorlagen(
    vorschau: Preview, monkeypatch: pytest.MonkeyPatch, vorlage: str, ausgestellt: bool
) -> None:
    images = [
        [_png((200, 100), "red"), _png((100, 200), "green")],
        [_png((100, 100), "blue")],
    ]
    calls = []

    def rasterisieren(attachments: list[Attachment]) -> list[list[bytes]]:
        calls.append([attachment.content for attachment in attachments])
        return images

    monkeypatch.setattr(documents, "render_pages", rasterisieren)
    request = vorschau.request.model_copy(
        update={"template": Template.model_validate({"id": vorlage})}
    )
    preview = vorschau.model_copy(update={"request": request})
    snapshot = IssuanceSnapshot(**dict(preview), number="RE-2026-001")
    pdf = documents.render_invoice(snapshot) if ausgestellt else documents.render_preview(preview)
    assert calls == [[b"synthetic-first", b"synthetic-second"]]
    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) == 4
    assert not reader.attachments
    texts = [page.extract_text() for page in reader.pages]
    directory = " ".join(texts[0].split())
    for label in (
        "Anlagenverzeichnis",
        "Anlage 1",
        "Nachweis für März",
        "Leistung.pdf",
        "Anlage 2",
        "Zusatz.pdf",
    ):
        assert label in directory
    assert ("ENTWURF" not in directory) == ausgestellt
    for index, (page, text, label, ratio) in enumerate(
        zip(
            reader.pages[1:],
            texts[1:],
            ["Anlage 1", "Anlage 1", "Anlage 2"],
            [2, 0.5, 1],
            strict=True,
        ),
        start=2,
    ):
        assert label in text
        assert len(page.images) == 1
        operations = ContentStream(page.get_contents(), reader).operations
        matrices = [
            operations[i - 1][0]
            for i, (_, op) in enumerate(operations)
            if op == b"Do" and operations[i - 1][1] == b"cm"
        ]
        assert len(matrices) == 1
        width, _, _, height, _, _ = map(float, matrices[0])
        assert width / height == pytest.approx(ratio, rel=0.001)
        assert " ".join(text.split()).endswith(f"Seite {index} von 4")
    assert "Blatt 1 von 2" in " ".join(texts[1].split())
    assert "Blatt 2 von 2" in " ".join(texts[2].split())
    assert "Nachweis für März" in texts[1]
    assert "Zusatz.pdf" in texts[3]


def test_anlagenfehler_bleibt_erkennbar_und_kompiliert_nicht(
    vorschau: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = AttachmentError("Invalid attachment")

    def fehler(attachments: list[Attachment]) -> list[list[bytes]]:
        raise error

    def unerwartet(*args: object, **kwargs: object) -> bytes:
        pytest.fail("Typst darf bei ungültigen Anlagen nicht gestartet werden")

    monkeypatch.setattr(documents, "render_pages", fehler)
    monkeypatch.setattr(typst, "compile", unerwartet)
    with pytest.raises(AttachmentError) as caught:
        documents.render_preview(vorschau)
    assert caught.value is error


def test_typst_root_enthaelt_nur_vertrauenswuerdige_dateinamen(
    vorschau: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    attachment = Attachment(
        id="a1", filename="evil#read(abc).pdf", description='#read("/etc/passwd")'
    ).with_content(b"synthetic")
    request = vorschau.request.model_copy(update={"attachments": [attachment]})
    preview = vorschau.model_copy(update={"request": request})
    monkeypatch.setattr(documents, "render_pages", lambda _: [[_png((10, 10), "red")]])
    original = typst.compile
    roots: list[Path] = []

    def kompilieren(source: Path, **kwargs: object) -> bytes:
        root = Path(str(kwargs["root"]))
        roots.append(root)
        assert source.parent == root
        assert root.stat().st_mode & 0o077 == 0
        assert "annex-1-1.png" in {path.name for path in root.iterdir()}
        assert attachment.filename not in {path.name for path in root.iterdir()}
        return original(source, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(typst, "compile", kompilieren)
    pdf = documents.render_preview(preview)
    assert roots and not roots[0].exists()
    text = " ".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    assert '#read("/etc/passwd")' in text
    assert attachment.filename in text


@pytest.mark.parametrize("vorlage", ["classic", "modern", "minimal", "plain"])
def test_lange_anlagenbezeichnungen_bleiben_auf_einer_bildseite(
    vorschau: Preview, monkeypatch: pytest.MonkeyPatch, vorlage: str
) -> None:
    attachment = Attachment(
        id="a1", filename="Q" * 116 + ".pdf", description="M" * 160
    ).with_content(b"synthetic")
    request = vorschau.request.model_copy(
        update={"attachments": [attachment], "template": Template.model_validate({"id": vorlage})}
    )
    preview = vorschau.model_copy(update={"request": request})
    monkeypatch.setattr(documents, "render_pages", lambda _: [[_png((100, 200), "red")]])
    reader = PdfReader(BytesIO(documents.render_preview(preview)))
    assert len(reader.pages) == 2
    texts = [page.extract_text() for page in reader.pages]
    assert sum(text.count("M") for text in texts) >= 320
    assert texts[0].count("Q") == 116
    assert texts[1].rstrip().endswith("Seite 2 von 2")
    assert len(reader.pages[1].images) == 1


def test_bidi_anlagenname_wird_vor_kompilierung_abgewiesen(
    vorschau: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    attachment = Attachment(id="a1", filename="ملف.pdf").with_content(b"synthetic")
    request = vorschau.request.model_copy(update={"attachments": [attachment]})
    preview = vorschau.model_copy(update={"request": request})
    monkeypatch.setattr(documents, "render_pages", lambda _: [[_png((10, 10), "red")]])

    def unerwartet(*args: object, **kwargs: object) -> bytes:
        pytest.fail("Typst darf bei nicht darstellbaren Namen nicht gestartet werden")

    monkeypatch.setattr(typst, "compile", unerwartet)
    with pytest.raises(documents.UnsupportedGlyph):
        documents.render_preview(preview)
