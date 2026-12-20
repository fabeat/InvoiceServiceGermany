"""Regression tests for leased invoice processing and archive recovery."""

from datetime import date
from hashlib import sha256
from pathlib import Path
from subprocess import TimeoutExpired
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import jobs, ledger
from invoices.archive import ArchiveError, LocalArchive
from invoices.archive_settings import freeze_archive
from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, Preview
from invoices.database import migrate
from invoices.documents import finalize
from invoices.documents.cii import build_xml
from invoices.documents.validation import embedded_xml
from invoices.persistence import Counter, Event, Invoice, create_issuer
from invoices.persistence.archiving import change_setting, lock_issuer, read_setting
from invoices.service import prepare_preview

PDF = b"%PDF-1.7\nSynthetic validated invoice\n%%EOF"


@pytest.fixture
def prepared(engine: Engine, examples: Path, monkeypatch: pytest.MonkeyPatch) -> Preview:
    # P3 fixtures simulate the revision that could still render legacy reservations.
    monkeypatch.setattr("invoices.domain.calculation.TAX_RULE_REVISION", "de-1")
    profile = Issuer.model_validate_json((examples / "issuer.json").read_text())
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_text())
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
    return prepare_preview(request, issuer, date(2026, 12, 17))


def seed_p3(
    engine: Engine, prepared: Preview, archive: LocalArchive, pdf: bytes | None = None
) -> UUID:
    snapshot = IssuanceSnapshot(**dict(prepared), number="RE-2026-000001")
    with Session(engine) as session, session.begin():
        lock_issuer(session, prepared.issuer.issuer_id)
        if pdf is not None:
            freeze_archive(session, prepared.issuer.issuer_id, archive)
        session.add(Counter(issuer_id=prepared.issuer.issuer_id, year=2026, value=1))
        row = Invoice(
            issuer_id=prepared.issuer.issuer_id,
            issue_date=prepared.issue_date,
            number=snapshot.number,
            reference=prepared.request.external_reference,
            operation_key=ledger.operation_digest("test-key"),
            request_hash="a" * 64,
            status="reserved",
            rules=ledger.rule_version(prepared).removesuffix(" / tax de-1"),
            link_active=1,
            snapshot=snapshot.model_dump_json().encode(),
            logo=prepared.issuer.logo,
        )
        session.add(row)
        session.flush()
        ledger.record(session, row, "reserved", "test")
        session.flush()
        if pdf is not None:
            row.pdf = pdf
            row.digest = sha256(pdf).hexdigest()
            ledger.record(session, row, "validated", "worker")
            session.flush()
            row.status = "archive_pending"
            ledger.record(session, row, "archive_pending", "worker")
        session.flush()
        return row.id


@pytest.fixture
def reserved(engine: Engine, prepared: Preview, archive: LocalArchive) -> tuple[UUID, UUID]:
    return prepared.issuer.issuer_id, seed_p3(engine, prepared, archive)


@pytest.fixture
def archive(tmp_path: Path) -> LocalArchive:
    return LocalArchive(tmp_path.resolve() / "archive")


@pytest.fixture
def documents(monkeypatch: pytest.MonkeyPatch) -> Mock:
    render = Mock(return_value=b"synthetic rendered PDF")
    monkeypatch.setattr(finalize, "render_invoice", render)
    monkeypatch.setattr(finalize, "build_xml", Mock(return_value=b"synthetic XML"))
    monkeypatch.setattr(finalize.validation, "assemble", Mock(return_value=PDF))
    monkeypatch.setattr(finalize.validation, "check_pdfa", Mock())
    monkeypatch.setattr(jobs, "time", lambda: 1000)
    return render


def invoice_row(engine: Engine, invoice: UUID) -> Invoice:
    with Session(engine) as session:
        row = session.query(Invoice).filter_by(id=invoice).one()
        _ = row.pdf
        _ = row.logo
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
    assert not jobs._finish(engine, old, pdf=b"stale", archive=archive)
    assert jobs._finish(engine, current, pdf=PDF, archive=archive)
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
    monkeypatch.setattr(finalize.validation, "check_pdfa", Mock(side_effect=failure))
    jobs.process(engine, archive, *reserved)
    row = invoice_row(engine, reserved[1])
    assert (row.status, row.error, row.pdf) == (status, code, None)
    assert row.lease is None
    assert row.available_at == 1030
    assert not archive.root.exists()
    documents.assert_called_once()
    with Session(engine) as session, session.begin():
        setting = change_setting(session, reserved[0], "disabled", 1)
        assert (setting.mode, setting.version, setting.target) == ("disabled", 2, None)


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
    assert claim is not None and jobs._finish(engine, claim, pdf=PDF, archive=archive)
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


