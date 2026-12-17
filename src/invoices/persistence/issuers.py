"""Transaction-scoped access to versioned issuer profiles."""

from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import and_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from invoices.contracts import Issuer, IssuerSnapshot
from invoices.persistence.models import MAX_LOGO_BYTES, IssuerRecord, IssuerVersionRecord


class Conflict(Exception):
    """The issuer changed after the caller read its version."""


def create_issuer(session: Session, profile: Issuer) -> IssuerSnapshot:
    """Create the first version in the caller's transaction."""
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
    """Load a specific version or the current version for the given issuer."""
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
    """Append a version if the current version matches the caller's expectation."""
    if logo is not None and len(logo) > MAX_LOGO_BYTES:
        raise ValueError("Logo exceeds the size limit")
    if expected_version < 1:
        raise ValueError("Expected version must be positive")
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
        exists = session.scalar(select(IssuerRecord.id).where(IssuerRecord.id == issuer_id))
        if exists is None:
            raise LookupError("Issuer not found")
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
