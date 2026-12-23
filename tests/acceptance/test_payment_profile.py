"""Exercise payment profile changes through the public API and issuer UI."""

from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from .ui_client import post_headers, proxy

OLD_IBAN = "DE36000000000000000000"
NEW_IBAN = "DE09000000000000000001"
OLD_BIC = "TESTDEFF"
NEW_BIC = "DEMODEFFXXX"
OLD_BANK = "Beispielbank Alt"
NEW_BANK = "Beispielbank Neu"


def _auth(token: str, **headers: str) -> dict[str, str]:
    return {"X-API-Key": token, **headers}


def _profile(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get("/v1/issuer", headers=_auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def _change(client: TestClient, token: str, version: int, **changes: Any):
    return client.patch(
        "/v1/issuer", headers=_auth(token, **{"X-Issuer-Version": str(version)}), json=changes
    )


def _issue(client: TestClient, token: str, invoice: dict[str, Any], key: str) -> dict[str, Any]:
    response = client.post(
        "/v1/invoices", headers=_auth(token, **{"Idempotency-Key": key}), json=invoice
    )
    assert response.status_code == 200, response.text
    return response.json()


def _original(client: TestClient, token: str, record: dict[str, Any]) -> tuple[bytes, bytes]:
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=_auth(token))
    xml = client.get(path + "/xml", headers=_auth(token))
    assert pdf.status_code == xml.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert PdfReader(BytesIO(pdf.content)).attachments["factur-x.xml"] == [xml.content]
    return pdf.content, xml.content


def _pdf_text(pdf: bytes) -> str:
    return " ".join(" ".join(page.extract_text().split()) for page in PdfReader(BytesIO(pdf)).pages)


def _payment(xml: bytes) -> tuple[str | None, str | None]:
    root = ET.fromstring(xml)
    return (
        root.findtext(".//{*}PayeePartyCreditorFinancialAccount/{*}IBANID"),
        root.findtext(".//{*}PayeeSpecifiedCreditorFinancialInstitution/{*}BICID"),
    )


class _ProfileInputs(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inputs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        name = attributes.get("name")
        if tag == "input" and name:
            self.inputs[name] = attributes.get("value") or ""


def test_zahlungsdaten_sind_optional_und_einzeln_entfernbar(ui) -> None:
    client, keys = ui
    first, second = keys["first"], keys["second"]
    initial = _profile(client, first)
    other = _profile(client, second)
    assert all(initial["profile"].get(field) is None for field in ("iban", "bic", "bank_name"))

    changed = _change(
        client, first, 1, iban=OLD_IBAN, bic=OLD_BIC.lower(), bank_name="  " + "N" * 160 + "  "
    )
    assert changed.status_code == 200, changed.text
    profile = changed.json()["profile"]
    assert (profile["iban"], profile["bic"], profile["bank_name"]) == (OLD_IBAN, OLD_BIC, "N" * 160)
    assert _profile(client, second) == other

    changed = _change(client, first, 2, bank_name=None)
    assert changed.status_code == 200, changed.text
    profile = changed.json()["profile"]
    assert (profile["iban"], profile["bic"], profile.get("bank_name")) == (OLD_IBAN, OLD_BIC, None)
    changed = _change(client, first, 3, bic=None)
    assert changed.status_code == 200, changed.text
    assert changed.json()["profile"]["iban"] == OLD_IBAN
    assert changed.json()["profile"].get("bic") is None
    changed = _change(client, first, 4, iban=None)
    assert changed.status_code == 200, changed.text
    assert all(
        changed.json()["profile"].get(field) is None for field in ("iban", "bic", "bank_name")
    )
    assert _profile(client, second) == other


@pytest.mark.parametrize(
    "changes",
    [
        {"bic": OLD_BIC},
        {"bank_name": OLD_BANK},
        {"iban": OLD_IBAN, "bic": "TESTDEFGX"},
        {"iban": OLD_IBAN, "bic": "TESTDEFGXX"},
        {"iban": OLD_IBAN, "bic": "TESTDEFFXXXX"},
        {"iban": OLD_IBAN, "bic": "TESTD3FF"},
        {"iban": OLD_IBAN, "bank_name": "N" * 161},
        {"iban": OLD_IBAN, "bank_name": "   "},
        {"iban": "DE00000000000000000000", "bic": OLD_BIC},
    ],
)
def test_ungueltige_zahlungsdaten_aendern_das_profil_nicht(ui, changes) -> None:
    client, keys = ui
    first = keys["first"]
    before = _profile(client, first)
    response = _change(client, first, before["version"], **changes)
    assert response.status_code == 422, response.text
    assert _profile(client, first) == before


def test_iban_kann_nur_ohne_verbleibende_bankdaten_entfernt_werden(ui) -> None:
    client, keys = ui
    first = keys["first"]
    changed = _change(client, first, 1, iban=OLD_IBAN, bic=OLD_BIC, bank_name=OLD_BANK)
    assert changed.status_code == 200, changed.text
    before = _profile(client, first)
    for changes in ({"iban": None}, {"iban": None, "bic": None}, {"iban": None, "bank_name": None}):
        response = _change(client, first, before["version"], **changes)
        assert response.status_code == 422, response.text
        assert response.json()["field"] == "body.iban"
        assert "BIC und Bankname" in response.json()["message"]
        assert _profile(client, first) == before
    removed = _change(client, first, before["version"], iban=None, bic=None, bank_name=None)
    assert removed.status_code == 200, removed.text
    assert all(
        removed.json()["profile"].get(field) is None for field in ("iban", "bic", "bank_name")
    )


def test_zahlungsdaten_erscheinen_nur_in_neuen_belegen(ui, invoice) -> None:
    client, keys = ui
    first, second = keys["first"], keys["second"]
    changed = _change(client, first, 1, iban=OLD_IBAN, bic=OLD_BIC, bank_name=OLD_BANK)
    assert changed.status_code == 200, changed.text
    original = _issue(client, first, invoice, "alt")
    original_bytes = _original(client, first, original)
    assert _payment(original_bytes[1]) == (OLD_IBAN, OLD_BIC)
    assert OLD_BANK in _pdf_text(original_bytes[0]) and OLD_BIC in _pdf_text(original_bytes[0])
    preview = client.post("/v1/invoices/preview", headers=_auth(first), json=invoice)
    assert preview.status_code == 200

    changed = _change(client, first, 2, iban=NEW_IBAN, bic=NEW_BIC, bank_name=NEW_BANK)
    assert changed.status_code == 200, changed.text
    stale = client.post(
        "/v1/invoices",
        headers=_auth(
            first,
            **{
                "Idempotency-Key": "veraltet",
                "X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"],
            },
        ),
        json=invoice,
    )
    assert stale.status_code == 409, stale.text

    for template in ("classic", "modern", "minimal", "plain"):
        record = _issue(client, first, invoice | {"template": {"id": template}}, template)
        pdf, xml = _original(client, first, record)
        text = _pdf_text(pdf)
        assert all(value in text for value in (NEW_IBAN, NEW_BIC, NEW_BANK))
        assert OLD_BIC not in text and OLD_BANK not in text
        assert _payment(xml) == (NEW_IBAN, NEW_BIC)
        for extension in ("pdf", "xml"):
            path = f"/v1/invoices/{record['id']}/{extension}"
            assert client.get(path, headers=_auth(second)).status_code == 404
            assert (
                client.get(path.replace("/v1/", "/ui/"), headers=proxy("owner-b")).status_code
                == 404
            )

    removed = _change(client, first, 3, iban=None, bic=None, bank_name=None)
    assert removed.status_code == 200, removed.text
    assert _original(client, first, original) == original_bytes
    for extension, content in zip(("pdf", "xml"), original_bytes, strict=True):
        path = f"/ui/invoices/{original['id']}/{extension}"
        own = client.get(path, headers=proxy("owner-a"))
        assert own.status_code == 200 and own.content == content
        assert client.get(path, headers=proxy("owner-b")).status_code == 404
    retried = _issue(client, first, invoice, "alt")
    assert retried == original


def test_zahlungsdaten_im_ui_sind_ausstellergebunden_und_geschuetzt(ui) -> None:
    client, keys = ui
    first, second = keys["first"], keys["second"]
    other = _profile(client, second)
    headers = post_headers(client, "owner-a") | {"X-Issuer-Version": "1"}
    for subject in ("user-123", "disabled-a", "viewer-123"):
        assert client.get("/ui/issuer", headers=proxy(subject)).status_code == 403
        denied = post_headers(client, subject) | {"X-Issuer-Version": "1"}
        assert client.post("/ui/issuer", headers=denied, json={"iban": OLD_IBAN}).status_code == 403
    denied = {key: value for key, value in headers.items() if key != "X-CSRF-Token"}
    assert client.post("/ui/issuer", headers=denied, json={"iban": OLD_IBAN}).status_code == 403

    saved = client.post(
        "/ui/issuer",
        headers=headers,
        json={"iban": OLD_IBAN, "bic": OLD_BIC, "bank_name": OLD_BANK},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == _profile(client, first)
    assert _profile(client, second) == other
    page = client.get("/ui/issuer", headers=proxy("owner-a"))
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert all(label in page.text for label in ("Zahlungsdaten", "IBAN", "BIC", "Bankname"))
    inputs = _ProfileInputs()
    inputs.feed(page.text)
    assert {field: inputs.inputs[field] for field in ("iban", "bic", "bank_name")} == {
        "iban": OLD_IBAN,
        "bic": OLD_BIC,
        "bank_name": OLD_BANK,
    }
    other_page = client.get("/ui/issuer", headers=proxy("owner-b"))
    assert other_page.status_code == 200
    assert all(value not in other_page.text for value in (OLD_IBAN, OLD_BIC, OLD_BANK))
    stale = client.post("/ui/issuer", headers=headers, json={"bank_name": None})
    assert stale.status_code == 409 and stale.json()["code"] == "issuer_changed"
    removed = client.post(
        "/ui/issuer",
        headers=headers | {"X-Issuer-Version": "2"},
        json={"bic": None, "bank_name": None},
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["profile"]["iban"] == OLD_IBAN
    assert all(removed.json()["profile"].get(field) is None for field in ("bic", "bank_name"))


@pytest.mark.parametrize(
    "details",
    [{}, {"bic": OLD_BIC}, {"bank_name": OLD_BANK}],
)
def test_iban_und_weitere_bankangaben_sind_unabhaengig_optional(ui, invoice, details) -> None:
    client, keys = ui
    first = keys["first"]
    changed = _change(client, first, 1, iban=OLD_IBAN, **details)
    assert changed.status_code == 200, changed.text
    record = _issue(client, first, invoice, "optionale-angaben")
    pdf, xml = _original(client, first, record)
    text = _pdf_text(pdf)
    assert OLD_IBAN in text
    assert (OLD_BIC in text) is ("bic" in details)
    assert (OLD_BANK in text) is ("bank_name" in details)
    assert _payment(xml) == (OLD_IBAN, details.get("bic"))
