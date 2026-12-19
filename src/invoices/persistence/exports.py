"""Issuer-scoped accounting selection and export attempt history."""

import re
from datetime import date, datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column

from invoices.contracts import IssuanceSnapshot
from invoices.export_contracts import (
    NUMBER_PATTERN,
    PERIOD_PATTERN,
    ExportEntry,
    ExportHistory,
    ExportHistoryItem,
    ExportIssue,
    Selection,
)
from invoices.persistence.billing import Invoice, summary
from invoices.persistence.models import Base

_NUMBER = re.compile(NUMBER_PATTERN)
_DIGEST = re.compile(r"[0-9a-f]{64}")


class ExportRecord(Base):
    __tablename__ = "accounting_exports"
    __table_args__ = (Index("ix_accounting_exports_issuer", "issuer_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    issuer_id: Mapped[UUID] = mapped_column(ForeignKey("issuers.id"))
    created_at: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(80))
    period: Mapped[str] = mapped_column(String(7))
    include_xml: Mapped[bool] = mapped_column(Boolean)
    count: Mapped[int] = mapped_column(Integer)
    result: Mapped[str] = mapped_column(String(12))
    sha256: Mapped[str | None] = mapped_column(String(64))


def _valid_number(number: str, issue_date: date) -> bool:
    match = _NUMBER.fullmatch(number)
    return bool(match and int(match[1]) == issue_date.year and int(match[2]) > 0)


def _entry(
    row: Invoice,
    issuer_id: UUID,
    related_id: UUID | None,
    related_number: str | None,
    related_date: date | None,
    related_status: str | None,
    related_original_id: UUID | None,
) -> ExportEntry | ExportIssue:
    number = row.number if row.number else f"Unbekannt (Beleg {row.sequence})"

    def issue(reason: str) -> ExportIssue:
        return ExportIssue(number=number, reason=reason)

    if row.status == "archive_pending":
        return issue("Die Archivierung läuft noch.")
    if row.status == "reserved":
        return issue("Die Ausstellung ist noch nicht abgeschlossen.")
    if not _valid_number(row.number, row.issue_date):
        return issue("Die Belegnummer ist ungültig.")
    if row.digest is None or _DIGEST.fullmatch(row.digest) is None:
        return issue("Die Prüfsumme des Originals fehlt oder ist ungültig.")
    try:
        saved = IssuanceSnapshot.model_validate_json(row.snapshot)
    except ValidationError, ValueError:
        return issue("Der gespeicherte Belegstand ist ungültig.")
    if saved.issuer.issuer_id != issuer_id:
        return issue("Der gespeicherte Aussteller stimmt nicht mit dem Beleg überein.")
    if saved.number != row.number or saved.issue_date != row.issue_date:
        return issue("Belegnummer oder Ausstellungsdatum stimmen nicht mit dem Belegstand überein.")
    if saved.request.external_reference != row.reference:
        return issue("Die Referenz stimmt nicht mit dem Belegstand überein.")
    totals = saved.totals
    if (
        totals.net_cents != sum(totals.line_net_cents)
        or totals.net_cents <= 0
        or totals.tax_cents < 0
        or totals.gross_cents != totals.net_cents + totals.tax_cents
        or len(totals.line_net_cents) != len(saved.request.lines)
    ):
        return issue("Die gespeicherten Beträge sind unvollständig oder widersprüchlich.")
    if row.original_id is not None and row.replaces_id is not None:
        return issue("Der Beleg enthält widersprüchliche Bezüge.")
    target_id = row.original_id or row.replaces_id
    if target_id is None:
        if saved.original is not None:
            return issue("Der Originalbezug stimmt nicht mit dem Beleg überein.")
    else:
        if (
            related_id != target_id
            or related_number is None
            or related_date is None
            or related_status != "issued"
            or related_original_id is not None
            or not _valid_number(related_number, related_date)
        ):
            return issue("Der bezogene Originalbeleg fehlt oder ist ungültig.")
        if row.original_id is not None:
            if (
                saved.original is None
                or saved.original.number != related_number
                or saved.original.issue_date != related_date
            ):
                return issue("Der Originalbezug stimmt nicht mit dem Belegstand überein.")
        elif saved.original is not None:
            return issue("Der Ersetzungsbezug stimmt nicht mit dem Belegstand überein.")

    return ExportEntry(
        info=summary(row, None, saved),
        customer=saved.request.customer.name,
        service_start=saved.request.service_period.start,
        service_end=saved.request.service_period.end,
        tax_rate=totals.tax_rate_percent,
        related_number=related_number,
    )


def select_entries(db: Engine, issuer_id: UUID, start: date, end: date) -> Selection:
    """Select the inclusive period and its references in one consistent statement."""
    if start > end:
        raise ValueError("The selection period is reversed")
    related = aliased(Invoice)
    query = (
        select(
            Invoice,
            related.id,
            related.number,
            related.issue_date,
            related.status,
            related.original_id,
        )
        .outerjoin(
            related,
            (related.issuer_id == Invoice.issuer_id)
            & (related.id == func.coalesce(Invoice.original_id, Invoice.replaces_id)),
        )
        .where(
            Invoice.issuer_id == issuer_id,
            Invoice.issue_date >= start,
            Invoice.issue_date <= end,
            Invoice.status.in_(("issued", "reserved", "archive_pending")),
        )
        .order_by(Invoice.issue_date, Invoice.sequence)
        .execution_options(yield_per=100)
    )
    entries: list[ExportEntry] = []
    issues: list[ExportIssue] = []
    with Session(db) as session:
        for row, related_id, number, issue_date, status, original_id in session.execute(query):
            value = _entry(row, issuer_id, related_id, number, issue_date, status, original_id)
            if isinstance(value, ExportIssue):
                issues.append(value)
            else:
                entries.append(value)
    return Selection(entries=entries, issues=issues)


def record_export(
    db: Engine,
    issuer_id: UUID,
    *,
    created_at: datetime,
    actor: str,
    period: str,
    include_xml: bool,
    count: int,
    sha256: str | None,
) -> None:
    """Record one attempt without retaining the export or invoice contents."""
    if created_at.utcoffset() is None:
        raise ValueError("The export timestamp must include a timezone")
    if not actor or len(actor) > 80 or re.fullmatch(PERIOD_PATTERN, period) is None or count < 0:
        raise ValueError("Invalid export metadata")
    if sha256 is not None and _DIGEST.fullmatch(sha256) is None:
        raise ValueError("Invalid export checksum")
    with Session(db) as session, session.begin():
        session.add(
            ExportRecord(
                issuer_id=issuer_id,
                created_at=created_at.isoformat(),
                actor=actor,
                period=period,
                include_xml=include_xml,
                count=count,
                result="created" if sha256 is not None else "failed",
                sha256=sha256,
            )
        )


def history(
    db: Engine, issuer_id: UUID, cursor: int | None = None, limit: int = 25
) -> ExportHistory:
    """Return the issuer's attempts newest first using an exclusive cursor."""
    if limit < 1:
        raise ValueError("The history limit must be positive")
    query = select(ExportRecord).where(ExportRecord.issuer_id == issuer_id)
    if cursor is not None:
        query = query.where(ExportRecord.id < cursor)
    with Session(db) as session:
        rows = list(session.scalars(query.order_by(ExportRecord.id.desc()).limit(limit + 1)))
        items = []
        for row in rows[:limit]:
            if row.result not in ("created", "failed"):
                raise ValueError("Invalid stored export result")
            items.append(
                ExportHistoryItem(
                    id=row.id,
                    created_at=datetime.fromisoformat(row.created_at),
                    actor=row.actor,
                    period=row.period,
                    include_xml=row.include_xml,
                    count=row.count,
                    result=row.result,
                    sha256=row.sha256,
                )
            )
        return ExportHistory(
            items=items, next_cursor=rows[limit - 1].id if len(rows) > limit else None
        )
