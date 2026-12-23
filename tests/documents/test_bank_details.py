"""Bank details in previews, issued documents and credit notes."""

from datetime import date
from hashlib import sha256
from io import BytesIO
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from PIL import Image
from pypdf import PdfReader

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
    Template,
)
from invoices.documents import render_invoice, render_preview
from invoices.documents.cii import build_xml
from invoices.documents.validation import assemble, check_xml, compact, embedded_xml
from invoices.domain import calculate

_IBAN = "DE36000000000000000000"
_BIC = "TESTDEFFXXX"
_BANK = "Beispielbank & Partner AG"


def _snapshot(
    template: str, *, iban: str | None, bic: str | None, bank: str | None
) -> IssuanceSnapshot:
    issuer = Issuer(
        name="Beispielstudio GmbH",
        street="Musterweg 1",
        postal_code="20095",
        city="Hamburg",
        country="DE",
        tax_number="22/123/45678",
        tax_category="standard",
        iban=iban,
        bic=bic,
        bank_name=bank,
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
                unit="DAY",
                unit_net_cents=10000,
                tax_category="standard",
            )
        ],
        template=Template.model_validate({"id": template}),
    )
    return IssuanceSnapshot(
        issuer=IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=issuer),
        request=request,
        totals=calculate(request, issuer),
        issue_date=date(2026, 12, 17),
        due_date=date(2026, 12, 31),
        number="RE-2026-001",
    )


def _text(pdf: bytes) -> str:
    return compact("".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages))


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize(
    ("iban", "bic", "bank"),
    [
        (None, None, None),
        (_IBAN, None, None),
        (_IBAN, "TESTDEFF", None),
        (_IBAN, None, _BANK),
        (_IBAN, _BIC, _BANK),
    ],
)
def test_bankdaten_in_vorschau_original_und_xml(
    template: str, iban: str | None, bic: str | None, bank: str | None
) -> None:
    snapshot = _snapshot(template, iban=iban, bic=bic, bank=bank)
    preview = Preview.model_validate(snapshot.model_dump(exclude={"number", "original"}))
    preview_pdf = render_preview(preview)
    assert not PdfReader(BytesIO(preview_pdf)).attachments
    xml = build_xml(snapshot)
    assert check_xml(xml) == []
    pdf = assemble(render_invoice(snapshot), xml, bank_name=bank)
    assert embedded_xml(pdf) == xml

    for text in (_text(preview_pdf), _text(pdf)):
        for label, value in (("IBAN", iban), ("BIC", bic), ("Bank", bank)):
            if value is None:
                assert compact(f"{label} ·") not in text
            else:
                assert compact(f"{label} · {value}") in text

    root = ET.fromstring(xml)
    payment = root.find(".//{*}SpecifiedTradeSettlementPaymentMeans")
    if iban is None:
        assert payment is None
    else:
        assert payment is not None
        assert payment.findtext("{*}PayeePartyCreditorFinancialAccount/{*}IBANID") == iban
        assert payment.findtext("{*}PayeeSpecifiedCreditorFinancialInstitution/{*}BICID") == bic
        assert [node.tag.rsplit("}", 1)[-1] for node in payment] == [
            "TypeCode",
            "PayeePartyCreditorFinancialAccount",
            *(["PayeeSpecifiedCreditorFinancialInstitution"] if bic else []),
        ]
    if bank:
        assert bank.encode() not in xml


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_storno_zeigt_keine_zahlungsaufforderung(template: str) -> None:
    snapshot = _snapshot(template, iban=_IBAN, bic=_BIC, bank=_BANK)
    snapshot = snapshot.model_copy(
        update={
            "number": "ST-2026-001",
            "original": OriginalReference(
                number="RE-2026-001", issue_date=date(2026, 12, 17), reason="Auftrag aufgehoben"
            ),
        }
    )
    xml = build_xml(snapshot)
    pdf = assemble(render_invoice(snapshot), xml, bank_name=_BANK)
    assert embedded_xml(pdf) == xml
    text = _text(pdf)
    assert compact("keine Zahlung erforderlich") in text
    for absent in ("Zahlbar bis", "IBAN ·", "BIC ·", "Bank ·", _IBAN, _BIC, _BANK):
        assert compact(absent) not in text
    root = ET.fromstring(xml)
    assert root.findtext(".//{*}BICID") == _BIC
    assert root.find(".//{*}SpecifiedTradePaymentTerms") is None


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_bankname_bleibt_daten_auch_bei_umbruch_und_steuertext(template: str) -> None:
    bank = "Wort " * 16 + "Steuernummer · 22/123/45678"
    snapshot = _snapshot(template, iban=_IBAN, bic=_BIC, bank=bank)
    xml = build_xml(snapshot)
    pdf = assemble(render_invoice(snapshot), xml, bank_name=bank)
    assert compact(f"Bank · {bank}") in _text(pdf)
    assert embedded_xml(pdf) == xml
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(snapshot), xml, bank_name="Abweichende Bank")


