"""Issuer-scoped accounting export attempt history."""

import re
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, and_, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from invoices.export_contracts import PERIOD_PATTERN, ExportHistory, ExportHistoryItem
from invoices.persistence.models import Base

_DIGEST = re.compile(r"[0-9a-f]{64}")
_BERLIN = ZoneInfo("Europe/Berlin")


class ExportRecord(Base):
    __tablename__ = "accounting_exports"
    __table_args__ = (Index("ix_accounting_exports_start", "issuer_id", "created_at", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    issuer_id: Mapped[UUID] = mapped_column(ForeignKey("issuers.id"))
    created_at: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(80))
    period: Mapped[str] = mapped_column(String(7))
    include_xml: Mapped[bool] = mapped_column(Boolean)
    count: Mapped[int] = mapped_column(Integer)
    result: Mapped[str] = mapped_column(String(12))
    sha256: Mapped[str | None] = mapped_column(String(64))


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
                created_at=created_at.astimezone(UTC).isoformat(timespec="microseconds"),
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
    with Session(db) as session:
        if cursor is not None:
            timestamp = session.scalar(
                select(ExportRecord.created_at).where(
                    ExportRecord.issuer_id == issuer_id, ExportRecord.id == cursor
                )
            )
            if timestamp is None:
                return ExportHistory(items=[], next_cursor=None)
            query = query.where(
                or_(
                    ExportRecord.created_at < timestamp,
                    and_(ExportRecord.created_at == timestamp, ExportRecord.id < cursor),
                )
            )
        rows = list(
            session.scalars(
                query.order_by(ExportRecord.created_at.desc(), ExportRecord.id.desc()).limit(
                    limit + 1
                )
            )
        )
        items = []
        for row in rows[:limit]:
            if row.result not in ("created", "failed"):
                raise ValueError("Invalid stored export result")
            local_time = datetime.fromisoformat(row.created_at).astimezone(_BERLIN)
            # Keep the offset fixed when the Berlin clock repeats an hour in autumn.
            items.append(
                ExportHistoryItem(
                    id=row.id,
                    created_at=datetime.fromisoformat(local_time.isoformat()),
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
