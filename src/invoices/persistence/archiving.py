"""Transactional, issuer-scoped archive settings."""

from typing import Any, cast
from uuid import UUID

from sqlalchemy import ForeignKey, Integer, String, Text, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Mapped, Session, mapped_column

from invoices.persistence.models import Base, IssuerRecord


class ArchiveSetting(Base):
    __tablename__ = "archive_settings"

    issuer_id: Mapped[UUID] = mapped_column(ForeignKey("issuers.id"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(8), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    s3_key_checks: Mapped[str | None] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(Text, nullable=True)


class ArchiveLocked(Exception):
    """The archive destination has already been fixed."""


class ArchiveChanged(Exception):
    """The archive setting no longer has the expected version."""


def _default_setting(issuer_id: UUID) -> ArchiveSetting:
    return ArchiveSetting(issuer_id=issuer_id, mode="local", version=1, target=None)


def read_setting(session: Session, issuer_id: UUID) -> ArchiveSetting:
    """Read without creating a row for an issuer without an explicit setting."""
    with session.no_autoflush:
        setting = session.scalar(
            select(ArchiveSetting)
            .where(ArchiveSetting.issuer_id == issuer_id)
            .execution_options(populate_existing=True)
        )
        if setting is not None:
            return setting
        issuer = session.scalar(select(IssuerRecord.id).where(IssuerRecord.id == issuer_id))
        if issuer is None:
            raise LookupError("Issuer not found")
    return _default_setting(issuer_id)


def lock_issuer(session: Session, issuer_id: UUID) -> None:
    """Lock the issuer as the first database action in a fresh transaction.

    All archive writes and issuance must use this lock before any consistent
    reads, so subsequent reads see the latest setting under InnoDB repeatable read.
    """
    with session.no_autoflush:
        result = cast(
            CursorResult[Any],
            session.execute(
                update(IssuerRecord)
                .where(IssuerRecord.id == issuer_id)
                .values(current_version=IssuerRecord.current_version)
                .execution_options(synchronize_session=False)
            ),
        )
    if result.rowcount != 1:
        raise LookupError("Issuer not found")


def change_setting(session: Session, issuer_id: UUID, mode: str, expected: int) -> ArchiveSetting:
    """Change the mode in a fresh transaction before any consistent reads."""
    lock_issuer(session, issuer_id)
    setting = read_setting(session, issuer_id)
    if setting.target is not None:
        raise ArchiveLocked("Archive setting is locked")
    version = setting.version
    if version != expected:
        raise ArchiveChanged("Archive setting has changed")
    if setting not in session:
        session.add(setting)
    setting.mode = mode
    setting.version = version + 1
    session.flush([setting])
    return setting


def _check_target(target: object) -> None:
    if not isinstance(target, str):
        raise ValueError("Archive target must be a string")


def freeze_setting(session: Session, issuer_id: UUID, target: str) -> ArchiveSetting:
    """Fix the destination after the caller locked the issuer first in this transaction."""
    _check_target(target)
    setting = read_setting(session, issuer_id)
    if setting not in session:
        session.add(setting)
    elif setting.target is not None:
        if setting.target != target:
            raise ArchiveLocked("Archive setting is locked")
        return setting
    setting.target = target
    setting.version += 1
    session.flush([setting])
    return setting
