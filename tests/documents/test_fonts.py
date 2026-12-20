from collections.abc import Iterator
from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import cast
from unittest.mock import Mock
from uuid import UUID

import pytest
from pypdf import PdfReader
from pypdf.generic import DictionaryObject

from invoices import documents
from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, IssuerSnapshot, Template
from invoices.documents import fonts
from invoices.documents.cii import build_xml
from invoices.documents.validation import assemble, embedded_xml
from invoices.service import prepare_preview


@pytest.fixture(autouse=True)
def schriftcache() -> Iterator[None]:
    fonts._load.cache_clear()
    yield
    fonts._load.cache_clear()


@pytest.mark.parametrize("ohne_arial", [False, True])
def test_schlicht_erhaelt_versales_scharfes_s_im_pdf_und_xml(
    examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ohne_arial: bool
) -> None:
    monkeypatch.delenv("INVOICE_ARIAL_DIR", raising=False)
    if ohne_arial:
        monkeypatch.setattr(fonts, "_SYSTEM", (tmp_path / "missing",))
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    profile = profile.model_copy(update={"name": "GROẞ GmbH"})
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    customer = request.customer.model_copy(update={"name": "GROẞ GmbH"})
    line = request.lines[0].model_copy(update={"description": "GROẞ GmbH"})
    request = request.model_copy(update={"customer": customer, "lines": [line]})
    issuer = IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=profile)
    preview = prepare_preview(
        request.model_copy(update={"template": Template(id="plain")}), issuer, date(2026, 12, 17)
    )
    pdf = PdfReader(BytesIO(documents.render_preview(preview)))
    text = pdf.pages[0].extract_text()
    assert "3.808,00 €" in text
    assert "GROẞ GmbH · Musterweg 1 · 20095 Hamburg" in text
    assert text.count("GROẞ GmbH") == 4
    resources = cast(DictionaryObject, pdf.pages[0]["/Resources"])
    embedded = cast(DictionaryObject, resources["/Font"])
    names = {
        str(cast(DictionaryObject, embedded[key])["/BaseFont"]).split("+")[-1] for key in embedded
    }
    if ohne_arial:
        assert len(names) == 2 and all(name.startswith("LiberationSans") for name in names)
    elif any({400, 700} <= fonts._faces(directory, "Arial").keys() for directory in fonts._SYSTEM):
        assert any(name.startswith("Arial") for name in names)
    snapshot = IssuanceSnapshot(
        issuer=preview.issuer,
        request=preview.request,
        totals=preview.totals,
        issue_date=preview.issue_date,
        due_date=preview.due_date,
        number="RE-2026-001",
    )
    xml = build_xml(snapshot)
    hybrid = assemble(documents.render_invoice(snapshot), xml)
    assert embedded_xml(hybrid) == xml
    assert xml.decode().count("GROẞ GmbH") == 3
    assert "GROẞ GmbH" in PdfReader(BytesIO(hybrid)).pages[0].extract_text()


@pytest.mark.parametrize("vollstaendig", [False, True])
def test_nur_vollstaendige_arial_familie_wird_zusaetzlich_geladen_und_gehasht(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, vollstaendig: bool
) -> None:
    bundled = tmp_path / "bundled"
    arial = tmp_path / "arial"
    bundled.mkdir()
    arial.mkdir()
    fallback = {weight: bundled / str(weight) for weight in (400, 700)}
    preferred = {weight: arial / str(weight) for weight in (400, 700)}
    for path in (*fallback.values(), *preferred.values()):
        path.write_bytes(path.name.encode())
    monkeypatch.setattr(fonts, "_BUNDLED", bundled)

    def faces(directory: Path, family: str) -> dict[int, list[Path]]:
        if directory == bundled and family == "Liberation Sans":
            return {weight: [path] for weight, path in fallback.items()}
        if directory == arial and family == "Arial":
            return {
                weight: [path]
                for weight, path in preferred.items()
                if vollstaendig or weight == 400
            }
        return {}

    constructor = Mock()
    monkeypatch.setattr(fonts, "_faces", faces)
    monkeypatch.setattr(fonts.typst, "Fonts", constructor)
    monkeypatch.setattr(fonts, "_SYSTEM", (tmp_path / "ignored",))
    result, digest = fonts._load(str(arial))
    assert result is constructor.return_value
    paths = [str(bundled), *([str(arial)] if vollstaendig else [])]
    constructor.assert_called_once_with(
        include_system_fonts=False, include_embedded_fonts=False, font_paths=paths
    )
    expected = sha256()
    for family in (fallback, preferred) if vollstaendig else (fallback,):
        for weight in (400, 700):
            expected.update(family[weight].read_bytes())
    assert digest == expected.digest()


def test_schrift_gehoert_nur_zur_fassung_der_schlichten_vorlage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    family, digest = fonts.plain_fonts()
    before = {name: documents.template_hash(name) for name in documents._TEMPLATES}
    monkeypatch.setattr(documents, "plain_fonts", lambda: (family, digest + b"changed"))
    assert [name for name, old in before.items() if old != documents.template_hash(name)] == [
        "plain"
    ]


@pytest.mark.parametrize("defekt", [False, True])
def test_unvollstaendige_oder_defekte_ersatzschrift_wird_abgelehnt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, defekt: bool
) -> None:
    regular = fonts._BUNDLED / "LiberationSans-Regular.ttf"
    (tmp_path / regular.name).write_bytes(regular.read_bytes())
    if defekt:
        (tmp_path / "LiberationSans-Bold.ttf").write_bytes(b"invalid font")
    monkeypatch.setattr(fonts, "_BUNDLED", tmp_path)
    with pytest.raises(OSError):
        fonts._load(str(tmp_path / "missing"))
