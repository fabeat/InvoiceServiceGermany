from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import LONGBLOB, MEDIUMBLOB
from sqlalchemy.orm import Mapped, mapped_column

from invoices.contracts import InvoiceView, IssuanceSnapshot
from invoices.persistence.models import Base


def blob():
    return LargeBinary().with_variant(MEDIUMBLOB(), "mysql", "mariadb")


class Counter(Base):
    __tablename__ = "invoice_counters"
    issuer_id: Mapped[UUID] = mapped_column(ForeignKey("issuers.id"), primary_key=True)
    year: Mapped[int] = mapped_column(primary_key=True)
    value: Mapped[int]


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("issuer_id", "number"),
        UniqueConstraint("issuer_id", "operation_key"),
        UniqueConstraint("issuer_id", "id"),
        UniqueConstraint("issuer_id", "original_id", "link_active"),
        UniqueConstraint("issuer_id", "replaces_id", "link_active"),
        ForeignKeyConstraint(["issuer_id", "original_id"], ["invoices.issuer_id", "invoices.id"]),
        ForeignKeyConstraint(["issuer_id", "replaces_id"], ["invoices.issuer_id", "invoices.id"]),
        CheckConstraint(
            "(status = 'failed' AND link_active IS NULL) OR (status <> 'failed' AND link_active IS NOT NULL AND link_active = 1)",
            name="ck_invoice_link_active",
        ),
        CheckConstraint(
            "status in ('reserved','archive_pending','issued','failed')", name="ck_invoices_status"
        ),
        Index("ix_invoice_period", "issuer_id", "issue_date", "sequence"),
        Index("ix_invoice_page", "issuer_id", "sequence"),
        Index("ix_invoice_jobs", "status", "available_at"),
    )
    sequence: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    issuer_id: Mapped[UUID] = mapped_column(ForeignKey("issuers.id"))
    id: Mapped[UUID] = mapped_column(default=uuid4)
    issue_date: Mapped[date]
    number: Mapped[str] = mapped_column(String(32))
    reference: Mapped[str | None] = mapped_column(String(160))
    original_id: Mapped[UUID | None]
    replaces_id: Mapped[UUID | None]
    operation_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    snapshot: Mapped[bytes] = mapped_column(blob())
    logo: Mapped[bytes | None] = mapped_column(LargeBinary(61440), deferred=True)
    pdf: Mapped[bytes | None] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql", "mariadb"), deferred=True
    )
    digest: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(String(32))
    lease: Mapped[UUID | None]
    available_at: Mapped[int] = mapped_column(BigInteger, default=0)
    link_active: Mapped[int | None]
    rules: Mapped[str] = mapped_column(String(128))


class Event(Base):
    __tablename__ = "invoice_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_sequence: Mapped[int] = mapped_column(ForeignKey("invoices.sequence"), index=True)
    at: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(64))
    checksum: Mapped[str] = mapped_column(String(64))


def summary(row: Invoice, cancellation_id: UUID | None, saved: IssuanceSnapshot) -> InvoiceView:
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
