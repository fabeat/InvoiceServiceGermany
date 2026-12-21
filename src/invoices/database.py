import os
import secrets
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from sqlite3 import Connection
from typing import get_args
from uuid import UUID

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, ForeignKey, String, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Mapped, Session, mapped_column

from invoices.contracts import Scope
from invoices.persistence import Base
from invoices.persistence.platforms import Platform, PlatformKey
from invoices.platform_contracts import PlatformScope

SCOPES: tuple[Scope, ...] = get_args(Scope.__value__)


PLATFORM_SCOPES: tuple[PlatformScope, ...] = (*SCOPES, "issuer:create")


class PlatformEvent(Base):
    __tablename__ = "platform_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    platform_id: Mapped[UUID] = mapped_column(ForeignKey("platforms.id"))
    issuer_id: Mapped[UUID | None] = mapped_column(ForeignKey("issuers.id"))
    actor: Mapped[str] = mapped_column(String(64))
    operation: Mapped[str] = mapped_column(String(80))
    key_digest: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[str] = mapped_column(String(40))


def platform_event(
    session: Session,
    platform_id: UUID,
    actor: str,
    operation: str,
    issuer_id: UUID | None = None,
    digest: str | None = None,
) -> None:
    session.add(
        PlatformEvent(
            platform_id=platform_id,
            issuer_id=issuer_id,
            actor=actor,
            operation=operation,
            key_digest=digest,
            created_at=datetime.now(UTC).isoformat(),
        )
    )


class ApiKey(Base):
    __tablename__ = "api_keys"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    issuer_id: Mapped[UUID] = mapped_column(ForeignKey("issuers.id"), index=True)
    scopes: Mapped[str] = mapped_column(String(192))


def key_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def issue_key(session: Session, issuer_id: UUID, scopes: tuple[Scope, ...]) -> str:
    if not scopes or not set(scopes).issubset(SCOPES):
        raise ValueError("Invalid scopes")
    token = "isg_" + secrets.token_urlsafe(32)
    session.add(
        ApiKey(digest=key_digest(token), issuer_id=issuer_id, scopes=" ".join(sorted(set(scopes))))
    )
    return token


def issue_platform_key(
    session: Session, platform_id: UUID, scopes: tuple[PlatformScope, ...], *, actor: str = "cli"
) -> str:
    if not scopes or not set(scopes).issubset(PLATFORM_SCOPES):
        raise ValueError("Invalid scopes")
    if session.get(Platform, platform_id) is None:
        raise LookupError("Unknown platform")
    token = "isgp_" + secrets.token_urlsafe(32)
    digest = key_digest(token)
    session.add(
        PlatformKey(digest=digest, platform_id=platform_id, scopes=" ".join(sorted(set(scopes))))
    )
    platform_event(session, platform_id, actor, "platform-key:create", digest=digest)
    return token


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "sqlite:///data/invoices.db")


def engine_for(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() not in ("sqlite", "mysql", "mariadb"):
        raise ValueError("Unsupported database")
    if parsed.get_backend_name() == "sqlite":
        if parsed.database:
            Path(parsed.database).parent.mkdir(exist_ok=True, parents=True)
        engine = create_engine(
            url, connect_args={"autocommit": False, "timeout": 5}, hide_parameters=True
        )

        @event.listens_for(engine, "connect")
        def foreign_keys(connection: Connection, _: object) -> None:
            connection.autocommit = True
            connection.execute("PRAGMA foreign_keys=ON")
            connection.autocommit = False

        return engine
    return create_engine(
        parsed.update_query_dict({"charset": "utf8mb4"}), pool_pre_ping=True, hide_parameters=True
    )


def migration_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("migrations")))
    return config


def migrate(engine: Engine, *, check: bool = False) -> None:
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        if check:
            command.check(config)
        else:
            command.upgrade(config, "head")
