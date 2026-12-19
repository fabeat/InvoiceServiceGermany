from hashlib import sha256
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.archive import ArchiveError, LocalArchive
from invoices.archive_settings import destination_for
from invoices.contracts import InvoiceView
from invoices.export_contracts import OriginalRef
from invoices.persistence.receipts import load_receipt
from invoices.s3_config import S3Target


def original_pdf(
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
