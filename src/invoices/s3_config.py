import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID

from botocore.config import Config
from botocore.exceptions import BotoCoreError
from botocore.session import Session
from pydantic import Field, ValidationError

from invoices.archive import ArchiveError
from invoices.archive.s3 import S3Archive
from invoices.contracts import Record

type SecretReference = Annotated[str, Field(pattern=r"^[A-Z_][A-Z_0-9]{0,127}$")]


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

    @property
    def identity(self) -> str:
        return self.model_dump_json(exclude={"access_key_env", "secret_key_env"})

    def retention(self, issued: date) -> datetime:
        return datetime(issued.year + self.retention_years + 1, 1, 1, tzinfo=UTC)

    @contextmanager
    def open(self) -> Iterator[S3Archive]:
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
            yield S3Archive(client, self.bucket, self.prefix)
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
    return config.accounts.get(issuer_id, config.default)
