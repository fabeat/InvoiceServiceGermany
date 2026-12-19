"""Transactional storage for verified S3 archive receipts."""

import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column

from invoices.archive.local import ArchiveError
from invoices.archive.s3 import S3Receipt
from invoices.persistence.billing import Invoice
from invoices.persistence.models import Base

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_DIGEST = re.compile(r"[0-9a-f]{64}")


class ArchiveReceipt(Base):
    __tablename__ = "archive_receipts"

    invoice_sequence: Mapped[int] = mapped_column(
        Integer, ForeignKey("invoices.sequence"), primary_key=True
    )
    version_id: Mapped[str] = mapped_column(Text, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext_digest: Mapped[str | None] = mapped_column(String(64))
    retain_until: Mapped[int] = mapped_column(BigInteger, nullable=False)
    legal_hold: Mapped[bool] = mapped_column(Boolean, nullable=False)
    target_hash: Mapped[str] = mapped_column(String(64), nullable=False)


def _target_hash(target: str) -> str:
    if not isinstance(target, str) or not target:
        raise ArchiveError("Invalid archive target")
    try:
        return sha256(target.encode("utf-8")).hexdigest()
    except UnicodeEncodeError as exc:
        raise ArchiveError("Invalid archive target") from exc


def _check_invoice(row: Invoice) -> None:
    if type(row.sequence) is not int or row.sequence < 1:
        raise ArchiveError("Invalid archive invoice")
    if not isinstance(row.digest, str) or _DIGEST.fullmatch(row.digest) is None:
        raise ArchiveError("Invalid invoice checksum")


def _check_receipt_type(receipt: object) -> None:
    if not isinstance(receipt, S3Receipt):
        raise ArchiveError("Invalid archive receipt")


def _seconds(value: datetime) -> int:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() != timedelta(0)
        or value.microsecond != 0
    ):
        raise ArchiveError("Invalid archive retention date")
    delta = value - _EPOCH
    seconds = delta.days * 86400 + delta.seconds
    if seconds <= 0:
        raise ArchiveError("Invalid archive retention date")
    return seconds


def _receipt(record: ArchiveReceipt, row: Invoice, target_hash: str) -> S3Receipt:
    if record.invoice_sequence != row.sequence or record.target_hash != target_hash:
        raise ArchiveError("Archive receipt does not match the invoice or target")
    if (
        not isinstance(record.version_id, str)
        or not record.version_id.strip()
        or record.version_id == "null"
    ):
        raise ArchiveError("Invalid archive version")
    if not isinstance(record.digest, str) or _DIGEST.fullmatch(record.digest) is None:
        raise ArchiveError("Invalid archive checksum")
    if record.digest != row.digest:
        raise ArchiveError("Archive checksum does not match the invoice")
    if record.ciphertext_digest is not None and (
        not isinstance(record.ciphertext_digest, str)
        or not _DIGEST.fullmatch(record.ciphertext_digest)
    ):
        raise ArchiveError("Invalid ciphertext checksum")
    if type(record.legal_hold) is not bool or type(record.retain_until) is not int:
        raise ArchiveError("Invalid archive receipt")
    try:
        retain_until = _EPOCH + timedelta(seconds=record.retain_until)
    except OverflowError as exc:
        raise ArchiveError("Invalid archive retention date") from exc
    _seconds(retain_until)
    return S3Receipt(
        record.version_id, record.digest, retain_until, record.legal_hold, record.ciphertext_digest
    )


def save_receipt(session: Session, row: Invoice, receipt: S3Receipt, target: str) -> ArchiveReceipt:
    """Store a verified receipt once within the caller's transaction."""
    _check_invoice(row)
    target_hash = _target_hash(target)
    _check_receipt_type(receipt)
    candidate = ArchiveReceipt(
        invoice_sequence=row.sequence,
        version_id=receipt.version_id,
        digest=receipt.digest,
        ciphertext_digest=receipt.ciphertext_digest,
        retain_until=_seconds(receipt.retain_until),
        legal_hold=receipt.legal_hold,
        target_hash=target_hash,
    )
    _receipt(candidate, row, target_hash)
    with session.no_autoflush:
        existing = session.get(ArchiveReceipt, row.sequence)
    if existing is not None:
        if _receipt(existing, row, target_hash) != receipt:
            raise ArchiveError("An existing archive receipt differs")
        return existing
    session.add(candidate)
    session.flush([candidate])
    return candidate


def load_receipt(session: Session, row: Invoice, target: str) -> S3Receipt:
    """Load a receipt only for the expected invoice and destination."""
    _check_invoice(row)
    target_hash = _target_hash(target)
    with session.no_autoflush:
        record = session.get(ArchiveReceipt, row.sequence)
    if record is None:
        raise ArchiveError("Archive receipt is missing")
    return _receipt(record, row, target_hash)
