from datetime import date
from hashlib import sha256
from time import time
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, aliased

from invoices.archive import LocalArchive
from invoices.archive_settings import freeze_archive, local_archive
from invoices.contracts import (
    AttachmentError,
    InvoicePage,
    InvoiceView,
    IssuanceSnapshot,
    OriginalReference,
    Preview,
)
from invoices.documents import UnsupportedGlyph, template_hash
from invoices.documents.finalize import ValidationFailed, ValidatorUnavailable, validated_pdf
from invoices.domain import calculation
from invoices.outbox import queue
from invoices.persistence import Event, Invoice
from invoices.persistence.archiving import lock_issuer
from invoices.persistence.models import IssuerRecord
from invoices.persistence.numbering import candidate_number, claim_number


def rule_version(prepared: Preview) -> str:
    template = prepared.request.template.id
    return (
        f"{template}-1:{template_hash(template)} / Factur-X 1.09.2 EN16931"
        f" / tax {calculation.TAX_RULE_REVISION}"
    )


class MissingInvoice(Exception):
    pass


class BillingConflict(Exception):
    pass


def find(session: Session, issuer_id: UUID, invoice_id: UUID) -> Invoice:
    row = session.scalar(
        select(Invoice).where(Invoice.issuer_id == issuer_id, Invoice.id == invoice_id)
    )
    if row is None:
        raise MissingInvoice
    return row


def snapshot(row: Invoice) -> IssuanceSnapshot:
    frozen = IssuanceSnapshot.model_validate_json(row.snapshot)
    if row.logo is None:
        return frozen
    return frozen.model_copy(update={"issuer": frozen.issuer.model_copy(update={"logo": row.logo})})


def record(session: Session, row: Invoice, action: str, actor: str, reference: str = "") -> None:
    previous = session.scalar(
        select(Event.checksum)
        .where(Event.invoice_sequence == row.sequence)
        .order_by(Event.id.desc())
        .limit(1)
    )
    at = int(time())
    data = (
        f"{previous}|{row.id}|{row.issuer_id}|{action}|{actor}|{at}|{row.digest}|"
        f"{row.request_hash}|{row.rules}|{row.original_id}|{row.replaces_id}"
    )
    if reference:
        data += "|" + reference
    digest = sha256(data.encode() + row.snapshot + (row.logo or b"")).hexdigest()
    session.add(
        Event(invoice_sequence=row.sequence, actor=actor, at=at, action=action, checksum=digest)
    )


def _summary(row: Invoice, cancellation_id: UUID | None) -> InvoiceView:
    saved = IssuanceSnapshot.model_validate_json(row.snapshot)
    totals = saved.totals
    sign = -1 if row.original_id else 1
    return InvoiceView(
        id=row.id,
        number=row.number,
        status=row.status,
        issue_date=row.issue_date,
        reference=row.reference,
        original_id=row.original_id,
        cancellation_id=cancellation_id,
        replaces_invoice_id=row.replaces_id,
        net_cents=sign * totals.net_cents,
        tax_cents=sign * totals.tax_cents,
        gross_cents=sign * totals.gross_cents,
        sha256=row.digest,
        error=row.error,
        rules=row.rules,
        attachments=saved.request.attachments,
    )


def summaries(
    engine: Engine,
    issuer_id: UUID,
    *,
    invoice_id: UUID | None = None,
    limit: int = 50,
    cursor: int | None = None,
    number: str | None = None,
    status: str | None = None,
    reference: str | None = None,
    search: str | None = None,
    start: date | None = None,
    end: date | None = None,
) -> InvoicePage:
    credit = aliased(Invoice)
    query = (
        select(Invoice, credit.id)
        .outerjoin(
            credit,
            (credit.issuer_id == Invoice.issuer_id)
            & (credit.original_id == Invoice.id)
            & (credit.status == "issued"),
        )
        .where(Invoice.issuer_id == issuer_id)
    )
    for column, value in (
        (Invoice.id, invoice_id),
        (Invoice.number, number),
        (Invoice.status, status),
        (Invoice.reference, reference),
    ):
        if value is not None:
            query = query.where(column == value)
    if search:
        query = query.where((Invoice.number == search) | (Invoice.reference == search))
    if cursor is not None:
        query = query.where(Invoice.sequence < cursor)
    if start:
        query = query.where(Invoice.issue_date >= start)
    if end:
        query = query.where(Invoice.issue_date <= end)
    with Session(engine) as session:
        rows = session.execute(query.order_by(Invoice.sequence.desc()).limit(limit + 1)).all()
        return InvoicePage(
            items=[_summary(row, credit_id) for row, credit_id in rows[:limit]],
            next_cursor=rows[limit - 1][0].sequence if len(rows) > limit else None,
        )


def detail(engine: Engine, issuer_id: UUID, invoice_id: UUID) -> InvoiceView:
    page = summaries(engine, issuer_id, invoice_id=invoice_id)
    if not page.items:
        raise MissingInvoice
    return page.items[0]


def pending_cancellation(session: Session, issuer_id: UUID, invoice_id: UUID) -> UUID | None:
    return session.scalar(
        select(Invoice.id).where(
            Invoice.issuer_id == issuer_id,
            Invoice.original_id == invoice_id,
            Invoice.status.in_(("reserved", "archive_pending")),
        )
    )


