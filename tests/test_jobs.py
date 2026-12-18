"""Regression tests for leased invoice processing and archive recovery."""

from datetime import date
from hashlib import sha256
from pathlib import Path
from subprocess import TimeoutExpired
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices import jobs, ledger
from invoices.archive import ArchiveError, LocalArchive
from invoices.contracts import InvoiceRequest, Issuer
from invoices.persistence import Invoice, create_issuer
from invoices.service import prepare_preview

PDF = b"%PDF-1.7\nSynthetic validated invoice\n%%EOF"


@pytest.fixture
def reserved(engine: Engine, examples: Path) -> tuple[UUID, UUID]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_text())
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_text())
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
    preview = prepare_preview(request, issuer, date(2026, 12, 17))
    invoice = ledger.reserve(engine, preview, "test-key", "a" * 64, "test")
    return issuer.issuer_id, invoice


@pytest.fixture
def archive(tmp_path: Path) -> LocalArchive:
    return LocalArchive(tmp_path.resolve() / "archive")


@pytest.fixture
def documents(monkeypatch: pytest.MonkeyPatch) -> Mock:
    render = Mock(return_value=b"synthetic rendered PDF")
    monkeypatch.setattr(jobs, "render_invoice", render)
    monkeypatch.setattr(jobs, "build_xml", Mock(return_value=b"synthetic XML"))
    monkeypatch.setattr(jobs.validation, "assemble", Mock(return_value=PDF))
    monkeypatch.setattr(jobs.validation, "check_pdfa", Mock())
    monkeypatch.setattr(jobs, "time", lambda: 1000)
    return render


def invoice_row(engine: Engine, invoice: UUID) -> Invoice:
    with Session(engine) as session:
        row = session.query(Invoice).filter_by(id=invoice).one()
        _ = row.pdf
        session.expunge(row)
        return row


def test_abgelaufene_lease_und_veralteter_worker_werden_getrennt(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer, invoice = reserved
    old = jobs._claim(engine, issuer, invoice)
    assert old is not None
    assert jobs._claim(engine, issuer, invoice) is None
    jobs.recover(engine, archive)
    documents.assert_not_called()

    monkeypatch.setattr(jobs, "time", lambda: 1181)
    current = jobs._claim(engine, issuer, invoice)
    assert current is not None and current.token != old.token
    assert not jobs._finish(engine, old, pdf=b"stale")
    assert jobs._finish(engine, current, pdf=PDF)
    assert invoice_row(engine, invoice).status == "archive_pending"
    assert not jobs._finish(engine, old, error="validation_failed", permanent=True)

    monkeypatch.setattr(jobs, "time", lambda: 1362)
    jobs.recover(engine, archive)
    row = invoice_row(engine, invoice)
    assert row.status == "issued" and row.error is None
    assert row.digest is not None
    assert row.digest == sha256(PDF).hexdigest()
    assert archive.read(issuer, invoice, row.digest) == PDF
    documents.assert_not_called()


def test_archiv_retry_verwendet_gesichertes_original(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer, invoice = reserved
    store = archive.store
    attempts = 0

    def timeout_after_store(issuer_id: UUID, invoice_id: UUID, pdf: bytes) -> str:
        nonlocal attempts
        attempts += 1
        digest = store(issuer_id, invoice_id, pdf)
        if attempts == 1:
            raise ArchiveError("Simulated timeout after storage")
        return digest

    monkeypatch.setattr(archive, "store", timeout_after_store)
    jobs.process(engine, archive, issuer, invoice)
    row = invoice_row(engine, invoice)
    assert (row.status, row.error, row.pdf) == ("archive_pending", "archive_failed", PDF)
    assert row.digest is not None
    assert row.digest == sha256(PDF).hexdigest()
    assert archive.read(issuer, invoice, row.digest) == PDF
    jobs.recover(engine, archive)
    assert attempts == 1

    monkeypatch.setattr(jobs, "time", lambda: 1031)
    jobs.recover(engine, archive)
    assert invoice_row(engine, invoice).status == "issued"
    assert attempts == 2
    documents.assert_called_once()


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (ValueError("private diagnostic"), "failed", "validation_failed"),
        (OSError("private diagnostic"), "reserved", "validator_unavailable"),
        (TimeoutExpired("verapdf", 90), "reserved", "validator_unavailable"),
    ],
)
def test_validierungsfehler_und_ausfall_werden_unterschieden(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    status: str,
    code: str,
) -> None:
    monkeypatch.setattr(jobs.validation, "check_pdfa", Mock(side_effect=failure))
    jobs.process(engine, archive, *reserved)
    row = invoice_row(engine, reserved[1])
    assert (row.status, row.error, row.pdf) == (status, code, None)
    assert row.lease is None
    assert row.available_at == 1030
    assert not archive.root.exists()
    documents.assert_called_once()


def test_regelwechsel_verhindert_neues_rendern(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
) -> None:
    with Session(engine) as session, session.begin():
        session.query(Invoice).filter_by(id=reserved[1]).one().rules = "old rules"
    jobs.process(engine, archive, *reserved)
    row = invoice_row(engine, reserved[1])
    assert (row.status, row.error, row.pdf) == ("failed", "rule_version_changed", None)
    documents.assert_not_called()
    assert not archive.root.exists()


def test_manipulierte_pruefsumme_verhindert_archivierung(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer, invoice = reserved
    claim = jobs._claim(engine, issuer, invoice)
    assert claim is not None and jobs._finish(engine, claim, pdf=PDF)
    with Session(engine) as session, session.begin():
        row = session.query(Invoice).filter_by(id=invoice).one()
        row.digest = "0" * 64
        row.available_at = 0
    store = Mock(return_value="0" * 64)
    monkeypatch.setattr(archive, "store", store)

    jobs.process(engine, archive, issuer, invoice)
    row = invoice_row(engine, invoice)
    assert (row.status, row.error) == ("archive_pending", "archive_failed")
    documents.assert_not_called()
    store.assert_not_called()


def test_fremder_aussteller_kann_keinen_job_uebernehmen(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
) -> None:
    jobs.process(engine, archive, uuid4(), reserved[1])
    assert invoice_row(engine, reserved[1]).status == "reserved"
    documents.assert_not_called()


def test_lease_verlust_waehrend_rendern_verhindert_speicherung(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer, invoice = reserved

    def render_after_expiry(*args: object) -> bytes:
        monkeypatch.setattr(jobs, "time", lambda: 1181)
        assert jobs._claim(engine, issuer, invoice) is not None
        return b"rendered by stale worker"

    documents.side_effect = render_after_expiry
    jobs.process(engine, archive, issuer, invoice)
    row = invoice_row(engine, invoice)
    assert (row.status, row.pdf, row.digest) == ("reserved", None, None)
    assert row.lease is not None
    assert not archive.root.exists()


def test_falsche_archivquittung_fuehrt_nicht_zur_ausgabe(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(archive, "store", Mock(return_value="0" * 64))
    jobs.process(engine, archive, *reserved)
    row = invoice_row(engine, reserved[1])
    assert (row.status, row.error, row.pdf) == ("archive_pending", "archive_failed", PDF)
    documents.assert_called_once()


def test_ausgefallene_vorlage_beendet_den_worker_nicht(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "rule_version", Mock(side_effect=FileNotFoundError()))
        jobs.recover(engine, archive)
    assert invoice_row(engine, reserved[1]).status == "reserved"
    documents.assert_not_called()
    monkeypatch.setattr(jobs, "time", lambda: 1031)
    jobs.recover(engine, archive)
    assert invoice_row(engine, reserved[1]).status == "issued"
