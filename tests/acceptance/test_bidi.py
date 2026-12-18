"""Verify that unsupported bidirectional text never reserves an invoice number."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer


@pytest.mark.parametrize("vorlage", ["classic", "modern", "minimal", "plain"])
def test_bidirektionaler_text_verbraucht_keine_nummer(
    vorlage: str, engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    issuer = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        created = create_issuer(session, issuer)
        token = issue_key(session, created.issuer_id, SCOPES)
    invoice = json.loads((examples / "invoice.json").read_text())
    invoice["template"]["id"] = vorlage
    invoice["customer"]["name"] = "Müller & Töchter"
    invoice["lines"][0]["description"] = "Beratung für Qualität"
    auth = {"X-API-Key": token}
    with TestClient(create_app(engine, archive_root=tmp_path)) as client:
        for field in ("name", "description", "reference"):
            bad = json.loads(json.dumps(invoice))
            if field == "name":
                bad["customer"]["name"] = "שָׁלוֹם"
            elif field == "description":
                bad["lines"][0]["description"] = "مرحبا"
            else:
                bad["external_reference"] = "Auftrag\u200e42"
            for path, headers in (
                ("/v1/invoices/preview", auth),
                ("/v1/invoices", auth | {"Idempotency-Key": field}),
            ):
                response = client.post(path, json=bad, headers=headers)
                assert response.status_code == 422, response.text
                assert response.json()["code"] == "unsupported_glyph"
                assert "שָׁלוֹם" not in response.text and "مرحبا" not in response.text
        assert client.get("/v1/invoices", headers=auth).json()["items"] == []
        assert client.post("/v1/invoices/preview", json=invoice, headers=auth).status_code == 200
        first = client.post(
            "/v1/invoices", json=invoice, headers=auth | {"Idempotency-Key": "first"}
        )
        assert first.status_code == 200, first.text
        assert first.json()["number"].endswith("-000001")
        cancellation = client.post(
            f"/v1/invoices/{first.json()['id']}/cancellations",
            json={"reason": "שָׁלוֹם"},
            headers=auth | {"Idempotency-Key": "cancel"},
        )
        assert cancellation.status_code == 422, cancellation.text
        assert cancellation.json()["code"] == "unsupported_glyph"
        second = client.post(
            "/v1/invoices", json=invoice, headers=auth | {"Idempotency-Key": "second"}
        )
        assert second.status_code == 200, second.text
        assert second.json()["number"].endswith("-000002")
