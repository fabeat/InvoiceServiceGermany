"""Prüft Kontakte und Tagessätze an ausgegebenen, unveränderlichen Belegen."""

from hashlib import sha256
from io import BytesIO
from typing import Any
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from invoices.archive import LocalArchive
from invoices.audit import audit_local
from invoices.document_check import check_document
from invoices.export_check import check_export

from .test_accounting import accounting_api as accounting_api
from .test_accounting import auth, download, issue, unpack


def _original(client: TestClient, token: str, record: dict[str, Any]) -> tuple[bytes, bytes]:
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=auth(token))
    xml = client.get(path + "/xml", headers=auth(token))
    assert pdf.status_code == xml.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert PdfReader(BytesIO(pdf.content)).attachments["factur-x.xml"] == [xml.content]
    check_document(pdf.content, "pdf", pdf.headers["content-digest"])
    check_document(xml.content, "xml", xml.headers["content-digest"])
    return pdf.content, xml.content


def _contact(xml: bytes, party: str) -> dict[str, str] | None:
    node = ET.fromstring(xml).find(f".//{{*}}{party}TradeParty/{{*}}DefinedTradeContact")
    if node is None:
        return None
    paths = {
        "name": "./{*}PersonName",
        "email": "./{*}EmailURIUniversalCommunication/{*}URIID",
        "phone": "./{*}TelephoneUniversalCommunication/{*}CompleteNumber",
    }
    return {key: value for key, path in paths.items() if (value := node.findtext(path))}


def _pdf_text(pdf: bytes) -> str:
    return " ".join(" ".join(page.extract_text().split()) for page in PdfReader(BytesIO(pdf)).pages)


def test_kontakte_und_tagessaetze_bleiben_im_original_und_storno(
    accounting_api, invoice, engine
) -> None:
    client, keys, root = accounting_api
    token = keys["first"]
    seller = {"name": "Anna Alt", "email": "anna@example.org", "phone": "+49 30 123456"}
    buyer = {"name": "Ben Kunde", "email": "ben@example.org", "phone": "+49 40 654321"}
    new_seller = {"name": "Eva Neu", "email": "eva@example.org"}
    override = {"email": "projekt@example.org"}
    profile = client.patch(
        "/v1/issuer", headers=auth(token) | {"X-Issuer-Version": "1"}, json={"contact": seller}
    )
    assert profile.status_code == 200, profile.text
    payload = invoice | {
        "customer": invoice["customer"] | {"contact": buyer},
        "lines": [
            invoice["lines"][0] | {"quantity": "0.5", "unit": "DAY", "unit_net_cents": 80000}
        ],
    }
    original = issue(client, token, payload, "tagessatz")
    assert (original["net_cents"], original["tax_cents"], original["gross_cents"]) == (
        40000,
        7600,
        47600,
    )
    history = client.get(f"/v1/invoices/{original['id']}/deliveries", headers=auth(token))
    assert history.status_code == 200 and history.json() == []
    before = _original(client, token, original)
    assert _contact(before[1], "Seller") == seller
    assert _contact(before[1], "Buyer") == buyer
    quantity = ET.fromstring(before[1]).find(".//{*}BilledQuantity")
    assert quantity is not None and quantity.text == "0.5" and quantity.get("unitCode") == "DAY"
    text = _pdf_text(before[0])
    for value in (*seller.values(), *buyer.values(), "0,5 Tage"):
        assert value in text

    special = issue(client, token, payload | {"seller_contact": override}, "projekt")
    special_bytes = _original(client, token, special)
    assert _contact(special_bytes[1], "Seller") == override
    assert _contact(special_bytes[1], "Buyer") == buyer
    assert seller["name"] not in _pdf_text(special_bytes[0])

    changed = client.patch(
        "/v1/issuer",
        headers=auth(token) | {"X-Issuer-Version": str(profile.json()["version"])},
        json={"contact": new_seller},
    )
    assert changed.status_code == 200, changed.text
    cancellation = client.post(
        f"/v1/invoices/{original['id']}/cancellations",
        headers=auth(token, "storno"),
        json={"reason": "Synthetische Korrektur"},
    )
    assert cancellation.status_code == 200, cancellation.text
    credit = cancellation.json()
    assert credit["original_id"] == original["id"]
    assert credit["gross_cents"] == -47600
    credit_bytes = _original(client, token, credit)
    assert _contact(credit_bytes[1], "Seller") == seller
    assert _contact(credit_bytes[1], "Buyer") == buyer
    assert ET.fromstring(credit_bytes[1]).findtext(".//{*}ExchangedDocument/{*}TypeCode") == "381"
    assert seller["email"] in _pdf_text(credit_bytes[0])

    inherited = issue(client, token, payload | {"seller_contact": None}, "neu")
    suppressed = issue(client, token, payload | {"seller_contact": "none"}, "ohne")
    inherited_bytes = _original(client, token, inherited)
    suppressed_bytes = _original(client, token, suppressed)
    assert _contact(inherited_bytes[1], "Seller") == new_seller
    assert _contact(suppressed_bytes[1], "Seller") is None
    assert _contact(suppressed_bytes[1], "Buyer") == buyer
    assert new_seller["email"] in _pdf_text(inherited_bytes[0])
    assert new_seller["email"] not in _pdf_text(suppressed_bytes[0])
    assert _original(client, token, original) == before
    assert _original(client, token, special) == special_bytes

    response = download(client, token, "2026-04", True)
    check_export(BytesIO(response.content), "2026-04", True)
    _, rows, files = unpack(response, keys["issuer_id"], "2026-04", True)
    records = (original, special, credit, inherited, suppressed)
    originals = (before, special_bytes, credit_bytes, inherited_bytes, suppressed_bytes)
    assert {row[0] for row in rows} == {record["number"] for record in records}
    for record, (pdf, xml) in zip(records, originals, strict=True):
        assert files[f"Rechnungen/{record['number']}.pdf"] == pdf
        assert files[f"XML/{record['number']}.xml"] == xml

    report = audit_local(engine, LocalArchive(root), UUID(keys["issuer_id"]))
    assert report.checked == len(records) and not report.findings and not report.unexpected_files
    assert {str(identifier): entry.sha256 for identifier, entry in report.evidence.items()} == {
        record["id"]: record["sha256"] for record in records
    }


