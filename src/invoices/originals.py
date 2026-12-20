from contextlib import nullcontext
from hashlib import sha256
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.archive import ArchiveError, LocalArchive
from invoices.archive_settings import destination_for
from invoices.contracts import InvoiceView
from invoices.export_contracts import OriginalRef
from invoices.hybrid_reader import HybridDocument, HybridReader
from invoices.persistence.receipts import load_receipt
from invoices.s3_config import S3Target


def _load_pdf(
    db: Engine, archive: LocalArchive, issuer_id: UUID, info: InvoiceView | OriginalRef, digest: str
) -> bytes:
    with Session(db) as session:
        destination = destination_for(session, issuer_id, archive)
        if destination is None:
            pdf = ledger.find(session, issuer_id, info.id).pdf
            if pdf is None or sha256(pdf).hexdigest() != digest:
                raise ArchiveError("Invalid stored original")
            return pdf
        if isinstance(destination, S3Target):
            row = ledger.find(session, issuer_id, info.id)
            receipt = load_receipt(session, row, destination.identity)
            if receipt.retain_until < destination.retention(info.issue_date):
                raise ArchiveError("Invalid retention period")
            remote = (destination, receipt)
        else:
            remote = None
    if remote is None:
        return archive.read(issuer_id, info.id, digest)
    target, receipt = remote
    with target.open() as storage:
        return storage.read(issuer_id, info.id, receipt)


def original_document(
    db: Engine,
    archive: LocalArchive,
    issuer_id: UUID,
    info: InvoiceView | OriginalRef,
    reader: HybridReader | None = None,
) -> HybridDocument:
    if not info.sha256:
        raise ArchiveError("Missing digest")
    pdf = _load_pdf(db, archive, issuer_id, info, info.sha256)
    try:
        with HybridReader() if reader is None else nullcontext(reader) as parser:
            return parser.read(
                pdf, info.number, info.issue_date, info.original_id is not None, str(issuer_id)
            )
    except OSError, ValueError:
        raise ArchiveError("Invalid archived document") from None
