"""Verify that invoice copies are editable input only and respect the issuer boundary."""

import json
from base64 import b64decode
from datetime import date
from html.parser import HTMLParser
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from invoices.persistence import Invoice

from .test_attachments import _pdf, _post
from .ui_client import proxy


class CopyForm(HTMLParser):
    source: dict[str, Any] | None = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "form" and fields.get("id") == "invoice-form":
            assert fields["data-draft"] == "null"
            source = fields["data-copy-source"]
            assert source
            self.source = json.loads(source)


def _copy(client, record, mode="full", subject="user-123", status=200):
    response = client.get(
        "/ui/new",
        headers=proxy(subject),
        params={"source_id": record["id"], "copy_mode": mode},
    )
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    if status != 200:
        assert "data-copy-source" not in response.text
        return {}
    form = CopyForm()
    form.feed(response.text)
    assert form.source is not None
    assert form.source["number"] == record["number"]
    assert form.source["mode"] == mode
    assert set(form.source) == {"number", "mode", "invoice", "files"}
    return form.source


def _issue(client, keys, payload):
    response = client.post(
        "/v1/invoices",
        headers={"X-API-Key": keys["first"], "Idempotency-Key": "source"},
        json=payload,
    )
    assert response.status_code == 200
    return response.json()


def test_kopie_uebernimmt_nur_gewaehlte_felder_und_veraendert_kein_original(
    ui, invoice, monkeypatch
):
    client, keys = ui
    monkeypatch.setattr("invoices.ui.berlin_today", lambda: date(2027, 2, 1))
    auth = {"X-API-Key": keys["first"]}
    invoice["customer"]["contact"] = {"name": "Klara & Team", "phone": "+49 30 123"}
    invoice["seller_contact"] = {"name": "Alex"}
    invoice["lines"][0].update(unit="LS", quantity="2", discount_percent="10")
    invoice["template"] = {"id": "modern", "accent": "berry"}
    invoice["payment_terms_days"] = 21
    invoice["attachments"] = [{"id": "a1", "filename": "Reisekosten.pdf", "description": "Reise"}]
    data = _pdf("blue")
    response = _post(client, "/v1/invoices", invoice, data, auth | {"Idempotency-Key": "source"})
    assert response.status_code == 200
    source = response.json()
    path = "/v1/invoices/" + source["id"]
    before = client.get(path + "/pdf", headers=auth).content
    customer = _copy(client, source, "customer")
    empty = customer["invoice"]
    assert empty["customer"] == invoice["customer"]
    assert not customer["files"]
    assert set(empty) == {"customer", "schema_version", "currency", "service_period", "lines"}
    assert empty["service_period"] == {"start": "2027-02-01", "end": "2027-02-01"}
    assert len(empty["lines"]) == 1
    assert empty["lines"][0]["description"] == ""
    assert empty["lines"][0]["unit_net_cents"] == 0
    copied = _copy(client, source)
    full = copied["invoice"]
    for field in (
        "customer",
        "seller_contact",
        "service_period",
        "payment_terms_days",
        "template",
        "attachments",
    ):
        assert full[field] == invoice[field]
    assert (
        not {"external_reference", "email_to", "replaces_invoice_id", "number", "issue_date", "id"}
        & full.keys()
    )
    assert full["lines"][0]["discount_percent"] == "10"
    assert full["lines"][0]["quantity"] == "2"
    assert b64decode(copied["files"]["a1"], validate=True) == data
    assert client.get("/v1/drafts", headers=auth).json()["items"] == []
    saved = _post(client, "/v1/drafts", {"invoice": full}, data, auth)
    assert saved.status_code == 201
    assert saved.json()["id"] != source["id"]
    assert len(client.get("/v1/invoices", headers=auth).json()["items"]) == 1
    assert client.get(path + "/pdf", headers=auth).content == before
    assert client.get(path + "/deliveries", headers=auth).json() == []

    def missing_file(*args):
        raise ValueError("Missing embedded document")

    monkeypatch.setattr("invoices.ui.attachment_bytes", missing_file)
    _copy(client, source, status=503)
    assert _copy(client, source, "customer") == customer


