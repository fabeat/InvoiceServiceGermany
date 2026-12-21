from datetime import date
from io import BytesIO
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from pypdf import PdfReader

from invoices.contracts import (
    Contact,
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
from invoices.documents.validation import assemble, compact, embedded_xml
from invoices.domain import calculate


def _snapshot(template: str = "classic", cancellation: bool = False) -> IssuanceSnapshot:
    issuer = Issuer(
        name="Beispielstudio GmbH",
        street="Musterweg 1",
        postal_code="20095",
        city="Hamburg",
        country="DE",
        tax_number="22/123/45678",
        tax_category="standard",
        contact=Contact(name="Anna Beispiel", email="anna@example.org", phone="+49 30 123456"),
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
            contact=Contact(name="Ben Muster", email="ben@example.org", phone="+49 40 654321"),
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
        original=OriginalReference(
            number="RE-2026-002", issue_date=date(2026, 12, 16), reason="Auftrag aufgehoben"
        )
        if cancellation
        else None,
    )


def _text(pdf: bytes) -> str:
    return compact("".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages))


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("cancellation", [False, True])
@pytest.mark.parametrize("mode", ["profile", "override", "none", "partial"])
def test_kontakte_in_vorschau_pdf_und_cii(template: str, cancellation: bool, mode: str) -> None:
    snapshot = _snapshot(template, cancellation)
    request = snapshot.request
    if mode == "override":
        request = request.model_copy(
            update={
                "seller_contact": Contact(name="Clara Beispiel"),
                "customer": request.customer.model_copy(
                    update={"contact": Contact(email="ziel@example.org")}
                ),
            }
        )
    elif mode == "none":
        request = request.model_copy(
            update={
                "seller_contact": "none",
                "customer": request.customer.model_copy(
                    update={"contact": Contact(phone="+49 89 123456")}
                ),
            }
        )
    elif mode == "partial":
        request = request.model_copy(
            update={
                "seller_contact": Contact(phone="+49 11 123456"),
                "customer": request.customer.model_copy(
                    update={"contact": Contact(name="Dora Muster")}
                ),
            }
        )
    snapshot = snapshot.model_copy(update={"request": request})
    xml = build_xml(snapshot)
    root = ET.fromstring(xml)
    for party, contact in (
        ("SellerTradeParty", snapshot.seller_contact),
        ("BuyerTradeParty", request.customer.contact),
    ):
        node = root.find(f".//{{*}}{party}")
        assert node is not None
        detail = node.find("{*}DefinedTradeContact")
        if contact is None:
            assert detail is None
            continue
        assert detail is not None
        tags = [element.tag.rsplit("}", 1)[-1] for element in node]
        assert tags.index("DefinedTradeContact") < tags.index("PostalTradeAddress")
        assert detail.findtext("{*}PersonName") == contact.name
        assert (
            detail.findtext("{*}TelephoneUniversalCommunication/{*}CompleteNumber") == contact.phone
        )
        assert detail.findtext("{*}EmailURIUniversalCommunication/{*}URIID") == contact.email
    preview = Preview.model_validate(snapshot.model_dump(exclude={"number", "original"}))
    preview_text = _text(render_preview(preview))
    pdf = assemble(render_invoice(snapshot), xml)
    assert embedded_xml(pdf) == xml
    for text in (preview_text, _text(pdf)):
        for contact in (snapshot.seller_contact, request.customer.contact):
            if contact:
                for value in (contact.name, contact.email, contact.phone):
                    if value:
                        assert compact(value) in text
        if mode == "none":
            assert "Kontakt·Aussteller" not in text
            assert "AnnaBeispiel" not in text
        if mode == "override":
            assert "AnnaBeispiel" not in text


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_lange_kontakte_und_steuerzeilenaehnlicher_freitext(template: str) -> None:
    snapshot = _snapshot(template)
    seller = Contact(
        name="Wort " * 24 + "Steuernummer · 22/123/45678",
        email="x" * 230 + "@example.org",
        phone="W" * 160,
    )
    buyer = Contact(name="W" * 160, phone="USt-IdNr. · DE123456788")
    request = snapshot.request.model_copy(
        update={
            "seller_contact": seller,
            "customer": snapshot.request.customer.model_copy(update={"contact": buyer}),
        }
    )
    snapshot = snapshot.model_copy(update={"request": request})
    xml = build_xml(snapshot)
    pdf = assemble(render_invoice(snapshot), xml)
    assert embedded_xml(pdf) == xml
    for value in (seller.name, seller.email, seller.phone, buyer.name, buyer.phone):
        assert value and compact(value) in _text(pdf)


