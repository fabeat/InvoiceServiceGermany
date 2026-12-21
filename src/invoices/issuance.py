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
    IssueRequest,
    IssuerSnapshot,
    OriginalReference,
    Preview,
)
from invoices.draft_contracts import DraftRef
from invoices.errors import Problem
from invoices.service import attachment_hashes, fingerprint, prepare_preview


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
        request=original.request.model_copy(update={"attachments": []}),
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
    *,
    draft: DraftRef | None = None,
) -> InvoiceView:
    issuer_id = issuer.issuer_id
    operation_key = ledger.operation_digest(key)
    files = attachment_hashes(payload) if isinstance(payload, IssueRequest) else b""

    def digest(body: str) -> str:
        # No draft must retain the exact digest of existing idempotent operations.
        reference = f"draft:{draft.id}:{draft.version}|" if draft else ""
        return sha256(f"{reference}{original_id}|{expected}|{body}".encode() + files).hexdigest()

    request_hash = digest(payload.model_dump_json())
    legacy_hash = None
    if isinstance(payload, IssueRequest) and "template" not in payload.model_fields_set:
        # Older clients could omit the template and still get the hash for explicit Classic.
        legacy_hash = request_hash
        request_hash = digest(payload.model_dump_json(exclude={"template"}))
    invoice_id = ledger.existing_id(db, issuer_id, operation_key, request_hash, legacy_hash)
    if invoice_id is None:
        original = None
        replaces_id = None
        if isinstance(payload, IssueRequest):
            if issuer.profile.founding_mode:
                raise Problem(
                    409,
                    "tax_identifier_missing",
                    "Bitte hinterlegen Sie vor der Ausstellung eine Steuernummer oder USt-IdNr. im Ausstellerprofil.",
                )
            request = InvoiceRequest.model_validate(payload.invoice_fields())
            prepared = prepare_preview(request, issuer, today)
            if expected and expected != fingerprint(prepared):
                raise ledger.BillingConflict("Preview changed")
            replaces_id = payload.replaces_invoice_id
        else:
            if original_id is None:
                raise ledger.MissingInvoice
            prepared, original = _credit(db, issuer_id, original_id, payload.reason, today)
        invoice_id = ledger.issue(
            db,
            prepared,
            operation_key,
            request_hash,
            actor,
            archive=archive,
            email_to=payload.email_to,
            original_id=original_id,
            original=original,
            replaces_id=replaces_id,
            draft=draft,
        )
    jobs.process(db, archive, issuer_id, invoice_id)
    return ledger.detail(db, issuer_id, invoice_id)
