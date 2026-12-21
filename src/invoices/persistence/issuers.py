import sqlite3
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from invoices.contracts import Issuer, IssuerSnapshot
from invoices.persistence.archiving import lock_issuer
from invoices.persistence.billing import Counter, Invoice
from invoices.persistence.models import MAX_LOGO_BYTES, IssuerRecord, IssuerVersionRecord


class Conflict(Exception):
    pass


class InvoicePrefixLocked(Exception):
    """The issuer already has a number allocation."""


class TaxIdentifierRequired(Exception):
    """At least one tax identifier must remain after number allocation."""


def profile_state(session: Session, issuer_id: UUID) -> tuple[int, bool]:
    """Read the immutable version pointer and allocation status in one statement."""
    with session.no_autoflush:
        version, locked = session.execute(
            select(
                IssuerRecord.current_version,
                exists().where(Invoice.issuer_id == issuer_id)
                | exists().where(Counter.issuer_id == issuer_id, Counter.value > 0),
            ).where(IssuerRecord.id == issuer_id)
        ).one()
        return version, bool(locked)


def invoice_prefix_locked(session: Session, issuer_id: UUID) -> bool:
    return profile_state(session, issuer_id)[1]


def _has_allocations(session: Session, issuer_id: UUID) -> bool:
    # Locking reads see the latest committed data even if an earlier read created
    # an InnoDB repeatable-read snapshot. The issuer is already locked.
    for statement in (
        select(Counter.value).where(Counter.issuer_id == issuer_id, Counter.value > 0),
        select(Invoice.id).where(Invoice.issuer_id == issuer_id),
    ):
        if session.scalar(statement.limit(1).with_for_update()) is not None:
            return True
    return False


def create_issuer(session: Session, profile: Issuer) -> IssuerSnapshot:
    issuer_id = uuid4()
    session.add(IssuerRecord(id=issuer_id, current_version=1))
    # The version has a foreign key to the issuer even without an ORM relationship.
    session.flush()
    session.add(
        IssuerVersionRecord(
            issuer_id=issuer_id, version=1, profile=profile.model_dump_json(), logo=None
        )
    )
    session.flush()
    return IssuerSnapshot(issuer_id=issuer_id, version=1, profile=profile)


def get_issuer(session: Session, issuer_id: UUID, version: int | None = None) -> IssuerSnapshot:
    statement = select(IssuerVersionRecord).where(IssuerVersionRecord.issuer_id == issuer_id)
    if version is None:
        statement = statement.join(
            IssuerRecord,
            and_(
                IssuerRecord.id == IssuerVersionRecord.issuer_id,
                IssuerRecord.current_version == IssuerVersionRecord.version,
            ),
        )
    else:
        statement = statement.where(IssuerVersionRecord.version == version)
    record = session.scalars(statement).one_or_none()
    if record is None:
        raise LookupError("Issuer version not found")
    return IssuerSnapshot(
        issuer_id=record.issuer_id,
        version=record.version,
        profile=Issuer.model_validate_json(record.profile),
        logo=record.logo,
    )


def update_issuer(
    session: Session,
    issuer_id: UUID,
    expected_version: int,
    profile: Issuer,
    logo: bytes | None,
) -> IssuerSnapshot:
    if logo is not None and len(logo) > MAX_LOGO_BYTES:
        raise ValueError("Logo exceeds the size limit")
    if expected_version < 1:
        raise ValueError("Expected version must be positive")
    try:
        return _update_issuer(session, issuer_id, expected_version, profile, logo)
    except OperationalError as error:
        # A stale snapshot cannot always be upgraded to a current read. Retry
        # the transaction before deciding whether the prefix is locked.
        original = error.orig
        if (
            isinstance(original, sqlite3.OperationalError)
            and getattr(original, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY
        ) or (original is not None and original.args and original.args[0] == 1020):
            raise Conflict("Issuer update requires a fresh transaction") from error
        raise


def _update_issuer(
    session: Session,
    issuer_id: UUID,
    expected_version: int,
    profile: Issuer,
    logo: bytes | None,
) -> IssuerSnapshot:
    # Serialize with issuance before reading the current profile or allocations.
    # A rejected change leaves the version untouched even if the caller commits.
    lock_issuer(session, issuer_id)
    current = session.execute(
        select(IssuerRecord.current_version, IssuerVersionRecord.profile)
        .join(
            IssuerRecord,
            and_(
                IssuerRecord.id == IssuerVersionRecord.issuer_id,
                IssuerRecord.current_version == IssuerVersionRecord.version,
            ),
        )
        .where(IssuerRecord.id == issuer_id)
        .with_for_update()
    ).one_or_none()
    if current is None:
        raise LookupError("Issuer version not found")
    version, stored_profile = current
    if version != expected_version:
        raise Conflict("Issuer version has changed")
    previous = Issuer.model_validate_json(stored_profile)
    with session.no_autoflush:
        prefix_changed = previous.invoice_prefix != profile.invoice_prefix
        if (prefix_changed or profile.founding_mode) and _has_allocations(session, issuer_id):
            if prefix_changed:
                raise InvoicePrefixLocked("Invoice prefix is locked")
            raise TaxIdentifierRequired("The last tax identifier cannot be removed")
    result = cast(
        CursorResult[Any],
        session.execute(
            update(IssuerRecord)
            .where(IssuerRecord.id == issuer_id, IssuerRecord.current_version == expected_version)
            .values(current_version=expected_version + 1)
            .execution_options(synchronize_session=False)
        ),
    )
    if result.rowcount != 1:
        raise Conflict("Issuer version has changed")
    new_version = expected_version + 1
    session.add(
        IssuerVersionRecord(
            issuer_id=issuer_id,
            version=new_version,
            profile=profile.model_dump_json(),
            logo=logo,
        )
    )
    session.flush()
    return IssuerSnapshot(issuer_id=issuer_id, version=new_version, profile=profile, logo=logo)