@pytest.mark.parametrize(
    "contact", [{"name": "Anna"}, {"email": "a@example.org"}, {"phone": "+49 30 123"}]
)
def test_einzelne_kontaktangaben_sind_zulaessig(accounting_api, invoice, contact) -> None:
    client, keys, _ = accounting_api
    token = keys["first"]
    profile = client.patch(
        "/v1/issuer", headers=auth(token) | {"X-Issuer-Version": "1"}, json={"contact": contact}
    )
    assert profile.status_code == 200, profile.text
    assert profile.json()["profile"]["contact"] == contact
    payload = invoice | {"customer": invoice["customer"] | {"contact": contact}}
    record = issue(client, token, payload, "einzelkontakt")
    _, xml = _original(client, token, record)
    assert _contact(xml, "Seller") == _contact(xml, "Buyer") == contact


@pytest.mark.parametrize("contact", [{}, {"name": None}, {"email": "ungueltig"}, {"extra": "x"}])
def test_ungueltige_kontakte_aendern_weder_profil_noch_belegbestand(
    accounting_api, invoice, contact
) -> None:
    client, keys, _ = accounting_api
    token = keys["first"]
    before = client.get("/v1/issuer", headers=auth(token)).json()
    profile = client.patch(
        "/v1/issuer", headers=auth(token) | {"X-Issuer-Version": "1"}, json={"contact": contact}
    )
    assert profile.status_code == 422
    assert client.get("/v1/issuer", headers=auth(token)).json() == before
    for payload in (
        invoice | {"seller_contact": contact},
        invoice | {"customer": invoice["customer"] | {"contact": contact}},
    ):
        response = client.post("/v1/invoices", headers=auth(token, "ungueltig"), json=payload)
        assert response.status_code == 422
        if "seller_contact" in payload and "email" in contact:
            assert response.json()["field"] == "body.seller_contact.Contact.email"
    assert client.get("/v1/invoices", headers=auth(token)).json()["items"] == []
