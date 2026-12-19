import base64
import os
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import cached_property
from typing import Annotated
from uuid import UUID

from botocore.config import Config
from botocore.exceptions import BotoCoreError
from botocore.session import Session
from pydantic import Field, ValidationError

from invoices.archive import ArchiveError
from invoices.archive.envelope import Envelope
from invoices.archive.s3 import S3Archive
from invoices.contracts import Record

type SecretReference = Annotated[str, Field(pattern=r"^[A-Z_][A-Z_0-9]{0,127}$")]


class Encryption(Record):
    active_key: str
    keys: dict[str, SecretReference] = Field(min_length=1)

    def envelope(self, target: str) -> Envelope:
        keys = {}
        for label, variable in self.keys.items():
            value = os.getenv(variable, "")
            try:
                raw = base64.b64decode(value, validate=True)
            except ValueError:
                raise ArchiveError("Invalid archive encryption key") from None
            if len(raw) != 32 or base64.b64encode(raw).decode() != value:
                raise ArchiveError("Invalid archive encryption key")
            keys[label] = raw
        return Envelope(self.active_key, keys, target)


class S3Target(Record):
    endpoint: str = Field(
        pattern=r"^https://[a-zA-Z0-9][a-zA-Z0-9.-]*(:[0-9]{1,5})?$", max_length=280
    )
    region: str = Field(pattern=r"^[a-z0-9-]{1,64}$")
    bucket: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
    prefix: str = Field(default="", pattern=r"^([a-zA-Z0-9_-]+/)*$", max_length=512)
    retention_years: int = Field(ge=8, le=99)
    access_key_env: SecretReference
    secret_key_env: SecretReference
    encryption: Encryption | None = None

    @property
    def identity(self) -> str:
        # Keep the byte representation of existing, unencrypted archive bindings.
        destination = self.model_dump_json(
            exclude={"access_key_env", "secret_key_env", "encryption"}
        )
        return "xchacha20-poly1305-v1:" + destination if self.encryption else destination

    @cached_property
    def cipher(self) -> Envelope | None:
        return self.encryption.envelope(self.identity) if self.encryption else None

    def retention(self, issued: date) -> datetime:
        return datetime(issued.year + self.retention_years + 1, 1, 1, tzinfo=UTC)

    @contextmanager
    def open(self) -> Generator[S3Archive]:
        envelope = self.cipher
        key = os.getenv(self.access_key_env)
        secret = os.getenv(self.secret_key_env)
        if not key or not secret:
            raise ArchiveError("Missing S3 credentials")
        try:
            client = Session().create_client(
                "s3",
                region_name=self.region,
                endpoint_url=self.endpoint,
                aws_access_key_id=key,
                aws_secret_access_key=secret,
                config=Config(
                    signature_version="s3v4",
                    connect_timeout=3,
                    read_timeout=10,
                    retries={"total_max_attempts": 1},
                    s3={"addressing_style": "path"},
                ),
            )
        except BotoCoreError, ValueError, OSError:
            raise ArchiveError("S3 client unavailable") from None
        try:
            yield S3Archive(client, self.bucket, self.prefix, envelope=envelope)
        finally:
            client.close()


class S3Config(Record):
    default: S3Target | None = None
    accounts: dict[UUID, S3Target] = Field(default_factory=dict)


def s3_target(issuer_id: UUID) -> S3Target | None:
    raw = os.getenv("ARCHIVE_S3_CONFIG")
    if not raw:
        return None
    try:
        config = S3Config.model_validate_json(raw)
    except ValidationError:
        raise ArchiveError("Invalid S3 configuration") from None
    targets = list(config.accounts.values())
    if config.default:
        targets.append(config.default)
    credentials = {name for t in targets for name in (t.access_key_env, t.secret_key_env)}
    if any(t.encryption and credentials.intersection(t.encryption.keys.values()) for t in targets):
        raise ArchiveError("Archive keys must be separate from S3 credentials")
    target = config.accounts.get(issuer_id, config.default)
    if target and target.encryption:
        _ = target.cipher
    return target
