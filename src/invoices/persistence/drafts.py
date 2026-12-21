"""Transactional, issuer-scoped storage for editable invoice drafts."""

import json
import sqlite3
from base64 import b64decode, b64encode
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Uuid,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.dialects.mysql import MEDIUMBLOB
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Mapped, Session, mapped_column

from invoices.contracts import AttachmentError
from invoices.draft_contracts import DraftInput, DraftPage, DraftSummary, DraftUpdate, DraftView
from invoices.persistence.models import Base

PAGE_SIZE = 25


class Draft(Base):
    __tablename__ = "invoice_drafts"
    __table_args__ = (Index("ix_invoice_drafts_issuer_updated", "issuer_id", "updated_at", "id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    issuer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("issuers.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    customer: Mapped[str] = mapped_column(String(160), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[bytes] = mapped_column(
        LargeBinary().with_variant(MEDIUMBLOB(), "mysql", "mariadb"), nullable=False
    )


class MissingDraft(Exception):
    """The draft does not exist for this issuer."""


class DraftConflict(Exception):
    """The draft no longer has the expected version."""


def _timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _payload(data: DraftInput) -> bytes:
    # Omitted fields must stay omitted so profile defaults remain effective on issuance.
    invoice = data.invoice.model_dump_json(exclude_unset=True).encode("utf-8")
    if not data.invoice.attachments:
        return invoice
    files = {}
    for item in data.invoice.attachments:
        if not item.content or item.id in files:
            raise AttachmentError
        files[item.id] = b64encode(item.content).decode("ascii")
    return b'{"invoice":' + invoice + b',"files":' + json.dumps(files).encode("utf-8") + b"}"


def _view(record: Draft) -> DraftView:
    payload = json.loads(record.payload)
    if "invoice" in payload:
        if set(payload) != {"invoice", "files"} or not isinstance(payload["files"], dict):
            raise ValueError("Invalid draft payload")
        invoice, files = payload["invoice"], payload["files"]
    else:
        invoice, files = payload, {}
    data = DraftInput.model_validate_json(json.dumps({"invoice": invoice}))
    if set(files) != {item.id for item in data.invoice.attachments}:
        raise ValueError("Invalid draft attachment mapping")
    for content in files.values():
        if not isinstance(content, str) or not b64decode(content, validate=True):
            raise ValueError("Invalid draft attachment content")
    return DraftView(
        id=record.id,
        version=record.version,
        updated_at=record.updated_at,
        invoice=data.invoice,
        files=files,
    )


def create(session: Session, issuer_id: UUID, data: DraftInput) -> DraftView:
    record = Draft(
        id=uuid4(),
        issuer_id=issuer_id,
        version=1,
        customer=data.invoice.customer.name,
        updated_at=_timestamp(),
        payload=_payload(data),
    )
    session.add(record)
    session.flush([record])
    return _view(record)


def get(session: Session, issuer_id: UUID, draft_id: UUID) -> DraftView:
    record = session.scalar(
        select(Draft)
        .where(Draft.issuer_id == issuer_id, Draft.id == draft_id)
        .execution_options(populate_existing=True)
    )
    if record is None:
        raise MissingDraft("Draft not found")
    return _view(record)


def listing(session: Session, issuer_id: UUID, offset: int = 0) -> DraftPage:
    if offset < 0:
        raise ValueError("Offset must not be negative")
    total = session.scalar(
        select(func.count()).select_from(Draft).where(Draft.issuer_id == issuer_id)
    )
    rows = session.execute(
        select(Draft.id, Draft.version, Draft.customer, Draft.updated_at)
        .where(Draft.issuer_id == issuer_id)
        .order_by(Draft.updated_at.desc(), Draft.id.desc())
        .offset(offset)
        .limit(PAGE_SIZE)
    )
    return DraftPage(
        items=[
            DraftSummary(id=id_, version=version, customer=customer, updated_at=updated_at)
            for id_, version, customer, updated_at in rows
        ],
        total=total or 0,
    )


def _change(session: Session, statement: Any, issuer_id: UUID, draft_id: UUID) -> None:
    try:
        result = cast(
            CursorResult[Any],
            session.execute(statement.execution_options(synchronize_session=False)),
        )
    except OperationalError as error:
        original = error.orig
        # SQLite cannot upgrade a stale read snapshot to a write transaction.
        if (
            isinstance(original, sqlite3.OperationalError)
            and getattr(original, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY
        ) or (original is not None and original.args and original.args[0] == 1020):
            raise DraftConflict("Draft update requires a fresh transaction") from error
        raise
    if result.rowcount == 1:
        return
    # A locking read observes the current row on InnoDB even under repeatable read.
    exists = session.scalar(
        select(Draft.id).where(Draft.issuer_id == issuer_id, Draft.id == draft_id).with_for_update()
    )
    if exists is None:
        raise MissingDraft("Draft not found")
    raise DraftConflict("Draft version has changed")


def update_draft(session: Session, issuer_id: UUID, draft_id: UUID, data: DraftUpdate) -> DraftView:
    updated_at = _timestamp()
    new_version = data.version + 1
    _change(
        session,
        update(Draft)
        .where(Draft.issuer_id == issuer_id, Draft.id == draft_id, Draft.version == data.version)
        .values(
            version=new_version,
            customer=data.invoice.customer.name,
            updated_at=updated_at,
            payload=_payload(data),
        ),
        issuer_id,
        draft_id,
    )
    return get(session, issuer_id, draft_id)


def remove(session: Session, issuer_id: UUID, draft_id: UUID, version: int) -> None:
    _change(
        session,
        delete(Draft).where(
            Draft.issuer_id == issuer_id, Draft.id == draft_id, Draft.version == version
        ),
        issuer_id,
        draft_id,
    )
