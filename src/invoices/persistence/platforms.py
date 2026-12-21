"""Platform-scoped issuer registration and lookup."""

import sqlite3
from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import ForeignKey, String, UniqueConstraint, Uuid, and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from invoices.contracts import Issuer
from invoices.persistence.issuers import create_issuer, get_issuer
from invoices.persistence.models import Base, IssuerRecord, IssuerVersionRecord
from invoices.platform_contracts import Company, ExternalId, Registration

_external_id = TypeAdapter(ExternalId)


class Platform(Base):
    __tablename__ = "platforms"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)


class PlatformIssuer(Base):
    __tablename__ = "platform_issuers"
    __table_args__ = (UniqueConstraint("platform_id", "external_id", name="uq_platform_external"),)

    issuer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("issuers.id"), primary_key=True)
    platform_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("platforms.id"), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)


class PlatformKey(Base):
    __tablename__ = "platform_keys"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    platform_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("platforms.id"), nullable=False, index=True
    )
    scopes: Mapped[str] = mapped_column(String(192), nullable=False)


class DuplicateCompany(Exception):
    """The issuer or the platform's external identifier is already linked."""


def create_platform(session: Session, name: str) -> UUID:
    if len(name) > 120:
        raise ValueError("Platform name exceeds the size limit")
    platform_id = uuid4()
    session.add(Platform(id=platform_id, name=name))
    session.flush()
    return platform_id


def _associate_company(
    session: Session, platform_id: UUID, issuer_id: UUID, external_id: str
) -> Company:
    session.add(
        PlatformIssuer(issuer_id=issuer_id, platform_id=platform_id, external_id=external_id)
    )
    try:
        session.flush()
    except IntegrityError as error:
        original = error.orig
        if original is None:
            raise
        code = getattr(original, "sqlite_errorcode", None)
        mysql_code = original.args[0] if original.args else None
        if code in (sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY, sqlite3.SQLITE_CONSTRAINT_UNIQUE) or (
            mysql_code == 1062
        ):
            raise DuplicateCompany("Company is already linked") from error
        if code == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY or mysql_code == 1452:
            raise LookupError("Platform or issuer not found") from error
        raise
    issuer = get_issuer(session, issuer_id)
    return Company(external_id=external_id, issuer_id=issuer_id, name=issuer.profile.name)


def register_company(session: Session, platform_id: UUID, registration: Registration) -> Company:
    external_id = _external_id.validate_python(registration.external_id)
    # A failed association must also discard the new issuer if the caller commits.
    with session.begin_nested():
        issuer = create_issuer(session, registration.profile())
        return _associate_company(session, platform_id, issuer.issuer_id, external_id)


def link_company(session: Session, platform_id: UUID, issuer_id: UUID, external_id: str) -> Company:
    external_id = _external_id.validate_python(external_id)
    try:
        with session.begin_nested():
            return _associate_company(session, platform_id, issuer_id, external_id)
    except DuplicateCompany:
        # A primary-key collision can be reported before a missing platform FK.
        if (
            session.scalar(select(Platform.id).where(Platform.id == platform_id).with_for_update())
            is None
        ):
            raise LookupError("Platform not found") from None
        raise


def companies(session: Session, platform_id: UUID) -> list[Company]:
    rows = session.execute(
        select(PlatformIssuer.external_id, PlatformIssuer.issuer_id, IssuerVersionRecord.profile)
        .join(IssuerRecord, IssuerRecord.id == PlatformIssuer.issuer_id)
        .join(
            IssuerVersionRecord,
            and_(
                IssuerVersionRecord.issuer_id == IssuerRecord.id,
                IssuerVersionRecord.version == IssuerRecord.current_version,
            ),
        )
        .where(PlatformIssuer.platform_id == platform_id)
    )
    return [
        Company(
            external_id=external_id,
            issuer_id=issuer_id,
            name=Issuer.model_validate_json(profile).name,
        )
        for external_id, issuer_id, profile in sorted(rows, key=lambda row: row[0])
    ]


def resolve_company(session: Session, platform_id: UUID, external_id: str) -> UUID:
    external_id = _external_id.validate_python(external_id)
    rows = session.execute(
        select(PlatformIssuer.external_id, PlatformIssuer.issuer_id).where(
            PlatformIssuer.platform_id == platform_id, PlatformIssuer.external_id == external_id
        )
    )
    for stored_id, issuer_id in rows:
        # Database collations may consider distinct identifiers equal.
        if stored_id == external_id:
            return issuer_id
    raise LookupError("Company not found")