def test_aussteller_rollen_und_stornobelege_begrenzen_das_kopieren(ui, invoice):
    client, keys = ui
    source = _issue(client, keys, invoice)
    for mode in ("full", "customer"):
        _copy(client, source, mode, "viewer-123", 403)
        _copy(client, source, mode, "other-123", 404)
    detail = "/ui/invoices/" + source["id"]
    assert "copy-dialog" not in client.get(detail, headers=proxy("viewer-123")).text
    canceled = client.post(
        "/v1/invoices/" + source["id"] + "/cancellations",
        headers={"X-API-Key": keys["first"], "Idempotency-Key": "cancel"},
        json={"reason": "Testkorrektur"},
    )
    assert canceled.status_code == 200
    assert "copy-dialog" in client.get(detail, headers=proxy()).text
    assert "cancel-dialog" not in client.get(detail, headers=proxy()).text
    assert _copy(client, source)["files"] == {}
    _copy(client, canceled.json(), status=409)


@pytest.mark.parametrize("state", ["archive_pending", "failed", "reserved", "mismatched"])
def test_unfertige_oder_unpassende_belege_sind_keine_kopiervorlage(ui, invoice, engine, state):
    client, keys = ui
    source = _issue(client, keys, invoice)
    with Session(engine) as session, session.begin():
        row = session.query(Invoice).filter_by(id=UUID(source["id"])).one()
        if state == "mismatched":
            data = json.loads(row.snapshot)
            data["issuer"]["issuer_id"] = str(uuid4())
            row.snapshot = json.dumps(data).encode()
        else:
            row.status = state
            if state == "failed":
                row.link_active = None
    _copy(client, source, status=503 if state == "mismatched" else 409)


def test_duplizieren_uebernimmt_aktuelle_steuerkategorie(ui, invoice):
    client, keys = ui
    invoice["lines"][0]["tax_rate"] = "reduced"
    invoice.pop("payment_terms_days")
    source = _issue(client, keys, invoice)
    changed = client.patch(
        "/v1/issuer",
        headers={"X-API-Key": keys["first"], "X-Issuer-Version": "1"},
        json={"tax_category": "small_business", "payment_terms_days": 30},
    )
    assert changed.status_code == 200
    full = _copy(client, source)["invoice"]
    assert full["payment_terms_days"] == 14
    assert full["lines"][0]["tax_category"] == "small_business"
    assert "tax_rate" not in full["lines"][0]


def test_vollkopie_unterscheidet_profilvorgabe_und_festen_positionssatz(ui, invoice):
    client, keys = ui
    auth = {"X-API-Key": keys["first"]}
    line = invoice["lines"][0] | {"quantity": "1", "unit_net_cents": 10000}
    invoice["lines"] = [line, line | {"tax_rate": "reduced"}]
    original = _issue(client, keys, invoice)
    assert original["tax_cents"] == 2600
    changed = client.patch(
        "/v1/issuer",
        headers=auth | {"X-Issuer-Version": "1"},
        json={"default_tax_rate": "7.8"},
    )
    assert changed.status_code == 200
    copied = _copy(client, original)["invoice"]
    assert "tax_rate" not in copied["lines"][0]
    assert copied["lines"][1]["tax_rate"] == "reduced"
    issued = client.post("/v1/invoices", headers=auth | {"Idempotency-Key": "second"}, json=copied)
    assert issued.status_code == 200
    assert issued.json()["tax_cents"] == 1480


def test_kopierquelle_muss_eindeutig_sein(ui):
    client, _ = ui
    identifier = str(uuid4())
    valid = f"source_id={identifier}&copy_mode=full"
    for query in (
        "copy_mode=customer",
        f"source_id={identifier}",
        f"source_id={identifier}&copy_mode=invalid",
        valid + "&copy_mode=customer",
        valid + f"&draft_id={identifier}",
        valid + f"&source_id={identifier}",
    ):
        assert client.get("/ui/new?" + query, headers=proxy()).status_code == 422
