import json
from base64 import b64encode
from datetime import UTC, date, datetime
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
from botocore.stub import Stubber

from invoices.archive import ArchiveError
from invoices.s3_config import S3Target, s3_target


@pytest.fixture
def target(monkeypatch):
    for name in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"):
        monkeypatch.setenv(name, "/dev/null")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("SYNTHETIC_ACCESS", "test-access")
    monkeypatch.setenv("SYNTHETIC_SECRET", "test-secret")
    return S3Target(
        endpoint="https://storage.example.org",
        region="eu-central-1",
        bucket="invoices-test",
        retention_years=8,
        access_key_env="SYNTHETIC_ACCESS",
        secret_key_env="SYNTHETIC_SECRET",
    )


def test_s3_sdk_contract(target):
    issuer, invoice = uuid4(), uuid4()
    body = b"synthetic-pdf"
    checksum = b64encode(sha256(body).digest()).decode()
    until = target.retention(date(2026, 12, 31))
    assert until == datetime(2035, 1, 1, tzinfo=UTC)
    key = f"{issuer.hex}/{invoice.hex}.pdf"
    bucket = {"Bucket": target.bucket}
    listing = bucket | {"Prefix": key}
    version = {"Key": key, "VersionId": "v1"}
    locked = {
        "ObjectLockMode": "COMPLIANCE",
        "ObjectLockRetainUntilDate": until,
        "ChecksumSHA256": checksum,
    }
    with target.open() as storage, Stubber(storage.client) as stub:
        stub.add_response("get_bucket_versioning", {"Status": "Enabled"}, bucket)
        stub.add_response(
            "get_object_lock_configuration",
            {"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled"}},
            bucket,
        )
        stub.add_response("list_object_versions", {"IsTruncated": False}, listing)
        stub.add_response(
            "put_object",
            {"VersionId": "v1"},
            bucket
            | locked
            | {
                "Key": key,
                "Body": body,
                "IfNoneMatch": "*",
                "ContentType": "application/pdf",
                "ChecksumAlgorithm": "SHA256",
            },
        )
        stub.add_response(
            "list_object_versions",
            {"IsTruncated": False, "Versions": [version | {"IsLatest": True}]},
            listing,
        )
        stub.add_response(
            "get_object",
            locked | {"VersionId": "v1", "Body": BytesIO(body)},
            bucket | version | {"ChecksumMode": "ENABLED"},
        )
        stub.add_response(
            "list_object_versions",
            {"IsTruncated": False, "Versions": [version | {"IsLatest": True}]},
            listing,
        )
        receipt = storage.store(issuer, invoice, body, until)
        assert receipt.version_id == "v1" and receipt.retain_until == until
        stub.assert_no_pending_responses()


@pytest.mark.parametrize(
    "invalid",
    [
        {"endpoint": "http://storage.example.org"},
        {"endpoint": "https://user:password@example.org"},
        {"prefix": "../"},
        {"prefix": "unsafe"},
        {"retention_years": 7},
        {"secret_key": "sensitive"},
        {"access_key_env": "bad-name"},
    ],
)
def test_bad_configuration_is_not_a_fallback(monkeypatch, target, invalid):
    account = uuid4()
    raw = target.model_dump()
    monkeypatch.setenv(
        "ARCHIVE_S3_CONFIG", json.dumps({"default": raw, "accounts": {str(account): raw | invalid}})
    )
    with pytest.raises(ArchiveError, match="Invalid S3 configuration"):
        s3_target(account)


def test_rotating_reference_preserves_target(monkeypatch, target):
    account = uuid4()
    alternative = target.model_copy(update={"secret_key_env": "REPLACEMENT"})
    assert alternative.identity == target.identity
    assert target.identity == (
        '{"endpoint":"https://storage.example.org","region":"eu-central-1",'
        '"bucket":"invoices-test","prefix":"","retention_years":8}'
    )
    monkeypatch.setenv(
        "ARCHIVE_S3_CONFIG", json.dumps({"accounts": {str(account): alternative.model_dump()}})
    )
    assert s3_target(account) == alternative
    assert s3_target(uuid4()) is None
    monkeypatch.delenv("REPLACEMENT", raising=False)
    with pytest.raises(ArchiveError), alternative.open():
        pytest.fail("Credentials must not be inferred")


def test_client_error_is_sanitized(monkeypatch, target):
    def offline(*args, **kwargs):
        raise OSError("sensitive")

    monkeypatch.setattr("botocore.session.Session.create_client", offline)
    with pytest.raises(ArchiveError, match="S3 client unavailable"), target.open():
        pytest.fail("Invalid client")


def _encrypted(target: S3Target, **updates):
    return target.model_dump() | {
        "encryption": {"active_key": "version-1", "keys": {"version-1": "MASTER_KEY"}} | updates
    }


@pytest.mark.parametrize(
    "value", [None, " ", "not-base64", "ä", b64encode(b"short").decode(), "A" * 44]
)
def test_encryption_rejects_missing_or_malformed_key(monkeypatch, target, value):
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": _encrypted(target)}))
    if value is not None:
        monkeypatch.setenv("MASTER_KEY", value)
    else:
        monkeypatch.delenv("MASTER_KEY", raising=False)
    with pytest.raises(ArchiveError, match="Invalid archive encryption key"):
        s3_target(uuid4())


def test_encryption_rejects_reuse_of_s3_credentials(monkeypatch, target):
    account = uuid4()
    other = target.model_dump() | {"access_key_env": "MASTER_KEY"}
    monkeypatch.setenv(
        "ARCHIVE_S3_CONFIG",
        json.dumps({"default": _encrypted(target), "accounts": {str(account): other}}),
    )
    with pytest.raises(ArchiveError, match="separate"):
        s3_target(uuid4())


def test_key_rotation_keeps_encrypted_identity_private_and_stable(monkeypatch, target):
    secret = b64encode(bytes(range(32))).decode()
    monkeypatch.setenv("MASTER_KEY", secret)
    monkeypatch.setenv("NEXT_KEY", b64encode(bytes(range(1, 33))).decode())
    previous = S3Target.model_validate(_encrypted(target))
    rotated = S3Target.model_validate(
        _encrypted(target, active_key="v2", keys={"version-1": "MASTER_KEY", "v2": "NEXT_KEY"})
    )
    assert previous.identity == rotated.identity != target.identity
    assert "MASTER_KEY" not in previous.identity and secret not in repr(previous)
    assert previous.cipher is not None
    assert secret not in repr(previous.cipher)
