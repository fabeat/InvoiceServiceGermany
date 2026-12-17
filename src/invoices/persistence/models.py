"""Database tables for issuer profiles and their immutable versions."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Integer, LargeBinary, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MAX_LOGO_BYTES = 60 * 1024


class Base(DeclarativeBase):
    """Base for all application database tables."""


class IssuerRecord(Base):
    __tablename__ = "issuers"
    __table_args__ = (CheckConstraint("current_version >= 1", name="ck_issuers_version"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False)


class IssuerVersionRecord(Base):
    __tablename__ = "issuer_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="ck_issuer_versions_version"),
        CheckConstraint(
            f"logo IS NULL OR length(logo) <= {MAX_LOGO_BYTES}",
            name="ck_issuer_versions_logo_size",
        ),
    )

    issuer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("issuers.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile: Mapped[str] = mapped_column(Text, nullable=False)
    logo: Mapped[bytes | None] = mapped_column(LargeBinary(MAX_LOGO_BYTES))
