import base64
import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID

import pytest

from invoices.archive.local import ArchiveError
from invoices.archive.s3 import S3Archive, S3Receipt

ISSUER = UUID("00000000-0000-0000-0000-000000000001")
INVOICE = UUID("00000000-0000-0000-0000-000000000002")
PDF = b"%PDF-1.7 synthetic original"
UNTIL = datetime(2035, 1, 1, tzinfo=UTC)
KEY = f"archive/{ISSUER.hex}/{INVOICE.hex}.pdf"


def checksum(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


class FakeS3:
    def __init__(self) -> None:
        self.versioning = {"Status": "Enabled"}
        self.lock = {"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled"}}
        self.version: dict[str, Any] | None = None
        self.list_override: dict[str, Any] | None = None
        self.get_override: dict[str, Any] = {}
        self.puts: list[dict[str, Any]] = []
        self.gets: list[dict[str, Any]] = []
        self.bodies: list[BytesIO] = []
        self.timeout_after_put = False
        self.put_version = "v1"

    def get_bucket_versioning(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs == {"Bucket": "test-bucket"}
        return self.versioning

    def get_object_lock_configuration(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs == {"Bucket": "test-bucket"}
        return self.lock

    def list_object_versions(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs == {"Bucket": "test-bucket", "Prefix": KEY}
        if self.list_override is not None:
            return self.list_override
        versions = []
        if self.version is not None:
            versions = [{"Key": KEY, "VersionId": self.version["VersionId"], "IsLatest": True}]
        return {"IsTruncated": False, "Versions": versions}

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        assert self.version is None
        assert kwargs["Bucket"] == "test-bucket"
        assert kwargs["Key"] == KEY
        assert kwargs["IfNoneMatch"] == "*"
        assert kwargs["ChecksumAlgorithm"] == "SHA256"
        assert kwargs["ChecksumSHA256"] == checksum(kwargs["Body"])
        assert kwargs["ObjectLockMode"] == "COMPLIANCE"
        assert kwargs["ContentType"] == "application/pdf"
        self.puts.append(kwargs)
        self.version = {
            "VersionId": self.put_version,
            "ObjectLockMode": kwargs["ObjectLockMode"],
            "ObjectLockRetainUntilDate": kwargs["ObjectLockRetainUntilDate"],
            "ChecksumSHA256": kwargs["ChecksumSHA256"],
            "ChecksumType": "FULL_OBJECT",
            "ObjectLockLegalHoldStatus": "OFF",
            "content": kwargs["Body"],
        }
        if self.timeout_after_put:
            self.timeout_after_put = False
            raise TimeoutError("sensitive SDK request details")
        return {"VersionId": self.put_version}

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        assert self.version is not None
        assert kwargs == {
            "Bucket": "test-bucket",
            "Key": KEY,
            "VersionId": self.version["VersionId"],
            "ChecksumMode": "ENABLED",
        }
        self.gets.append(kwargs)
        body = BytesIO(self.version["content"])
        self.bodies.append(body)
        return {**self.version, **self.get_override, "Body": body}


@pytest.fixture
def archive() -> tuple[S3Archive, FakeS3]:
    client = FakeS3()
    return S3Archive(client, "test-bucket", "archive/"), client


def test_speichert_und_prueft_bestaetigte_version(archive: tuple[S3Archive, FakeS3]) -> None:
    adapter, client = archive
    requested = UNTIL.astimezone(timezone(timedelta(hours=2))) + timedelta(microseconds=1)
    receipt = adapter.store(ISSUER, INVOICE, PDF, requested)
    assert receipt == S3Receipt(
        "v1", hashlib.sha256(PDF).hexdigest(), UNTIL + timedelta(seconds=1), False
    )
    assert adapter.read(ISSUER, INVOICE, receipt) == PDF
    assert len(client.puts) == 1
    assert len(client.gets) == 2
    assert all(body.closed for body in client.bodies)


def test_timeout_nach_schreiben_wird_ohne_zweites_put_aufgeloest(
    archive: tuple[S3Archive, FakeS3],
) -> None:
    adapter, client = archive
    client.timeout_after_put = True
    with pytest.raises(ArchiveError) as error:
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert "sensitive" not in str(error.value)
    assert error.value.__suppress_context__
    receipt = adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert receipt.version_id == "v1"
    assert len(client.puts) == 1


def test_abweichender_inhalt_oder_kuerzere_sperre_werden_nicht_ersetzt(
    archive: tuple[S3Archive, FakeS3],
) -> None:
    adapter, client = archive
    adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    with pytest.raises(ArchiveError, match="different content"):
        adapter.store(ISSUER, INVOICE, b"other", UNTIL)
    with pytest.raises(ArchiveError, match="too short"):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL + timedelta(days=1))
    assert len(client.puts) == 1


@pytest.mark.parametrize("status", [None, "Suspended", "Disabled"])
def test_ohne_versionierung_kein_schreiben(
    archive: tuple[S3Archive, FakeS3], status: str | None
) -> None:
    adapter, client = archive
    client.versioning = {} if status is None else {"Status": status}
    with pytest.raises(ArchiveError, match="versioning"):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert not client.puts


@pytest.mark.parametrize(
    "lock",
    [
        {},
        {"ObjectLockConfiguration": {}},
        {"ObjectLockConfiguration": {"ObjectLockEnabled": "Disabled"}},
    ],
)
def test_ohne_object_lock_kein_schreiben(
    archive: tuple[S3Archive, FakeS3], lock: dict[str, Any]
) -> None:
    adapter, client = archive
    client.lock = lock
    with pytest.raises(ArchiveError, match="object lock"):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert not client.puts


@pytest.mark.parametrize(
    "listing",
    [
        {},
        {"IsTruncated": True},
        {"IsTruncated": False, "NextKeyMarker": KEY},
        {"IsTruncated": False, "NextVersionIdMarker": "v1"},
        {"IsTruncated": False, "DeleteMarkers": [{"Key": KEY, "VersionId": "d1"}]},
        {
            "IsTruncated": False,
            "Versions": [
                {"Key": KEY, "VersionId": "v1", "IsLatest": True},
                {"Key": KEY, "VersionId": "v0", "IsLatest": False},
            ],
        },
        {"IsTruncated": False, "Versions": [{"Key": KEY, "VersionId": "null", "IsLatest": True}]},
        {"IsTruncated": False, "Versions": [{"Key": KEY, "VersionId": "v1", "IsLatest": False}]},
        {
            "IsTruncated": False,
            "Versions": [{"Key": KEY + ".other", "VersionId": "v1", "IsLatest": True}],
        },
    ],
)
def test_mehrdeutige_versionsliste_sperrt_schreiben_und_lesen(
    archive: tuple[S3Archive, FakeS3], listing: dict[str, Any]
) -> None:
    adapter, client = archive
    receipt = adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    client.list_override = listing
    with pytest.raises(ArchiveError):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    with pytest.raises(ArchiveError):
        adapter.read(ISSUER, INVOICE, receipt)
    assert len(client.puts) == 1


@pytest.mark.parametrize(
    "override",
    [
        {"VersionId": "different"},
        {"DeleteMarker": True},
        {"ObjectLockMode": "GOVERNANCE", "ObjectLockLegalHoldStatus": "ON"},
        {"ObjectLockMode": None},
        {"ObjectLockRetainUntilDate": UNTIL - timedelta(seconds=1)},
        {"ObjectLockRetainUntilDate": None},
        {"ObjectLockRetainUntilDate": UNTIL.replace(tzinfo=None)},
        {"ChecksumSHA256": "incorrect"},
        {"ChecksumSHA256": None},
        {"ChecksumType": "COMPOSITE"},
        {"ObjectLockLegalHoldStatus": "UNKNOWN"},
    ],
)
def test_fehlerhafte_objektmetadaten_schliessen_body_und_verhindern_quittung(
    archive: tuple[S3Archive, FakeS3], override: dict[str, Any]
) -> None:
    adapter, client = archive
    client.get_override = override
    with pytest.raises(ArchiveError):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert client.bodies[-1].closed


def test_legal_hold_bleibt_erhalten_und_ersetzt_keine_compliance(
    archive: tuple[S3Archive, FakeS3],
) -> None:
    adapter, client = archive
    client.get_override = {"ObjectLockLegalHoldStatus": "ON"}
    receipt = adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert receipt.legal_hold
    assert adapter.read(ISSUER, INVOICE, receipt) == PDF
    client.get_override["ObjectLockMode"] = "GOVERNANCE"
    with pytest.raises(ArchiveError, match="compliance"):
        adapter.read(ISSUER, INVOICE, receipt)


def test_lesen_prueft_quittung_und_inhalt(archive: tuple[S3Archive, FakeS3]) -> None:
    adapter, client = archive
    receipt = adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    for changed in (
        replace(receipt, version_id="other"),
        replace(receipt, digest="0" * 64),
        replace(receipt, digest="invalid"),
        replace(receipt, retain_until=UNTIL + timedelta(seconds=1)),
    ):
        with pytest.raises(ArchiveError):
            adapter.read(ISSUER, INVOICE, changed)
    assert client.version is not None
    client.version["content"] = b"altered"
    with pytest.raises(ArchiveError, match="checksum"):
        adapter.read(ISSUER, INVOICE, receipt)
    assert all(body.closed for body in client.bodies)


def test_fehlende_versions_id_nach_put_wird_nicht_quittiert(
    archive: tuple[S3Archive, FakeS3],
) -> None:
    adapter, client = archive
    client.put_version = "null"
    with pytest.raises(ArchiveError, match="version"):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert len(client.puts) == 1
    assert not client.gets


def test_abweichende_versionsliste_nach_put_wird_nicht_quittiert(
    archive: tuple[S3Archive, FakeS3], monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, client = archive
    put = client.put_object

    def put_with_changed_listing(**kwargs: Any) -> dict[str, Any]:
        result = put(**kwargs)
        client.list_override = {
            "IsTruncated": False,
            "Versions": [{"Key": KEY, "VersionId": "v2", "IsLatest": True}],
        }
        return result

    monkeypatch.setattr(client, "put_object", put_with_changed_listing)
    with pytest.raises(ArchiveError, match="version"):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert not client.gets


@pytest.mark.parametrize("operation", ["store_new", "store_retry", "read"])
@pytest.mark.parametrize(
    "listing",
    [
        {"IsTruncated": False, "DeleteMarkers": [{"Key": KEY, "VersionId": "d1"}]},
        {
            "IsTruncated": False,
            "Versions": [
                {"Key": KEY, "VersionId": "v2", "IsLatest": True},
                {"Key": KEY, "VersionId": "v1", "IsLatest": False},
            ],
        },
        {"IsTruncated": False, "Versions": [{"Key": KEY, "VersionId": "v2", "IsLatest": True}]},
        {"IsTruncated": False},
        {"IsTruncated": True},
    ],
)
def test_aenderung_waehrend_get_verhindert_quittung_und_abruf(
    archive: tuple[S3Archive, FakeS3],
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    listing: dict[str, Any],
) -> None:
    adapter, client = archive
    receipt = None if operation == "store_new" else adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    get = client.get_object

    def get_with_changed_listing(**kwargs: Any) -> dict[str, Any]:
        response = get(**kwargs)
        client.list_override = listing
        return response

    monkeypatch.setattr(client, "get_object", get_with_changed_listing)
    with pytest.raises(ArchiveError):
        if operation == "read":
            assert receipt is not None
            adapter.read(ISSUER, INVOICE, receipt)
        else:
            adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    assert len(client.puts) == 1
    assert client.bodies[-1].closed


def test_ungueltiger_datenstrom_wird_geschlossen(
    archive: tuple[S3Archive, FakeS3], monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, client = archive
    body = Mock()
    body.read.return_value = "invalid"
    monkeypatch.setattr(
        client,
        "get_object",
        lambda **kwargs: {
            "Body": body,
            "VersionId": "v1",
            "ObjectLockMode": "COMPLIANCE",
            "ObjectLockRetainUntilDate": UNTIL,
        },
    )
    with pytest.raises(ArchiveError, match="content"):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL)
    body.close.assert_called_once()


def test_eingaben_werden_vor_s3_aufgerufen_geprueft(archive: tuple[S3Archive, FakeS3]) -> None:
    adapter, client = archive
    with pytest.raises(ArchiveError):
        S3Archive(client, "", "")
    with pytest.raises(ArchiveError):
        S3Archive(client, "test-bucket", "missing-slash")
    with pytest.raises(ArchiveError):
        adapter.store(cast(UUID, "invalid"), INVOICE, PDF, UNTIL)
    with pytest.raises(ArchiveError):
        adapter.store(ISSUER, INVOICE, cast(bytes, "invalid"), UNTIL)
    with pytest.raises(ArchiveError):
        adapter.store(ISSUER, INVOICE, PDF, UNTIL.replace(tzinfo=None))
    assert not client.puts


@pytest.mark.parametrize("ungueltige_kennung", [None, "not-a-uuid", 42])
def test_beide_kennungen_werden_vor_s3_aufgerufen_geprueft(
    archive: tuple[S3Archive, FakeS3], ungueltige_kennung: object
) -> None:
    adapter, client = archive
    invalid = cast(UUID, ungueltige_kennung)
    for issuer, invoice in ((invalid, INVOICE), (ISSUER, invalid)):
        with pytest.raises(ArchiveError, match="identifier"):
            adapter.store(issuer, invoice, PDF, UNTIL)
        with pytest.raises(ArchiveError, match="identifier"):
            adapter.read(issuer, invoice, S3Receipt("v1", "0" * 64, UNTIL, False))
    assert not client.puts
    assert not client.gets


@pytest.mark.parametrize("inhalt", [None, "not-bytes", 42])
def test_ungueltige_nutzdaten_werden_vor_s3_aufgerufen_geprueft(
    archive: tuple[S3Archive, FakeS3], inhalt: object
) -> None:
    adapter, client = archive
    with pytest.raises(ArchiveError, match="content"):
        adapter.store(ISSUER, INVOICE, cast(bytes, inhalt), UNTIL)
    assert not client.puts
