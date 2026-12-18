"""Prüft die Wiederholung einer vor der Umstellung bestätigten P3-Vorschau."""

from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import issuance, jobs, ledger
from invoices.api import create_app
from invoices.contracts import InvoiceRequest, Issuer
from invoices.database import SCOPES, issue_key
from invoices.documents import template_hash
from invoices.persistence import Counter, Invoice, create_issuer, update_issuer
from invoices.service import prepare_preview


@pytest.mark.parametrize("stored", [False, True], ids=["vor-commit", "nach-commit"])
def test_p3_auftrag_nach_verlorener_antwort(
    engine: Engine,
    examples: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored: bool,
) -> None:
    today = date(2026, 12, 18)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    invoice = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    logo = BytesIO()
    Image.new("RGBA", (20, 10), (12, 72, 110, 255)).save(logo, format="PNG")
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
        issuer = update_issuer(session, issuer.issuer_id, 1, profile, logo.getvalue())
        token = issue_key(session, issuer.issuer_id, SCOPES)

    prepared = prepare_preview(invoice, issuer, today)
    # P3 included the logo digest and the selected template's hash in the approval.
    digest = sha256(prepared.model_dump_json().encode())
    digest.update(sha256(prepared.issuer.logo or b"").digest())
    digest.update(template_hash(prepared.request.template.id).encode())
    old_fingerprint = digest.hexdigest()

    monkeypatch.setattr("invoices.routes.berlin_today", lambda: today)
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    headers = {
        "X-API-Key": token,
        "Idempotency-Key": "p3-auftrag",
        "X-Preview-Fingerprint": old_fingerprint,
    }
    payload = invoice.model_dump(mode="json")
    prior: tuple[UUID, bytes, str] | None = None
    unexpected = Mock(side_effect=AssertionError("Stored originals must not be rendered"))
    with TestClient(create_app(engine, archive_root=tmp_path)) as client:
        if stored:
            # Accept the authentic P3 fingerprint for the first submission only.
            # Simulate a lost response after the transaction and before archiving.
            with monkeypatch.context() as legacy:
                legacy.setattr(issuance, "fingerprint", lambda _: old_fingerprint)
                legacy.setattr(jobs, "process", Mock(side_effect=RuntimeError("response lost")))
                with pytest.raises(RuntimeError, match="response lost"):
                    client.post("/v1/invoices", json=payload, headers=headers)
            with Session(engine) as session, session.begin():
                row = session.scalars(select(Invoice)).one()
                assert row.status == "archive_pending" and row.pdf and row.digest
                prior = (row.id, row.pdf, row.digest)
                update_issuer(
                    session, issuer.issuer_id, 2, profile.model_copy(update={"name": "Neu"}), None
                )
            monkeypatch.setattr(ledger, "validated_pdf", unexpected)

        retry = client.post("/v1/invoices", json=payload, headers=headers)
        if prior is not None:
            invoice_id, pdf, pdf_hash = prior
            assert retry.status_code == 200, retry.text
            assert retry.json()["id"] == str(invoice_id)
            assert retry.json()["sha256"] == pdf_hash
            original = client.get(f"/v1/invoices/{invoice_id}/pdf", headers={"X-API-Key": token})
            assert original.status_code == 200 and original.content == pdf
            unexpected.assert_not_called()
        else:
            assert retry.status_code == 409 and retry.json()["code"] == "invoice_conflict"
            with Session(engine) as session:
                assert session.scalar(select(Invoice)) is None
                assert session.scalar(select(Counter)) is None

        preview = client.post("/v1/invoices/preview", json=payload, headers={"X-API-Key": token})
        assert preview.status_code == 200
        fresh = preview.headers["x-preview-fingerprint"]
        assert fresh != old_fingerprint
        # A fresh approval keeps the key and target, so a hidden prior commit
        # cannot turn a retry into a second invoice.
        confirmed = client.post(
            "/v1/invoices", json=payload, headers=headers | {"X-Preview-Fingerprint": fresh}
        )
        if stored:
            assert confirmed.status_code == 409
        else:
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["number"].endswith("-000001")
        with Session(engine) as session:
            assert len(session.scalars(select(Invoice)).all()) == 1
            assert session.scalars(select(Counter.value)).all() == [1]