def test_ausfuehrbarer_banktext_wird_als_text_gerendert() -> None:
    bank = '#read("/etc/passwd") & #include "private.typ"'
    snapshot = _snapshot("classic", iban=_IBAN, bic=_BIC, bank=bank)
    xml = build_xml(snapshot)
    pdf = assemble(render_invoice(snapshot), xml, bank_name=bank)
    assert compact(f"Bank · {bank}") in _text(pdf)
    assert bank.encode() not in xml


def test_bankname_ohne_konto_wird_bei_der_pruefung_abgewiesen() -> None:
    snapshot = _snapshot("classic", iban=None, bic=None, bank=None)
    with pytest.raises(ValueError, match="Missing payment details"):
        assemble(render_invoice(snapshot), build_xml(snapshot), bank_name=_BANK)


def test_altes_profil_und_gespeichertes_original_bleiben_unveraendert() -> None:
    snapshot = _snapshot("classic", iban=_IBAN, bic=None, bank=None)
    legacy = snapshot.issuer.profile.model_dump(mode="json")
    assert "bic" not in legacy and "bank_name" not in legacy
    profile = Issuer.model_validate(legacy)
    assert profile.bic is None and profile.bank_name is None
    original_xml = build_xml(snapshot)
    original_pdf = assemble(render_invoice(snapshot), original_xml)
    digest = sha256(original_pdf).digest()

    updated = Issuer.model_validate({**legacy, "bic": _BIC, "bank_name": _BANK})
    new_snapshot = snapshot.model_copy(
        update={"issuer": snapshot.issuer.model_copy(update={"version": 2, "profile": updated})}
    )
    new_xml = build_xml(new_snapshot)
    new_pdf = assemble(render_invoice(new_snapshot), new_xml, bank_name=_BANK)
    assert _BANK not in _text(original_pdf)
    assert compact(_BANK) in _text(new_pdf)
    assert sha256(original_pdf).digest() == digest
    assert embedded_xml(original_pdf) == original_xml
    assert ET.fromstring(original_xml).find(".//{*}BICID") is None
    assert ET.fromstring(new_xml).findtext(".//{*}BICID") == _BIC


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_bankname_ist_kein_anlagenverzeichnis(template: str) -> None:
    bank = "Bank Anlagenverzeichnis Nord"
    snapshot = _snapshot(template, iban=_IBAN, bic=_BIC, bank=bank)
    source = BytesIO()
    Image.new("RGB", (10, 10), "green").save(source, "PNG")
    attachment = Attachment(id="a1", filename="Beispiel.png").prepared_image(
        source.getvalue(), source.getvalue()
    )
    request = snapshot.request.model_copy(update={"attachments": [attachment]})
    snapshot = snapshot.model_copy(update={"request": request})
    xml = build_xml(snapshot)
    pdf = assemble(render_invoice(snapshot), xml, bank_name=bank)
    assert _text(pdf).count("Anlagenverzeichnis") >= 2
    assert embedded_xml(pdf) == xml


@pytest.mark.parametrize("bank", [None, _BANK])
@pytest.mark.parametrize(
    ("visible_bic", "xml_bic"),
    [(_BIC, "DEMODEFFXXX"), (_BIC, "TESTDEFF"), (_BIC, None), (None, _BIC)],
)
def test_bic_im_pdf_und_xml_muss_uebereinstimmen(
    bank: str | None, visible_bic: str | None, xml_bic: str | None
) -> None:
    visible = _snapshot("classic", iban=_IBAN, bic=visible_bic, bank=bank)
    xml = build_xml(_snapshot("classic", iban=_IBAN, bic=xml_bic, bank=bank))
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(visible), xml, bank_name=bank)


@pytest.mark.parametrize("iban", [None, "DE09000000000000000001"])
def test_iban_im_pdf_und_xml_muss_uebereinstimmen(iban: str | None) -> None:
    visible = _snapshot("classic", iban=_IBAN, bic=None, bank=None)
    xml = build_xml(_snapshot("classic", iban=iban, bic=None, bank=None))
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(visible), xml)


def test_anderes_zahlungsdatum_verdeckt_keine_zusaetzliche_bankverbindung() -> None:
    visible = _snapshot("classic", iban=_IBAN, bic=_BIC, bank=None)
    other = _snapshot("classic", iban=None, bic=None, bank=None)
    xml = build_xml(other.model_copy(update={"due_date": date(2027, 1, 1)}))
    assert check_xml(xml) == []
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(visible), xml)


def test_storno_xml_schliesst_zahlungsaufforderung_im_pdf_aus() -> None:
    visible = _snapshot("classic", iban=_IBAN, bic=_BIC, bank=_BANK)
    original = OriginalReference(
        number="RE-2025-001", issue_date=date(2025, 12, 17), reason="Auftrag aufgehoben"
    )
    xml = build_xml(visible.model_copy(update={"original": original}))
    assert check_xml(xml) == []
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(visible), xml, bank_name=_BANK)
