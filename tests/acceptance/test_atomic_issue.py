from datetime import date
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import issuance, jobs, ledger
from invoices.archive import LocalArchive
from invoices.contracts import Issuer, IssueRequest
from invoices.persistence import Counter, Event, Invoice, create_issuer, update_issuer


def test_abbruch_nach_commit_erhaelt_das_original(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    request = IssueRequest.model_validate_json((examples / "invoice.json").read_bytes())
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
    archive = LocalArchive(tmp_path.resolve() / "archive")
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "process", Mock(side_effect=RuntimeError("crash")))
        with pytest.raises(RuntimeError, match="crash"):
            issuance.submit(engine, archive, issuer, "actor", "key", request, date(2026, 12, 31))
    with Session(engine) as session, session.begin():
        row = session.scalars(select(Invoice)).one()
        pdf, digest, document_id = row.pdf, row.digest, row.id
        assert pdf and digest is not None and digest == sha256(pdf).hexdigest()
        assert row.status == "archive_pending"
        assert session.scalars(select(Event.action).order_by(Event.id)).all() == [
            "validated",
            "archive_pending",
        ]
        changed = update_issuer(session, issuer.issuer_id, 1, profile, b"changed logo")
    assert not archive.root.exists()
    assert ledger.issued_operation(engine, issuer.issuer_id, "actor", "key") == document_id

    unexpected = Mock(side_effect=AssertionError("Stored originals must not be regenerated"))
    monkeypatch.setattr(ledger, "validated_pdf", unexpected)
    monkeypatch.setattr(ledger, "rule_version", unexpected)
    monkeypatch.setattr(jobs, "validated_pdf", unexpected)
    jobs.recover(engine, archive)
    result = issuance.submit(engine, archive, changed, "actor", "key", request, date(2027, 1, 1))
    assert result.id == document_id and result.status == "issued" and result.sha256 == digest
    assert archive.read(issuer.issuer_id, document_id, digest) == pdf
    with Session(engine) as session:
        assert session.scalars(select(Counter.value)).all() == [1]
        assert session.scalars(select(Invoice.number)).all() == ["RE-2026-000001"]
    unexpected.assert_not_called()


@pytest.mark.parametrize("unavailable", [True, False])
def test_instabile_vorlage_verbraucht_keine_nummer(
    ui, invoice, engine: Engine, monkeypatch: pytest.MonkeyPatch, unavailable: bool
) -> None:
    client, tokens = ui
    headers = {"X-API-Key": tokens["first"], "Idempotency-Key": "test"}
    with monkeypatch.context() as patch:
        changing = Mock(side_effect=OSError("private") if unavailable else map(str, range(100)))
        patch.setattr(ledger, "rule_version", changing)
        patch.setattr(ledger, "validated_pdf", Mock(return_value=b"uncommitted"))
        response = client.post("/v1/invoices", headers=headers, json=invoice)
    assert response.status_code == 503 and response.headers["Retry-After"] == "5"
    assert response.json()["code"] == ("validator_unavailable" if unavailable else "issuance_busy")
    assert "private" not in response.text
    with Session(engine) as session:
        for model in (Invoice, Event, Counter):
            assert session.scalar(select(model)) is None
    response = client.post("/v1/invoices", headers=headers, json=invoice)
    assert response.status_code == 200 and response.json()["number"].endswith("-000001")
