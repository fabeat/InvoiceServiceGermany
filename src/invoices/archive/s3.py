import base64
import hashlib
import hmac
import re
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from invoices.archive.envelope import Envelope
from invoices.archive.local import ArchiveError


@dataclass(frozen=True)
class S3Receipt:
    version_id: str
    digest: str
    retain_until: datetime
    legal_hold: bool
    ciphertext_digest: str | None = None


@contextmanager
def _archive_errors() -> Generator[None]:
    try:
        yield
    except ArchiveError:
        raise
    except Exception:
        # SDK errors can include request details and must not escape the adapter.
        raise ArchiveError("S3 archive operation failed") from None


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ArchiveError("Invalid archive retention date")
    return value.astimezone(UTC)


def _version_id(value: Any) -> str:
    if not isinstance(value, str) or not value or value == "null":
        raise ArchiveError("Invalid archive version")
    return value


def _checksum(content: bytes) -> str:
    return base64.b64encode(hashlib.sha256(content).digest()).decode("ascii")


class S3Archive:
    def __init__(
        self, client: Any, bucket: str, prefix: str, *, envelope: Envelope | None = None
    ) -> None:
        if not isinstance(bucket, str) or not bucket:
            raise ArchiveError("Invalid archive bucket")
        if not isinstance(prefix, str) or (prefix and not prefix.endswith("/")):
            raise ArchiveError("Invalid archive prefix")
        self.client = client
        self.bucket = bucket
        self.prefix = prefix
        self.envelope = envelope

    def _key(self, issuer_id: UUID, invoice_id: UUID) -> str:
        if not isinstance(issuer_id, UUID) or not isinstance(invoice_id, UUID):
            raise ArchiveError("Invalid archive identifier")
        suffix = "enc" if self.envelope else "pdf"
        return f"{self.prefix}{issuer_id.hex}/{invoice_id.hex}.{suffix}"

    def check_bucket(self) -> None:
        with _archive_errors():
            versioning = self.client.get_bucket_versioning(Bucket=self.bucket)
            lock = self.client.get_object_lock_configuration(Bucket=self.bucket)
            if versioning.get("Status") != "Enabled":
                raise ArchiveError("Archive bucket versioning is not enabled")
            if lock.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled") != "Enabled":
                raise ArchiveError("Archive bucket object lock is not enabled")

    def _existing_version(self, key: str) -> str | None:
        result = self.client.list_object_versions(Bucket=self.bucket, Prefix=key)
        if result.get("IsTruncated") is not False or any(
            result.get(marker)
            for marker in ("NextKeyMarker", "NextVersionIdMarker", "KeyMarker", "VersionIdMarker")
        ):
            raise ArchiveError("Archive version listing is incomplete")
        versions = result.get("Versions", [])
        markers = result.get("DeleteMarkers", [])
        if not isinstance(versions, list) or not isinstance(markers, list) or markers:
            raise ArchiveError("Archive version listing is ambiguous")
        if not versions:
            return None
        if (
            len(versions) != 1
            or versions[0].get("Key") != key
            or versions[0].get("IsLatest") is not True
        ):
            raise ArchiveError("Archive version listing is ambiguous")
        return _version_id(versions[0].get("VersionId"))

    def _fetch(
        self, issuer_id: UUID, invoice_id: UUID, key: str, version_id: str, minimum: datetime
    ) -> tuple[bytes, S3Receipt]:
        response = self.client.get_object(
            Bucket=self.bucket, Key=key, VersionId=version_id, ChecksumMode="ENABLED"
        )
        body = response["Body"]
        try:
            if response.get("DeleteMarker") or response.get("VersionId") != version_id:
                raise ArchiveError("Archive version does not match")
            if response.get("ObjectLockMode") != "COMPLIANCE":
                raise ArchiveError("Archive object lacks compliance retention")
            retained = _utc(response.get("ObjectLockRetainUntilDate"))
            if retained < minimum:
                raise ArchiveError("Archive retention is too short")
            hold = response.get("ObjectLockLegalHoldStatus")
            if hold not in (None, "OFF", "ON"):
                raise ArchiveError("Invalid archive legal hold status")
            content = body.read()
            if not isinstance(content, bytes):
                raise ArchiveError("Invalid archive content")
            if response.get("ChecksumType", "FULL_OBJECT") != "FULL_OBJECT" or (
                response.get("ChecksumSHA256") != _checksum(content)
            ):
                raise ArchiveError("Archive checksum does not match")
        finally:
            body.close()
        # A concurrent write or delete marker can appear while the version is read.
        if self._existing_version(key) != version_id:
            raise ArchiveError("Archive version does not match")
        ciphertext_digest = None
        if self.envelope:
            ciphertext_digest = hashlib.sha256(content).hexdigest()
            content = self.envelope.decrypt(issuer_id, invoice_id, content)
        return content, S3Receipt(
            ciphertext_digest=ciphertext_digest,
            version_id=version_id,
            digest=hashlib.sha256(content).hexdigest(),
            retain_until=retained,
            legal_hold=hold == "ON",
        )

    def store(
        self, issuer_id: UUID, invoice_id: UUID, pdf: bytes, retain_until: datetime
    ) -> S3Receipt:
        """Store once, or verify the identical version after an uncertain write."""
        with _archive_errors():
            key = self._key(issuer_id, invoice_id)
            if not isinstance(pdf, bytes):
                raise ArchiveError("Invalid archive content")
            minimum = _utc(retain_until)
            self.check_bucket()
            version_id = self._existing_version(key)
            if version_id is None:
                # S3 retention timestamps may have second precision.
                requested = minimum
                if requested.microsecond:
                    requested = requested.replace(microsecond=0) + timedelta(seconds=1)
                body = self.envelope.encrypt(issuer_id, invoice_id, pdf) if self.envelope else pdf
                result = self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=body,
                    ContentType="application/octet-stream" if self.envelope else "application/pdf",
                    IfNoneMatch="*",
                    ChecksumAlgorithm="SHA256",
                    ChecksumSHA256=_checksum(body),
                    ObjectLockMode="COMPLIANCE",
                    ObjectLockRetainUntilDate=requested,
                )
                version_id = _version_id(result.get("VersionId"))
                if self._existing_version(key) != version_id:
                    raise ArchiveError("Archive version does not match")
            content, receipt = self._fetch(issuer_id, invoice_id, key, version_id, minimum)
            if not hmac.compare_digest(content, pdf):
                raise ArchiveError("An existing original has different content")
            return receipt

    def read(self, issuer_id: UUID, invoice_id: UUID, receipt: S3Receipt) -> bytes:
        """Read only the confirmed version and verify its content and retention."""
        with _archive_errors():
            key = self._key(issuer_id, invoice_id)
            if (
                not isinstance(receipt, S3Receipt)
                or not isinstance(receipt.digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", receipt.digest)
                or not isinstance(receipt.legal_hold, bool)
            ):
                raise ArchiveError("Invalid archive receipt")
            version_id = _version_id(receipt.version_id)
            minimum = _utc(receipt.retain_until)
            if (self.envelope is not None) != (receipt.ciphertext_digest is not None):
                raise ArchiveError("Archive encryption receipt mismatch")
            if self._existing_version(key) != version_id:
                raise ArchiveError("Archive version does not match")
            content, confirmed = self._fetch(issuer_id, invoice_id, key, version_id, minimum)
            if confirmed.ciphertext_digest != receipt.ciphertext_digest or not hmac.compare_digest(
                confirmed.digest, receipt.digest
            ):
                raise ArchiveError("Archive checksum does not match")
            return content