@pytest.mark.parametrize("change", ["remove", "replace", "swap"])
def test_hybridpruefung_erkennt_falsche_kontakte(change: str) -> None:
    snapshot = _snapshot()
    request = snapshot.request
    if change == "remove":
        request = request.model_copy(update={"seller_contact": "none"})
    elif change == "replace":
        request = request.model_copy(update={"seller_contact": Contact(email="anders@example.org")})
    else:
        request = request.model_copy(
            update={
                "seller_contact": request.customer.contact,
                "customer": request.customer.model_copy(
                    update={"contact": snapshot.seller_contact}
                ),
            }
        )
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(
            render_invoice(snapshot), build_xml(snapshot.model_copy(update={"request": request}))
        )


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_kontaktbezeichnungen_in_freitext_bleiben_adress_und_belegtext(template: str) -> None:
    snapshot = _snapshot(template, cancellation=True)
    profile = snapshot.issuer.profile.model_copy(update={"name": "Kontakt · Aussteller"})
    customer = snapshot.request.customer.model_copy(
        update={"name": "Kontakt · Empfänger", "contact": None}
    )
    request = snapshot.request.model_copy(
        update={
            "seller_contact": "none",
            "customer": customer,
            "external_reference": "Kontakt · Aussteller",
        }
    )
    original = snapshot.original
    assert original is not None
    snapshot = snapshot.model_copy(
        update={
            "issuer": snapshot.issuer.model_copy(update={"profile": profile}),
            "request": request,
            "original": original.model_copy(update={"reason": "Kontakt · Empfänger"}),
        }
    )
    xml = build_xml(snapshot)
    assert embedded_xml(assemble(render_invoice(snapshot), xml)) == xml


def test_freitext_ersetzt_keinen_kontaktblock() -> None:
    snapshot = _snapshot()
    request = snapshot.request.model_copy(
        update={
            "seller_contact": "none",
            "customer": snapshot.request.customer.model_copy(update={"contact": None}),
            "external_reference": "Kontakt · Aussteller Name · Anna Beispiel",
        }
    )
    source = snapshot.model_copy(update={"request": request})
    changed = source.model_copy(
        update={
            "request": request.model_copy(update={"seller_contact": Contact(name="Anna Beispiel")})
        }
    )
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(source), build_xml(changed))


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_identische_referenz_stornogrund_und_kontaktblock(template: str) -> None:
    snapshot = _snapshot(template, cancellation=True)
    contact = Contact(name="Steuernummer · 22/123/45678")
    field = "Kontakt · Aussteller Name · Steuernummer · 22/123/45678"
    request = snapshot.request.model_copy(
        update={
            "seller_contact": contact,
            "customer": snapshot.request.customer.model_copy(update={"contact": None}),
            "external_reference": field,
        }
    )
    assert snapshot.original is not None
    snapshot = snapshot.model_copy(
        update={
            "request": request,
            "original": snapshot.original.model_copy(update={"reason": field}),
        }
    )
    xml = build_xml(snapshot)
    assert embedded_xml(assemble(render_invoice(snapshot), xml)) == xml


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_tabelleninhalt_im_kontakt_zaehlt_nicht_als_position(template: str) -> None:
    snapshot = _snapshot(template)
    request = snapshot.request.model_copy(
        update={
            "seller_contact": Contact(
                name="Leistung Menge Einzelpreis Netto Beratung 1 Tag 100,00 € 100,00 €"
            )
        }
    )
    snapshot = snapshot.model_copy(update={"request": request})
    xml = build_xml(snapshot)
    assert embedded_xml(assemble(render_invoice(snapshot), xml)) == xml

    changed = snapshot.model_copy(
        update={
            "request": request.model_copy(
                update={
                    "lines": [
                        request.lines[0].model_copy(update={"description": "Andere Beratung"})
                    ]
                }
            )
        }
    )
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        assemble(render_invoice(changed), xml)


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
@pytest.mark.parametrize("count", [1, 45])
def test_umgebrochene_referenz_ist_keine_tabellenueberschrift(template: str, count: int) -> None:
    snapshot = _snapshot(template)
    request = snapshot.request.model_copy(
        update={
            "seller_contact": "none",
            "customer": snapshot.request.customer.model_copy(update={"contact": None}),
            "external_reference": "W" * 38 + " Leistung Menge Einzelpreis Netto",
            "lines": snapshot.request.lines * count,
        }
    )
    snapshot = snapshot.model_copy(
        update={"request": request, "totals": calculate(request, snapshot.issuer.profile)}
    )
    xml = build_xml(snapshot)
    assert embedded_xml(assemble(render_invoice(snapshot), xml)) == xml
