from dataclasses import dataclass
from hashlib import sha256
from time import time
from uuid import UUID, uuid4

from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from invoices.archive import ArchiveError, LocalArchive
from invoices.documents import UnsupportedGlyph
from invoices.documents.finalize import ValidationFailed, ValidatorUnavailable, validated_pdf
from invoices.ledger import record, rule_version, snapshot
from invoices.persistence import Invoice

ACTIVE = ("reserved", "archive_pending")


@dataclass(frozen=True)
class Job:
    sequence: int
    token: UUID


def _claim(db: Engine, issuer_id: UUID, invoice_id: UUID) -> Job | None:
    now = int(time())
    token = uuid4()
    with Session(db) as session, session.begin():
        session.execute(
            update(Invoice)
            .where(
                Invoice.issuer_id == issuer_id,
                Invoice.id == invoice_id,
                Invoice.status.in_(ACTIVE),
                Invoice.available_at <= now,
            )
            .values(lease=token, available_at=now + 180)
        )
        sequence = session.scalar(
            select(Invoice.sequence).where(
                Invoice.issuer_id == issuer_id, Invoice.id == invoice_id, Invoice.lease == token
            )
        )
        return Job(sequence, token) if sequence is not None else None


def _finish(
    db: Engine,
    job: Job,
    *,
    error: str | None = None,
    permanent: bool = False,
    pdf: bytes | None = None,
) -> bool:
    with Session(db) as session, session.begin():
        # The lease token fences off an earlier worker that lost ownership during I/O.
        session.execute(
            update(Invoice)
            .where(Invoice.sequence == job.sequence, Invoice.lease == job.token)
            .values(error=error)
        )
        row = session.scalar(
            select(Invoice).where(Invoice.sequence == job.sequence, Invoice.lease == job.token)
        )
        if row is None:
            return False
        if pdf is not None:
            row.pdf = pdf
            row.digest = sha256(pdf).hexdigest()
            record(session, row, "validated", "worker")
            row.status = "archive_pending"
        else:
            row.lease = None
            row.available_at = int(time()) + 30 if error else 0
            if permanent:
                row.status = "failed"
                # A NULL slot frees the unique link for a new attempt without losing the failed one.
                row.link_active = None
            elif not error:
                row.status = "issued"
        record(session, row, error or row.status, "worker")
        return True


def process(db: Engine, archive: LocalArchive, issuer_id: UUID, invoice_id: UUID) -> None:
    job = _claim(db, issuer_id, invoice_id)
    if not job:
        return
    with Session(db) as session:
        row = session.get_one(Invoice, job.sequence)
        pdf = row.pdf
        digest = row.digest
        legacy = row.status == "reserved"
        data = snapshot(row) if legacy else None
        rules = row.rules
    if pdf is None:
        # Only P3 reservations may be rendered during recovery.
        if data is None:
            _finish(db, job, error="archive_failed")
            return
        try:
            # P3 predates explicit tax revisions and used the original de-1 rules.
            if rules != rule_version(data).removesuffix(" / tax de-1"):
                _finish(db, job, error="rule_version_changed", permanent=True)
                return
            pdf = validated_pdf(data)
        except OSError, ValidatorUnavailable:
            _finish(db, job, error="validator_unavailable")
            return
        except ValidationFailed, UnsupportedGlyph:
            _finish(db, job, error="validation_failed", permanent=True)
            return
        if not _finish(db, job, pdf=pdf):
            return
        digest = sha256(pdf).hexdigest()
    try:
        if digest != sha256(pdf).hexdigest() or archive.store(issuer_id, invoice_id, pdf) != digest:
            raise ArchiveError("Hash mismatch")
    except ArchiveError:
        _finish(db, job, error="archive_failed")
        return
    _finish(db, job)


def recover(db: Engine, archive: LocalArchive) -> None:
    with Session(db) as session:
        pending = session.execute(
            select(Invoice.issuer_id, Invoice.id)
            .where(Invoice.status.in_(ACTIVE), Invoice.available_at <= int(time()))
            .order_by(Invoice.available_at, Invoice.sequence)
            .limit(10)
        ).all()
    for issuer_id, invoice_id in pending:
        process(db, archive, issuer_id, invoice_id)
