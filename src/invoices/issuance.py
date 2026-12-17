from datetime import date
from hashlib import sha256
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices import jobs, ledger
from invoices.archive import LocalArchive
from invoices.contracts import (
    Cancellation,
    InvoiceRequest,
    InvoiceView,
    IssuanceSnapshot,
    IssueRequest,
    IssuerSnapshot,
    OriginalReference,
    Preview,
)
from invoices.documents import assert_supported
from invoices.service import fingerprint, prepare_preview


def _credit(
    db: Engine, issuer_id: UUID, original_id: UUID, reason: str, today: date
) -> tuple[Preview, OriginalReference]:
    with Session(db) as session:
        row = ledger.find(session, issuer_id, original_id)
        if row.original_id or row.status != "issued":
            raise ledger.BillingConflict("Cannot cancel this invoice")
        original = ledger.snapshot(row)
    credit = OriginalReference(
        number=original.number, issue_date=original.issue_date, reason=reason
    )
    prepared = Preview(
        issuer=original.issuer,
        request=original.request,
        totals=original.totals,
        issue_date=today,
        due_date=today,
    )
    return prepared, credit


def submit(
    db: Engine,
    archive: LocalArchive,
    issuer: IssuerSnapshot,
    actor: str,
    key: str,
    payload: IssueRequest | Cancellation,
    today: date,
    original_id: UUID | None = None,
    expected: str | None = None,
) -> InvoiceView:
    issuer_id = issuer.issuer_id
    operation_key = sha256(key.encode()).hexdigest()
    request_hash = sha256(
        f"{original_id}|{expected}|{payload.model_dump_json()}".encode()
    ).hexdigest()
    with Session(db) as session:
        previous = ledger.existing(session, issuer_id, operation_key, request_hash)
        invoice_id = previous.id if previous else None
    if invoice_id is None:
        original = None
        replaces_id = None
        if isinstance(payload, IssueRequest):
            request = InvoiceRequest.model_validate(
                payload.model_dump(exclude={"replaces_invoice_id"})
            )
            prepared = prepare_preview(request, issuer, today)
            if expected and expected != fingerprint(prepared):
                raise ledger.BillingConflict("Preview changed")
            replaces_id = payload.replaces_invoice_id
        else:
            if original_id is None:
                raise ledger.MissingInvoice
            prepared, original = _credit(db, issuer_id, original_id, payload.reason, today)
        assert_supported(
            IssuanceSnapshot(**dict(prepared), number="RE-0000-000000", original=original)
        )
        invoice_id = ledger.reserve(
            db,
            prepared,
            operation_key,
            request_hash,
            actor,
            original_id=original_id,
            original=original,
            replaces_id=replaces_id,
        )
    jobs.process(db, archive, issuer_id, invoice_id)
    return ledger.detail(db, issuer_id, invoice_id)