def test_worker_prueft_aussteller_beleg_und_lease_vor_dem_rendern(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer, invoice = reserved
    job = jobs._claim(engine, issuer, invoice)
    assert job is not None
    monkeypatch.setattr(jobs, "_claim", Mock(return_value=job))
    jobs.process(engine, archive, uuid4(), invoice)
    jobs.process(engine, archive, issuer, uuid4())
    with Session(engine) as session, session.begin():
        row = session.get_one(Invoice, job.sequence)
        row.lease = uuid4()
    jobs.process(engine, archive, issuer, invoice)
    documents.assert_not_called()
    assert invoice_row(engine, invoice).status == "reserved"
    assert not archive.root.exists()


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
    with Session(engine) as session:
        assert read_setting(session, issuer).target is None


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


def _events(engine: Engine, invoice: UUID) -> list[tuple[str, str, str]]:
    with Session(engine) as session:
        return [
            (event.action, event.actor, event.checksum)
            for event in session.scalars(
                select(Event)
                .join(Invoice, Invoice.sequence == Event.invoice_sequence)
                .where(Invoice.id == invoice)
                .order_by(Event.id)
            )
        ]


@pytest.mark.parametrize("status", ["archive_pending", "reserved"])
def test_erneute_pdf_ablage_aendert_das_original_und_den_auftrag_nicht(
    engine: Engine, reserved: tuple[UUID, UUID], archive: LocalArchive, status: str
) -> None:
    issuer, invoice = reserved
    claim = jobs._claim(engine, issuer, invoice)
    assert claim is not None and jobs._finish(engine, claim, pdf=PDF, archive=archive)
    with Session(engine) as session, session.begin():
        row = session.query(Invoice).filter_by(id=invoice).one()
        row.status = status
        row.error = "archive_failed"
    before = invoice_row(engine, invoice)
    events = _events(engine, invoice)

    assert not jobs._finish(engine, claim, pdf=b"replacement PDF", error="validation_failed")

    after = invoice_row(engine, invoice)
    assert (
        after.status,
        after.pdf,
        after.digest,
        after.error,
        after.lease,
        after.available_at,
    ) == (
        before.status,
        PDF,
        sha256(PDF).hexdigest(),
        before.error,
        before.lease,
        before.available_at,
    )
    assert _events(engine, invoice) == events
    assert not archive.root.exists()


def test_pdf_ablage_aus_unzulaessigem_status_hat_keine_nebenwirkungen(
    engine: Engine, reserved: tuple[UUID, UUID], archive: LocalArchive
) -> None:
    issuer, invoice = reserved
    claim = jobs._claim(engine, issuer, invoice)
    assert claim is not None
    with Session(engine) as session, session.begin():
        row = session.query(Invoice).filter_by(id=invoice).one()
        row.status = "issued"
        row.error = "archive_failed"
    before = invoice_row(engine, invoice)
    events = _events(engine, invoice)

    assert not jobs._finish(engine, claim, pdf=PDF, error="validation_failed", archive=archive)

    after = invoice_row(engine, invoice)
    assert (
        after.status,
        after.pdf,
        after.digest,
        after.error,
        after.lease,
        after.available_at,
    ) == (
        "issued",
        None,
        None,
        before.error,
        before.lease,
        before.available_at,
    )
    assert _events(engine, invoice) == events
    assert not archive.root.exists()
    with Session(engine) as session:
        assert read_setting(session, issuer).target is None


def test_p3_reservierung_uebersteht_umstellung_und_wird_fortgesetzt(
    engine: Engine, reserved: tuple[UUID, UUID], archive: LocalArchive, documents: Mock
) -> None:
    issuer, invoice = reserved
    before = invoice_row(engine, invoice)
    events = _events(engine, invoice)
    assert [event[0] for event in events] == ["reserved"]
    with Session(engine) as session:
        assert read_setting(session, issuer).target is None

    # P3 already uses revision 0002. P4.1 upgrades it in place without rewriting rows.
    migrate(engine)
    migrate(engine, check=True)
    after = invoice_row(engine, invoice)
    assert (after.number, after.snapshot, after.rules, after.status) == (
        before.number,
        before.snapshot,
        before.rules,
        "reserved",
    )
    assert _events(engine, invoice) == events
    jobs.recover(engine, archive)
    row = invoice_row(engine, invoice)
    assert (row.number, row.status, row.pdf) == ("RE-2026-000001", "issued", PDF)
    assert row.digest is not None
    assert row.digest == sha256(PDF).hexdigest()
    assert archive.read(issuer, invoice, row.digest) == PDF
    with Session(engine) as session:
        assert read_setting(session, issuer).target == str(archive.root.absolute())
    assert [event[0] for event in _events(engine, invoice)] == [
        "reserved",
        "validated",
        "archive_pending",
        "issued",
    ]
    documents.assert_called_once()


def test_p3_geprueftes_original_bleibt_bei_umstellung_und_retry_bytegleich(
    engine: Engine, prepared: Preview, archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = IssuanceSnapshot(**dict(prepared), number="RE-2026-000001")
    # Exercise the real hybrid assembly and XML checks without requiring veraPDF in unit tests.
    monkeypatch.setattr(finalize.validation, "check_pdfa", Mock())
    pdf = finalize.validated_pdf(snapshot)
    assert embedded_xml(pdf) == build_xml(snapshot)
    invoice = seed_p3(engine, prepared, archive, pdf)
    issuer = prepared.issuer.issuer_id
    digest = sha256(pdf).hexdigest()
    archive.store(issuer, invoice, pdf)
    before = invoice_row(engine, invoice)
    events = _events(engine, invoice)
    with Session(engine) as session:
        assert read_setting(session, issuer).target == str(archive.root.absolute())
    render = Mock(side_effect=AssertionError("A saved original must not be rendered again"))
    monkeypatch.setattr(jobs, "validated_pdf", render)

    migrate(engine)
    migrate(engine, check=True)
    after = invoice_row(engine, invoice)
    assert (after.pdf, after.digest, after.snapshot, after.status) == (
        pdf,
        digest,
        before.snapshot,
        "archive_pending",
    )
    assert _events(engine, invoice) == events
    jobs.recover(engine, archive)
    row = invoice_row(engine, invoice)
    assert (row.status, row.pdf, row.digest) == ("issued", pdf, digest)
    assert archive.read(issuer, invoice, digest) == pdf
    render.assert_not_called()


def test_p3_reservierung_mit_deaktiviertem_archiv_wird_ohne_archivjob_ausgegeben(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
) -> None:
    issuer, invoice = reserved
    with Session(engine) as session, session.begin():
        change_setting(session, issuer, "disabled", 1)

    jobs.recover(engine, archive)

    row = invoice_row(engine, invoice)
    assert (row.status, row.pdf, row.digest, row.lease) == (
        "issued",
        PDF,
        sha256(PDF).hexdigest(),
        None,
    )
    assert [event[0] for event in _events(engine, invoice)] == ["reserved", "validated", "issued"]
    with Session(engine) as session:
        assert read_setting(session, issuer).target == "disabled"
        assert session.scalar(select(Invoice).where(Invoice.status.in_(jobs.ACTIVE))) is None
    assert not archive.root.exists()
    documents.assert_called_once()


def test_fehlgeschlagene_p3_nummer_wird_nie_wieder_vergeben(
    engine: Engine,
    prepared: Preview,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents.side_effect = ValueError("Synthetic validation failure")
    jobs.recover(engine, archive)
    failed = invoice_row(engine, reserved[1])
    assert (failed.number, failed.status, failed.link_active) == ("RE-2026-000001", "failed", None)
    render = Mock(return_value=PDF)
    monkeypatch.setattr(ledger, "validated_pdf", render)
    assert (
        ledger.issue(engine, prepared, ledger.operation_digest("test-key"), "a" * 64, "test")
        == (reserved[1])
    )
    render.assert_not_called()
    next_id = ledger.issue(
        engine, prepared, ledger.operation_digest("new-key"), "b" * 64, "test", archive=archive
    )
    assert invoice_row(engine, next_id).number == "RE-2026-000002"
    assert invoice_row(engine, reserved[1]).status == "failed"
    render.assert_called_once()


def test_archivauftrag_ohne_original_scheitert_geschlossen(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, invoice = reserved
    with Session(engine) as session, session.begin():
        row = session.query(Invoice).filter_by(id=invoice).one()
        row.status = "archive_pending"
        row.digest = sha256(PDF).hexdigest()
    store = Mock()
    monkeypatch.setattr(archive, "store", store)
    jobs.recover(engine, archive)
    row = invoice_row(engine, invoice)
    assert (row.status, row.error, row.pdf, row.lease) == (
        "archive_pending",
        "archive_failed",
        None,
        None,
    )
    assert row.available_at == 1030
    monkeypatch.setattr(jobs, "time", lambda: 1031)
    jobs.recover(engine, archive)
    assert invoice_row(engine, invoice).status == "archive_pending"
    documents.assert_not_called()
    store.assert_not_called()
    assert not archive.root.exists()


def test_p3_reservierung_mit_neuen_steuerregeln_wird_nicht_gerendert(
    engine: Engine,
    reserved: tuple[UUID, UUID],
    archive: LocalArchive,
    documents: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("invoices.domain.calculation.TAX_RULE_REVISION", "de-2")
    jobs.recover(engine, archive)
    row = invoice_row(engine, reserved[1])
    assert (row.status, row.error, row.pdf) == ("failed", "rule_version_changed", None)
    documents.assert_not_called()


def test_deaktiviert_ohne_job_und_nur_mit_passender_pruefsumme(
    engine: Engine, prepared: Preview, archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    from invoices.routes import download

    issuer = prepared.issuer
    with Session(engine) as session, session.begin():
        change_setting(session, issuer.issuer_id, "disabled", 1)
    monkeypatch.setattr(ledger, "validated_pdf", lambda _: PDF)
    invoice = ledger.issue(engine, prepared, "key", "a" * 64, "test", archive=archive)
    assert [entry[0] for entry in _events(engine, invoice)] == ["validated", "issued"]
    with Session(engine) as session, session.begin():
        assert session.scalar(select(Invoice).where(Invoice.status.in_(jobs.ACTIVE))) is None
        ledger.find(session, issuer.issuer_id, invoice).pdf = b"corrupt"
    with pytest.raises(ArchiveError):
        download(engine, archive, invoice, issuer, "pdf")
    assert not archive.root.exists()