def operation_digest(key: str) -> str:
    return sha256(key.encode()).hexdigest()


def issued_operation(db: Engine, issuer_id: UUID, actor: str, key: str) -> UUID | None:
    with Session(db) as session:
        return session.scalar(
            select(Invoice.id)
            .join(Event, Event.invoice_sequence == Invoice.sequence)
            .where(
                Invoice.issuer_id == issuer_id,
                Invoice.original_id.is_(None),
                Invoice.operation_key == operation_digest(key),
                Event.action.in_(("reserved", "validated")),
                Event.actor == actor,
            )
        )


def existing(
    session: Session, issuer_id: UUID, key: str, request_hash: str, legacy_hash: str | None = None
) -> Invoice | None:
    row = session.scalar(
        select(Invoice).where(Invoice.issuer_id == issuer_id, Invoice.operation_key == key)
    )
    if row and row.request_hash != request_hash:
        if (
            row.request_hash == legacy_hash
            and snapshot(row).issuer.profile.default_template is None
        ):
            return row
        raise BillingConflict("Idempotency key already used")
    return row


def _check_links(
    session: Session, issuer_id: UUID, original_id: UUID | None, replaces_id: UUID | None
) -> None:
    target = original_id or replaces_id
    if not target:
        return
    original = find(session, issuer_id, target)
    if original.original_id or original.status != "issued":
        raise BillingConflict("Expected an issued invoice")
    cancellation = session.scalar(
        select(Invoice.status).where(
            Invoice.issuer_id == issuer_id,
            Invoice.original_id == target,
            Invoice.status != "failed",
        )
    )
    if original_id and cancellation:
        raise BillingConflict("Cancellation already exists")
    if replaces_id:
        replacement = session.scalar(
            select(Invoice.id).where(
                Invoice.issuer_id == issuer_id,
                Invoice.replaces_id == target,
                Invoice.status != "failed",
            )
        )
        if cancellation != "issued" or replacement:
            raise BillingConflict("Replacement requires an unreplaced cancelled invoice")


class IssuanceBusy(Exception):
    pass


def existing_id(
    engine: Engine, issuer_id: UUID, key: str, request_hash: str, legacy_hash: str | None = None
) -> UUID | None:
    with Session(engine) as session:
        row = existing(session, issuer_id, key, request_hash, legacy_hash)
        return row.id if row else None


def issue(
    engine: Engine,
    prepared: Preview,
    key: str,
    request_hash: str,
    actor: str,
    *,
    archive: LocalArchive | None = None,
    email_to: str | None = None,
    original_id: UUID | None = None,
    original: OriginalReference | None = None,
    replaces_id: UUID | None = None,
) -> UUID:
    issuer_id = prepared.issuer.issuer_id
    year = prepared.issue_date.year
    # Rendering can take longer than a database lock timeout. Only commit a still-current candidate.
    for _ in range(8):
        with Session(engine) as session:
            previous = existing(session, issuer_id, key, request_hash)
            if previous:
                return previous.id
            _check_links(session, issuer_id, original_id, replaces_id)
            number = candidate_number(session, issuer_id, year)
        data = IssuanceSnapshot(**dict(prepared), number=number, original=original)
        try:
            rules = rule_version(data)
            pdf = validated_pdf(data)
            if rules != rule_version(data):
                continue
        except (
            OSError,
            ValidatorUnavailable,
            ValidationFailed,
            UnsupportedGlyph,
            AttachmentError,
        ) as error:
            # Another caller may have committed while this caller was rendering.
            previous_id = existing_id(engine, issuer_id, key, request_hash)
            if previous_id is not None:
                return previous_id
            if isinstance(error, OSError):
                raise ValidatorUnavailable from None
            raise
        with Session(engine) as session, session.begin():
            # A first write serializes SQLite before any read and locks only this issuer in InnoDB.
            lock_issuer(session, issuer_id)
            previous = existing(session, issuer_id, key, request_hash)
            if previous:
                return previous.id
            if (
                not original
                and session.get_one(IssuerRecord, issuer_id).current_version != data.issuer.version
            ):
                raise BillingConflict("Issuer version changed")
            _check_links(session, issuer_id, original_id, replaces_id)
            if not claim_number(session, issuer_id, year, number):
                continue
            enabled = freeze_archive(session, issuer_id, archive or local_archive())
            row = Invoice(
                issuer_id=issuer_id,
                number=number,
                issue_date=data.issue_date,
                original_id=original_id,
                replaces_id=replaces_id,
                reference=data.request.external_reference,
                operation_key=key,
                request_hash=request_hash,
                status="archive_pending" if enabled else "issued",
                rules=rules,
                link_active=1,
                snapshot=data.model_dump_json().encode(),
                logo=data.issuer.logo,
                pdf=pdf,
                digest=sha256(pdf).hexdigest(),
            )
            session.add(row)
            session.flush()
            record(session, row, "validated", actor)
            record(session, row, row.status, actor)
            if email_to is not None:
                queue(session, row, email_to, actor, operation_digest("automatic:" + key))
            return row.id
    previous_id = existing_id(engine, issuer_id, key, request_hash)
    if previous_id is not None:
        return previous_id
    raise IssuanceBusy
