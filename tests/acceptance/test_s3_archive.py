"""Exercise S3 archive selection and recovery through the public HTTP API."""

import base64
import hashlib
import json
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import cache, wraps
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from uuid import UUID
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.session import get_session
from botocore.validate import validate_parameters
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.archive import LocalArchive
from invoices.archive_settings import freeze_archive
from invoices.contracts import IssuanceSnapshot, Issuer
from invoices.database import SCOPES, issue_key
from invoices.documents.validation import check_xml
from invoices.persistence import Invoice, create_issuer
from invoices.persistence.billing import Counter
from invoices.persistence.receipts import ArchiveReceipt


@cache
def _service_model():
    # Read the installed SDK model without creating a network client.
    return get_session().get_service_model("s3")


def _operation(name: str):
    def decorate(method):
        @wraps(method)
        def checked(self, **kwargs):
            operation = _service_model().operation_model(name)
            validate_parameters(kwargs, operation.input_shape)
            result = method(self, **kwargs)
            validate_parameters(result, operation.output_shape)
            return result

        return checked

    return decorate


@dataclass
class FakeS3:
    versioning: str = "Enabled"
    lock: str = "Enabled"
    timeout_after_put: bool = False
    objects: dict[tuple[str, str, str], list[dict[str, Any]]] = field(default_factory=dict)
    puts: list[dict[str, Any]] = field(default_factory=list)
    clients: list[dict[str, Any]] = field(default_factory=list)

    def create_client(self, service_name: str, **kwargs: Any) -> FakeClient:
        assert service_name == "s3"
        self.clients.append(kwargs)
        return FakeClient(self, kwargs["endpoint_url"])


class FakeClient:
    def __init__(self, state: FakeS3, endpoint: str) -> None:
        self.state = state
        self.endpoint = endpoint

    def close(self) -> None:
        pass

    @_operation("GetBucketVersioning")
    def get_bucket_versioning(self, **kwargs: Any) -> dict[str, Any]:
        return {"Status": self.state.versioning}

    @_operation("GetObjectLockConfiguration")
    def get_object_lock_configuration(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "ObjectLockConfiguration": {
                "ObjectLockEnabled": self.state.lock,
                "Rule": {"DefaultRetention": {"Mode": "COMPLIANCE", "Years": 8}},
            }
        }

    @_operation("ListObjectVersions")
    def list_object_versions(self, **kwargs: Any) -> dict[str, Any]:
        bucket, prefix = kwargs["Bucket"], kwargs.get("Prefix", "")
        versions = []
        markers = []
        for (endpoint, name, key), entries in self.state.objects.items():
            if (endpoint, name) != (self.endpoint, bucket) or not key.startswith(prefix):
                continue
            for index, entry in enumerate(entries):
                item = {"Key": key, "VersionId": entry["VersionId"], "IsLatest": index == 0}
                (markers if entry.get("DeleteMarker") else versions).append(item)
        return {"Versions": versions, "DeleteMarkers": markers, "IsTruncated": False}

    @_operation("PutObject")
    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        self.state.puts.append(kwargs.copy())
        key = (self.endpoint, kwargs["Bucket"], kwargs["Key"])
        entries = self.state.objects.setdefault(key, [])
        assert kwargs["IfNoneMatch"] == "*"
        if entries:
            raise ClientError(
                {
                    "Error": {"Code": "PreconditionFailed"},
                    "ResponseMetadata": {"HTTPStatusCode": 412},
                },
                "PutObject",
            )
        body = kwargs["Body"]
        if hasattr(body, "read"):
            body = body.read()
        checksum = base64.b64encode(hashlib.sha256(body).digest()).decode()
        entry = {
            "Body": body,
            "VersionId": "version-1",
            "ChecksumSHA256": checksum,
            "ObjectLockMode": kwargs.get("ObjectLockMode"),
            "ObjectLockRetainUntilDate": kwargs.get("ObjectLockRetainUntilDate"),
            "ObjectLockLegalHoldStatus": "OFF",
        }
        entries.insert(0, entry)
        if self.state.timeout_after_put:
            self.state.timeout_after_put = False
            raise ReadTimeoutError(endpoint_url=self.endpoint)
        return {"VersionId": entry["VersionId"], "ChecksumSHA256": checksum}

    @_operation("GetObject")
    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["ChecksumMode"] == "ENABLED"
        entries = self.state.objects.get((self.endpoint, kwargs["Bucket"], kwargs["Key"]), [])
        for entry in entries:
            if entry["VersionId"] == kwargs.get("VersionId") and not entry.get("DeleteMarker"):
                return entry | {"Body": BytesIO(entry["Body"])}
        raise ClientError({"Error": {"Code": "NoSuchVersion"}}, "GetObject")


def _headers(token: str, key: str | None = None) -> dict[str, str]:
    headers = {"X-API-Key": token}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _problem(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert response.headers["cache-control"] == "no-store"


def _config(**updates: Any) -> dict[str, Any]:
    return {
        "endpoint": "https://s3.example.org",
        "region": "eu-central-1",
        "bucket": "invoice-test",
        "prefix": "abc/",
        "access_key_env": "TEST_ACCESS",
        "secret_key_env": "TEST_SECRET",
        "retention_years": 8,
    } | updates


@pytest.fixture
def s3_api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str], str, FakeS3, Path]]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        issuer_id = str(first.issuer_id)
        keys = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
        }
    state = FakeS3()

    def create_client(_session: Any, service_name: str, **kwargs: Any) -> FakeClient:
        return state.create_client(service_name, **kwargs)

    monkeypatch.setattr("botocore.session.Session.create_client", create_client)
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    monkeypatch.setenv("TEST_ACCESS", "synthetic-access")
    monkeypatch.setenv("TEST_SECRET", "synthetic-secret")
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": _config(), "accounts": {}}))
    root = tmp_path / "local-archive"
    with TestClient(create_app(engine, archive_root=root)) as client:
        yield client, keys, issuer_id, state, root


def _settings(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get("/v1/issuer/archive", headers=_headers(token))
    assert response.status_code == 200, response.text
    return response.json()


def _select(client: TestClient, token: str, mode: str = "s3", version: int = 1):
    return client.put(
        "/v1/issuer/archive", headers=_headers(token), json={"mode": mode, "version": version}
    )


def _issue(client: TestClient, token: str, invoice: dict[str, Any], key: str = "original"):
    return client.post("/v1/invoices", headers=_headers(token, key), json=invoice)


def _download(client: TestClient, token: str, invoice_id: str) -> tuple[bytes, bytes]:
    path = f"/v1/invoices/{invoice_id}"
    pdf = client.get(path + "/pdf", headers=_headers(token))
    xml = client.get(path + "/xml", headers=_headers(token))
    assert pdf.status_code == xml.status_code == 200, (pdf.text, xml.text)
    assert PdfReader(BytesIO(pdf.content)).attachments == {"factur-x.xml": [xml.content]}
    return pdf.content, xml.content


def test_s3_auswahl_ausstellung_und_kontogrenzen(s3_api, invoice) -> None:
    client, keys, _, state, root = s3_api
    assert _settings(client, keys["first"]) == {
        "mode": "local",
        "version": 1,
        "locked": False,
        "s3_available": True,
    }
    selected = _select(client, keys["first"])
    assert selected.status_code == 200, selected.text
    assert selected.json()["mode"] == "s3"
    assert _settings(client, keys["second"])["mode"] == "local"

    issued = _issue(client, keys["first"], invoice)
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert record["status"] == "issued"
    assert _settings(client, keys["first"])["locked"] is True
    _problem(
        _select(client, keys["first"], "local", selected.json()["version"]), 409, "archive_locked"
    )
    pdf, _ = _download(client, keys["first"], record["id"])
    assert hashlib.sha256(pdf).hexdigest() == record["sha256"]
    assert len(state.puts) == 1
    put = state.puts[0]
    assert put["Bucket"] == "invoice-test" and put["Key"].startswith("abc/")
    assert put["ObjectLockMode"] == "COMPLIANCE"
    assert put["ObjectLockRetainUntilDate"] > datetime.now(UTC) + timedelta(days=7 * 365)
    assert put["IfNoneMatch"] == "*"
    assert not root.exists()
    for suffix in ("/pdf", "/xml"):
        _problem(
            client.get(f"/v1/invoices/{record['id']}" + suffix, headers=_headers(keys["second"])),
            404,
            "invoice_missing",
        )
    repeated = _issue(client, keys["first"], invoice)
    assert repeated.status_code == 200 and repeated.json()["id"] == record["id"]
    assert len(state.puts) == 1


@pytest.mark.parametrize(
    ("versioning", "lock"), [("Suspended", "Enabled"), ("Enabled", "Disabled")]
)
def test_s3_ohne_versionierung_oder_sperre_wird_abgewiesen(s3_api, versioning, lock) -> None:
    client, keys, _, state, root = s3_api
    state.versioning, state.lock = versioning, lock
    _problem(_select(client, keys["first"]), 409, "archive_unavailable")
    assert _settings(client, keys["first"])["mode"] == "local"
    assert not state.puts and not root.exists()


@pytest.mark.parametrize("encrypted", [False, True])
def test_timeout_nach_upload_verwendet_vorhandene_version(
    s3_api, invoice, engine: Engine, monkeypatch: pytest.MonkeyPatch, encrypted: bool
) -> None:
    client, keys, issuer_id, state, root = s3_api
    if encrypted:
        monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_V1)
        _set_config(monkeypatch, _encrypted_config())
    assert _select(client, keys["first"]).status_code == 200
    state.timeout_after_put = True
    result = _issue(client, keys["first"], invoice)
    assert result.status_code == 202, result.text
    record = result.json()
    path = f"/v1/invoices/{record['id']}"
    for suffix in ("/pdf", "/xml"):
        _problem(
            client.get(path + suffix, headers=_headers(keys["first"])), 409, "invoice_conflict"
        )
    monkeypatch.setattr("invoices.jobs.time", lambda: 5_000_000_000)
    with TestClient(create_app(engine, archive_root=root)) as restarted:
        deadline = monotonic() + 5
        while True:
            response = restarted.get(path, headers=_headers(keys["first"]))
            assert response.status_code == 200, response.text
            if response.json()["status"] == "issued":
                break
            assert monotonic() < deadline, response.text
            sleep(0.02)
        assert response.json()["sha256"] == record["sha256"]
        pdf, _ = _download(restarted, keys["first"], record["id"])
        if encrypted:
            _assert_encrypted_put(state.puts[0], pdf, issuer_id, record["id"])
    result = _issue(client, keys["first"], invoice)
    assert result.status_code == 200 and result.json()["id"] == record["id"], result.text
    _download(client, keys["first"], record["id"])
    assert len(state.puts) == 1
    assert sum(map(len, state.objects.values())) == 1
    assert not root.exists()


def test_zugangsdaten_rotieren_und_verlust_sperrt_abruf(
    s3_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = s3_api
    assert _select(client, keys["first"]).status_code == 200
    issued = _issue(client, keys["first"], invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _download(client, keys["first"], invoice_id)
    monkeypatch.setenv("TEST_ACCESS", "rotated-access")
    monkeypatch.setenv("TEST_SECRET", "rotated-secret")
    assert _download(client, keys["first"], invoice_id) == original
    assert any(
        c.get("aws_access_key_id") == "rotated-access"
        and c.get("aws_secret_access_key") == "rotated-secret"
        for c in state.clients
    )
    monkeypatch.delenv("TEST_SECRET")
    for suffix in ("/pdf", "/xml"):
        _problem(
            client.get(f"/v1/invoices/{invoice_id}" + suffix, headers=_headers(keys["first"])),
            503,
            "archive_unavailable",
        )
    assert not root.exists()
    assert len(state.puts) == 1


def test_geaendertes_s3_ziel_bleibt_gesperrt_ohne_lokalen_ersatz(
    s3_api, invoice, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = s3_api
    assert _select(client, keys["first"]).status_code == 200
    issued = _issue(client, keys["first"], invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _download(client, keys["first"], invoice_id)
    monkeypatch.setenv(
        "ARCHIVE_S3_CONFIG", json.dumps({"default": _config(bucket="other-bucket"), "accounts": {}})
    )
    with TestClient(create_app(engine, archive_root=root)) as other:
        assert _settings(other, keys["first"])["locked"] is True
        for suffix in ("/pdf", "/xml"):
            _problem(
                other.get(f"/v1/invoices/{invoice_id}" + suffix, headers=_headers(keys["first"])),
                503,
                "archive_unavailable",
            )
        changed = _issue(other, keys["first"], invoice, "weiterer-auftrag")
        _problem(changed, 503, "archive_unavailable")
    assert len(state.puts) == 1 and not root.exists()
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": _config(), "accounts": {}}))
    assert _download(client, keys["first"], invoice_id) == original


def test_konto_override_isoliert_ziel_und_zugangsdaten(
    s3_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, issuer_id, state, root = s3_api
    override = _config(
        endpoint="https://other.example.org",
        bucket="other-invoices",
        prefix="tenant/",
        access_key_env="OTHER_ACCESS",
        secret_key_env="OTHER_SECRET",
        retention_years=10,
    )
    monkeypatch.setenv("OTHER_ACCESS", "other-synthetic-access")
    monkeypatch.setenv("OTHER_SECRET", "other-synthetic-secret")
    monkeypatch.setenv(
        "ARCHIVE_S3_CONFIG", json.dumps({"default": _config(), "accounts": {issuer_id: override}})
    )
    for token in keys.values():
        assert _select(client, token).status_code == 200
    first = _issue(client, keys["first"], invoice)
    second = _issue(client, keys["second"], invoice)
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    first_pdf, _ = _download(client, keys["first"], first.json()["id"])
    second_pdf, _ = _download(client, keys["second"], second.json()["id"])
    assert first_pdf != second_pdf
    assert [(p["Bucket"], p["Key"].split("/")[0]) for p in state.puts] == [
        ("other-invoices", "tenant"),
        ("invoice-test", "abc"),
    ]
    assert any(
        c["endpoint_url"] == "https://other.example.org"
        and c["aws_access_key_id"] == "other-synthetic-access"
        for c in state.clients
    )
    for token, invoice_id in (
        (keys["first"], second.json()["id"]),
        (keys["second"], first.json()["id"]),
    ):
        for suffix in ("/pdf", "/xml"):
            _problem(
                client.get(f"/v1/invoices/{invoice_id}" + suffix, headers=_headers(token)),
                404,
                "invoice_missing",
            )
    assert not root.exists()


@pytest.mark.parametrize("damage", ["marker", "second_version", "checksum", "mode", "retention"])
def test_unzuverlaessige_s3_antwort_sperrt_originalabruf(s3_api, invoice, damage) -> None:
    client, keys, _, state, root = s3_api
    assert _select(client, keys["first"]).status_code == 200
    issued = _issue(client, keys["first"], invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    entries = next(iter(state.objects.values()))
    entry = entries[0]
    if damage == "marker":
        entries.insert(0, {"VersionId": "delete-marker", "DeleteMarker": True})
    elif damage == "second_version":
        entries.insert(0, entry | {"VersionId": "version-2"})
    elif damage == "checksum":
        entry["ChecksumSHA256"] = base64.b64encode(b"0" * 32).decode()
    elif damage == "mode":
        entry["ObjectLockMode"] = "GOVERNANCE"
    else:
        entry["ObjectLockRetainUntilDate"] = datetime.now(UTC)
    for suffix in ("/pdf", "/xml"):
        _problem(
            client.get(f"/v1/invoices/{invoice_id}" + suffix, headers=_headers(keys["first"])),
            503,
            "archive_unavailable",
        )
    assert len(state.puts) == 1 and not root.exists()


def test_legal_hold_verhindert_abruf_des_bestaetigten_originals_nicht(s3_api, invoice) -> None:
    client, keys, _, state, root = s3_api
    assert _select(client, keys["first"]).status_code == 200
    issued = _issue(client, keys["first"], invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _download(client, keys["first"], invoice_id)
    next(iter(state.objects.values()))[0]["ObjectLockLegalHoldStatus"] = "ON"
    assert _download(client, keys["first"], invoice_id) == original
    assert len(state.puts) == 1 and not root.exists()


_KEY_V1 = base64.b64encode(bytes(range(32))).decode()
_KEY_V2 = base64.b64encode(bytes(range(32, 64))).decode()
_KEY_OTHER = base64.b64encode(bytes(range(64, 96))).decode()


def _encrypted_config(active: str = "v1", **keys: str) -> dict[str, Any]:
    return _config(encryption={"active_key": active, "keys": keys or {"v1": "TEST_ARCHIVE_V1"}})


def _set_config(monkeypatch: pytest.MonkeyPatch, default: dict[str, Any], **accounts: Any) -> None:
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": default, "accounts": accounts}))


@pytest.fixture
def encrypted_s3(s3_api, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_V1)
    monkeypatch.setenv("TEST_ARCHIVE_V2", _KEY_V2)
    _set_config(monkeypatch, _encrypted_config())
    return s3_api


def _select_encrypted(client: TestClient, token: str, expected: bool = True):
    return client.put(
        "/v1/issuer/archive",
        headers=_headers(token),
        json={"mode": "s3", "version": 1, "s3_encrypted": expected},
    )


def _assert_encrypted_put(put: dict[str, Any], pdf: bytes, issuer_id: str, invoice_id: str) -> None:
    body = put["Body"]
    assert isinstance(body, bytes) and body != pdf
    assert put["Key"] == f"abc/{issuer_id.replace('-', '')}/{invoice_id.replace('-', '')}.enc"
    assert put["ContentType"] == "application/octet-stream"
    assert put["ObjectLockMode"] == "COMPLIANCE" and put["IfNoneMatch"] == "*"
    assert put["ObjectLockRetainUntilDate"] > datetime.now(UTC) + timedelta(days=7 * 365)
    assert put["ChecksumSHA256"] == base64.b64encode(hashlib.sha256(body).digest()).decode()
    assert put["ChecksumAlgorithm"] == "SHA256"
    assert set(put) == {
        "Bucket",
        "Key",
        "Body",
        "ContentType",
        "IfNoneMatch",
        "ChecksumAlgorithm",
        "ChecksumSHA256",
        "ObjectLockMode",
        "ObjectLockRetainUntilDate",
    }
    for private in (b"%PDF-", b"factur-x.xml", _KEY_V1.encode(), _KEY_V2.encode()):
        assert private not in body


def test_verschluesseltes_original_mit_anlage_abruf_und_storno(encrypted_s3, invoice) -> None:
    client, keys, issuer_id, state, root = encrypted_s3
    token = keys["first"]
    auth = _headers(token)
    settings = _settings(client, token)
    assert settings["s3_available"] and settings["s3_encrypted"] is True
    _problem(_select_encrypted(client, token, False), 409, "archive_changed")
    selected = _select_encrypted(client, token)
    assert selected.status_code == 200 and selected.json()["s3_encrypted"] is True
    for value in (_KEY_V1, _KEY_V2, "synthetic-secret"):
        assert value not in selected.text
        assert value not in client.get("/v1/issuer/archive", headers=auth).text

    image = BytesIO()
    Image.new("RGB", (140, 200), "red").save(image, format="PDF")
    attachment = image.getvalue()
    payload = invoice | {
        "attachments": [{"id": "a1", "filename": "Reisekosten.pdf", "description": "Reise"}]
    }
    files = {"a1": ("Reisekosten.pdf", attachment, "application/pdf")}
    issue_headers = _headers(token, "verschluesselte-anlage")
    data = {"invoice": json.dumps(payload)}
    preview = client.post("/v1/invoices/preview", headers=auth, data=data, files=files)
    assert preview.status_code == 200, preview.text
    issue_headers["X-Preview-Fingerprint"] = preview.headers["x-preview-fingerprint"]
    issued = client.post("/v1/invoices", headers=issue_headers, data=data, files=files)
    assert issued.status_code == 200, issued.text
    record = issued.json()
    pdf, xml = _download(client, token, record["id"])
    assert hashlib.sha256(pdf).hexdigest() == record["sha256"]
    assert check_xml(xml) == []
    binary = ET.fromstring(xml).find(".//{*}AttachmentBinaryObject")
    assert binary is not None and base64.b64decode(binary.text or "", validate=True) == attachment
    path = f"/v1/invoices/{record['id']}"
    download = client.get(path + "/attachments/a1", headers=auth)
    assert download.status_code == 200 and download.content == attachment
    assert client.get(path + "/attachments/a1", headers=_headers(keys["second"])).status_code == 404
    assert len(state.puts) == 1
    _assert_encrypted_put(state.puts[0], pdf, issuer_id, record["id"])
    assert attachment not in state.puts[0]["Body"] and xml not in state.puts[0]["Body"]

    cancellation_headers = _headers(token, "verschluesseltes-storno")
    reason = {"reason": "Falsche Zuordnung"}
    cancelled = client.post(path + "/cancellations", headers=cancellation_headers, json=reason)
    assert cancelled.status_code == 200, cancelled.text
    credit = cancelled.json()
    assert credit["original_id"] == record["id"] and credit["gross_cents"] == -record["gross_cents"]
    credit_pdf, credit_xml = _download(client, token, credit["id"])
    assert check_xml(credit_xml) == []
    assert ET.fromstring(credit_xml).find(".//{*}AdditionalReferencedDocument") is None
    assert len(state.puts) == 2
    _assert_encrypted_put(state.puts[1], credit_pdf, issuer_id, credit["id"])
    replay = client.post(path + "/cancellations", headers=cancellation_headers, json=reason)
    assert replay.status_code == 200 and replay.json()["id"] == credit["id"]
    assert _download(client, token, record["id"]) == (pdf, xml)
    assert len(state.puts) == 2 and not root.exists()


@pytest.mark.parametrize(
    "value",
    [None, "kein-base64!", base64.b64encode(b"x" * 31).decode(), _KEY_V1.rstrip("=")],
)
def test_ungueltiger_schluessel_verhindert_auswahl_ohne_klartextfallback(
    encrypted_s3, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    client, keys, _, state, root = encrypted_s3
    if value is None:
        monkeypatch.delenv("TEST_ARCHIVE_V1")
    else:
        monkeypatch.setenv("TEST_ARCHIVE_V1", value)
    settings = _settings(client, keys["first"])
    assert settings["s3_available"] is False
    response = _select_encrypted(client, keys["first"])
    _problem(response, 409, "archive_unavailable")
    for secret in filter(None, (value, _KEY_V1, "synthetic-secret")):
        assert secret not in response.text
    assert _settings(client, keys["first"])["mode"] == "local"
    assert not state.puts and not root.exists()


def test_verschluesselungswahl_und_gebundenes_ziel_koennen_nicht_abgeruestet_werden(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    selected = _select_encrypted(client, token)
    assert selected.status_code == 200
    issued = _issue(client, token, invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _download(client, token, invoice_id)
    settings = _settings(client, token)
    assert settings["locked"] and settings["s3_encrypted"]
    for mode in ("local", "disabled", "s3"):
        _problem(_select(client, token, mode, settings["version"]), 409, "archive_locked")

    # Removing encryption from the operator configuration must never redirect a bound account.
    _set_config(monkeypatch, _config())
    settings = _settings(client, token)
    assert settings["s3_encrypted"] and not settings["s3_available"] and settings["locked"]
    for suffix in ("/pdf", "/xml"):
        _problem(
            client.get(f"/v1/invoices/{invoice_id}" + suffix, headers=_headers(token)),
            503,
            "archive_unavailable",
        )
    _problem(_issue(client, token, invoice, "kein-klartext"), 503, "archive_unavailable")
    assert len(state.puts) == 1 and not root.exists()
    _set_config(monkeypatch, _encrypted_config())
    assert _download(client, token, invoice_id) == original


def test_gebundenes_klartextziel_wird_nicht_nachtraeglich_verschluesselt(
    s3_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = s3_api
    token = keys["first"]
    _problem(_select_encrypted(client, token), 409, "archive_changed")
    assert _select(client, token).status_code == 200
    issued = _issue(client, token, invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _download(client, token, invoice_id)
    assert state.puts[0]["Key"].endswith(".pdf") and state.puts[0]["Body"] == original[0]

    monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_V1)
    _set_config(monkeypatch, _encrypted_config())
    settings = _settings(client, token)
    assert settings["locked"] and not settings["s3_available"]
    _problem(
        client.get(f"/v1/invoices/{invoice_id}/pdf", headers=_headers(token)),
        503,
        "archive_unavailable",
    )
    _problem(_issue(client, token, invoice, "kein-zielwechsel"), 503, "archive_unavailable")
    assert len(state.puts) == 1 and not root.exists()
    _set_config(monkeypatch, _config())
    assert _download(client, token, invoice_id) == original


def test_schluesselrotation_und_isolierte_wiederherstellung(
    encrypted_s3, invoice, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    assert _select_encrypted(client, token).status_code == 200
    first = _issue(client, token, invoice)
    assert first.status_code == 200, first.text
    first_id = first.json()["id"]
    original = _download(client, token, first_id)

    _set_config(monkeypatch, _encrypted_config("v2", v1="TEST_ARCHIVE_V1", v2="TEST_ARCHIVE_V2"))
    second = _issue(client, token, invoice, "nach-rotation")
    assert second.status_code == 200, second.text
    second_id = second.json()["id"]
    second_original = _download(client, token, second_id)
    assert _download(client, token, first_id) == original
    assert len(state.puts) == 2
    next(iter(state.objects.values()))[0]["ObjectLockLegalHoldStatus"] = "ON"
    backup = deepcopy(state.objects)

    # A missing historical key must fail closed even when the new key works.
    _set_config(monkeypatch, _encrypted_config("v2", v2="TEST_ARCHIVE_V2"))
    _problem(
        client.get(f"/v1/invoices/{first_id}/pdf", headers=_headers(token)),
        503,
        "archive_unavailable",
    )
    assert _download(client, token, second_id) == second_original

    # Restore the object store and the historical key in a fresh application instance.
    state.objects.clear()
    _set_config(monkeypatch, _encrypted_config("v2", v1="TEST_ARCHIVE_V1", v2="TEST_ARCHIVE_V2"))
    with TestClient(create_app(engine, archive_root=root)) as restored:
        _problem(
            restored.get(f"/v1/invoices/{first_id}/xml", headers=_headers(token)),
            503,
            "archive_unavailable",
        )
        state.objects.update(deepcopy(backup))
        assert _download(restored, token, first_id) == original
        assert _download(restored, token, second_id) == second_original
    assert next(iter(state.objects.values()))[0]["ObjectLockLegalHoldStatus"] == "ON"
    assert len(state.puts) == 2 and not root.exists()


@pytest.mark.parametrize("damage", ["ciphertext", "wrapped_key", "other_invoice"])
def test_manipulation_mit_passender_s3_pruefsumme_sperrt_ausgabe(
    encrypted_s3, invoice, damage: str
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    assert _select_encrypted(client, token).status_code == 200
    first = _issue(client, token, invoice)
    second = _issue(client, token, invoice, "zweiter-beleg")
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    entries = list(state.objects.values())
    entry = entries[0][0]
    original = entry["Body"]
    if damage == "other_invoice":
        entry["Body"] = entries[1][0]["Body"]
    else:
        body = bytearray(original)
        body[-1 if damage == "ciphertext" else 10] ^= 1
        entry["Body"] = bytes(body)
    entry["ChecksumSHA256"] = base64.b64encode(hashlib.sha256(entry["Body"]).digest()).decode()
    for suffix in ("/pdf", "/xml"):
        response = client.get(
            f"/v1/invoices/{first.json()['id']}" + suffix, headers=_headers(token)
        )
        _problem(response, 503, "archive_unavailable")
        assert _KEY_V1 not in response.text
    assert _download(client, token, second.json()["id"])[0]
    entry["Body"] = original
    entry["ChecksumSHA256"] = base64.b64encode(hashlib.sha256(original).digest()).decode()
    assert _download(client, token, first.json()["id"])[0]
    assert len(state.puts) == 2 and not root.exists()


def test_verschluesselter_konto_override_ist_unabhaengig(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, issuer_id, state, root = encrypted_s3
    monkeypatch.setenv("OTHER_ARCHIVE_KEY", _KEY_OTHER)
    override = _encrypted_config(v1="OTHER_ARCHIVE_KEY") | {
        "endpoint": "https://other.example.org",
        "bucket": "other-invoices",
    }
    _set_config(monkeypatch, _encrypted_config(), **{issuer_id: override})
    for token in keys.values():
        assert _select_encrypted(client, token).status_code == 200
    first = _issue(client, keys["first"], invoice)
    second = _issue(client, keys["second"], invoice)
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    first_original = _download(client, keys["first"], first.json()["id"])
    second_original = _download(client, keys["second"], second.json()["id"])
    assert [put["Bucket"] for put in state.puts] == ["other-invoices", "invoice-test"]
    monkeypatch.delenv("OTHER_ARCHIVE_KEY")
    _problem(
        client.get(f"/v1/invoices/{first.json()['id']}/pdf", headers=_headers(keys["first"])),
        503,
        "archive_unavailable",
    )
    assert _download(client, keys["second"], second.json()["id"]) == second_original
    monkeypatch.setenv("OTHER_ARCHIVE_KEY", _KEY_OTHER)
    assert _download(client, keys["first"], first.json()["id"]) == first_original
    _problem(
        client.get(f"/v1/invoices/{first.json()['id']}/xml", headers=_headers(keys["second"])),
        404,
        "invoice_missing",
    )
    assert len(state.puts) == 2 and not root.exists()


@pytest.mark.parametrize("loss", ["configuration", "key", "wrong_key"])
def test_verlust_und_wiederherstellung_sperren_abruf_und_weitere_ausgabe(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch, loss: str
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    assert _select_encrypted(client, token).status_code == 200
    issued = _issue(client, token, invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _download(client, token, invoice_id)
    if loss == "configuration":
        monkeypatch.delenv("ARCHIVE_S3_CONFIG")
    elif loss == "key":
        monkeypatch.delenv("TEST_ARCHIVE_V1")
    else:
        monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_OTHER)
    for suffix in ("/pdf", "/xml"):
        response = client.get(f"/v1/invoices/{invoice_id}" + suffix, headers=_headers(token))
        _problem(response, 503, "archive_unavailable")
        for secret in (_KEY_V1, _KEY_OTHER, "synthetic-secret"):
            assert secret not in response.text
    _problem(_issue(client, token, invoice, "ohne-schluessel"), 503, "archive_unavailable")
    assert len(state.puts) == 1 and not root.exists()
    monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_V1)
    _set_config(monkeypatch, _encrypted_config())
    assert _download(client, token, invoice_id) == original


def test_s3_schutz_bleibt_vor_der_ersten_ausstellung_erhalten(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, _ = encrypted_s3
    token = keys["first"]
    assert _select_encrypted(client, token).status_code == 200
    _set_config(monkeypatch, _config())
    settings = _settings(client, token)
    assert settings["s3_encrypted"] and not settings["s3_available"] and not settings["locked"]
    _problem(_issue(client, token, invoice), 503, "archive_unavailable")
    _problem(_select(client, token, "s3", 2), 409, "archive_changed")
    assert not state.puts and _settings(client, token) == settings
    _set_config(monkeypatch, _encrypted_config())
    assert _issue(client, token, invoice).status_code == 200
    assert len(state.puts) == 1 and state.puts[0]["Key"].endswith(".enc")


def _reselect_s3(client: TestClient, token: str, version: int, **confirmation: Any):
    return client.put(
        "/v1/issuer/archive",
        headers=_headers(token),
        json={"mode": "s3", "version": version} | confirmation,
    )


def test_klartext_neuauswahl_braucht_bestaetigung_und_bestaetigte_version(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    initial = _settings(client, token)
    assert initial["s3_encrypted"] and initial["s3_available"]
    assert "s3_plaintext_available" not in initial
    selected = _select_encrypted(client, token)
    assert selected.status_code == 200, selected.text
    version = selected.json()["version"]
    assert "s3_plaintext_available" not in selected.json()

    _set_config(monkeypatch, _config())
    settings = _settings(client, token)
    assert settings == {
        "mode": "s3",
        "version": version,
        "locked": False,
        "s3_encrypted": True,
        "s3_available": False,
        "s3_plaintext_available": True,
    }
    other = _settings(client, keys["second"])
    assert other["s3_available"] and "s3_plaintext_available" not in other
    for confirmation in ({}, {"s3_encrypted": None}, {"s3_encrypted": True}):
        _problem(_reselect_s3(client, token, version, **confirmation), 409, "archive_changed")
        assert _settings(client, token) == settings
    _problem(_reselect_s3(client, token, version - 1, s3_encrypted=False), 409, "archive_changed")
    _problem(_issue(client, token, invoice), 503, "archive_unavailable")
    assert _settings(client, token) == settings and not state.puts

    selected = _reselect_s3(client, token, version, s3_encrypted=False)
    assert selected.status_code == 200, selected.text
    assert selected.json() == {
        "mode": "s3",
        "version": version + 1,
        "locked": False,
        "s3_available": True,
    }
    issued = _issue(client, token, invoice)
    assert issued.status_code == 200, issued.text
    pdf, _ = _download(client, token, issued.json()["id"])
    assert len(state.puts) == 1 and state.puts[0]["Key"].endswith(".pdf")
    assert state.puts[0]["Body"] == pdf and not root.exists()
    locked = _settings(client, token)
    assert locked["locked"] and "s3_plaintext_available" not in locked
    _problem(
        _reselect_s3(client, token, locked["version"], s3_encrypted=False), 409, "archive_locked"
    )


@pytest.mark.parametrize(
    ("versioning", "lock"), [("Suspended", "Enabled"), ("Enabled", "Disabled")]
)
def test_klartext_neuauswahl_prueft_objektsperre(
    encrypted_s3, monkeypatch: pytest.MonkeyPatch, versioning: str, lock: str
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    selected = _select_encrypted(client, token)
    assert selected.status_code == 200
    version = selected.json()["version"]
    _set_config(monkeypatch, _config())
    settings = _settings(client, token)
    state.versioning, state.lock = versioning, lock
    _problem(_reselect_s3(client, token, version, s3_encrypted=False), 409, "archive_unavailable")
    assert _settings(client, token) == settings
    assert not state.puts and not root.exists()


@pytest.mark.parametrize("loss", ["missing", "changed", "removed_from_config"])
def test_neuauswahl_entsperrt_keine_fehlenden_oder_geaenderten_schluessel(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch, loss: str
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    selected = _select_encrypted(client, token)
    assert selected.status_code == 200
    version = selected.json()["version"]
    if loss == "missing":
        monkeypatch.delenv("TEST_ARCHIVE_V1")
    elif loss == "changed":
        monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_OTHER)
    else:
        _set_config(monkeypatch, _encrypted_config("v2", v2="TEST_ARCHIVE_V2"))
    settings = _settings(client, token)
    assert settings["s3_encrypted"] and not settings["s3_available"]
    assert "s3_plaintext_available" not in settings
    expected = "archive_unavailable" if loss == "missing" else "archive_changed"
    _problem(_reselect_s3(client, token, version, s3_encrypted=True), 409, expected)
    _problem(_reselect_s3(client, token, version, s3_encrypted=False), 409, expected)
    assert _settings(client, token) == settings
    _problem(_issue(client, token, invoice), 503, "archive_unavailable")
    assert not state.puts and not root.exists()
    monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_V1)
    _set_config(monkeypatch, _encrypted_config())
    issued = _issue(client, token, invoice)
    assert issued.status_code == 200, issued.text
    assert state.puts[0]["Key"].endswith(".enc")


def test_gebundenes_verschluesseltes_ziel_bietet_keinen_klartextwechsel(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = encrypted_s3
    token = keys["first"]
    assert _select_encrypted(client, token).status_code == 200
    issued = _issue(client, token, invoice)
    assert issued.status_code == 200, issued.text
    _set_config(monkeypatch, _config())
    settings = _settings(client, token)
    assert settings["locked"] and settings["s3_encrypted"] and not settings["s3_available"]
    assert "s3_plaintext_available" not in settings
    _problem(
        _reselect_s3(client, token, settings["version"], s3_encrypted=False), 409, "archive_locked"
    )
    assert _settings(client, token) == settings
    assert len(state.puts) == 1 and not root.exists()


def test_s3_quittung_bindet_beide_pruefsummen(encrypted_s3, engine, invoice) -> None:
    client, keys, _, state, _ = encrypted_s3
    token = keys["first"]
    assert _select_encrypted(client, token).status_code == 200
    issued = _issue(client, token, invoice).json()
    with Session(engine) as session:
        receipt = session.query(ArchiveReceipt).one()
        assert receipt.digest == issued["sha256"]
        assert receipt.ciphertext_digest == hashlib.sha256(state.puts[0]["Body"]).hexdigest()
    for digest in (None, "0" * 64):
        with Session(engine) as session, session.begin():
            session.query(ArchiveReceipt).one().ciphertext_digest = digest
        response = client.get(f"/v1/invoices/{issued['id']}/pdf", headers=_headers(token))
        _problem(response, 503, "archive_unavailable")


def test_buchhaltung_verschluesseltes_s3_original_und_schluesselverlust(
    encrypted_s3, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, issuer_id, state, root = encrypted_s3
    token = keys["first"]
    assert _select_encrypted(client, token).status_code == 200
    issued = _issue(client, token, invoice)
    assert issued.status_code == 200, issued.text
    record = issued.json()
    pdf, xml = _download(client, token, record["id"])
    _assert_encrypted_put(state.puts[0], pdf, issuer_id, record["id"])
    period = record["issue_date"][:7]
    endpoint = "/v1/exports/accounting"
    params = {"period": period, "include_xml": "true"}
    response = client.get(endpoint, headers=_headers(token), params=params)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    digest = hashlib.sha256(response.content)
    assert response.headers["content-digest"] == (
        f"sha-256=:{base64.b64encode(digest.digest()).decode()}:"
    )
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["issuer_id"] == issuer_id
        assert manifest["summary"]["gross_cents"] == 380800
        assert archive.read(f"Rechnungen/{record['number']}.pdf") == pdf
        assert archive.read(f"XML/{record['number']}.xml") == xml
        assert manifest["files"] == {
            name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in archive.namelist()
            if name != "manifest.json"
        }

    monkeypatch.delenv("TEST_ARCHIVE_V1")
    missing_key = client.get(endpoint, headers=_headers(token), params=params)
    assert missing_key.status_code == 409, missing_key.text
    assert missing_key.json()["code"] == "export_blocked"
    assert [issue["number"] for issue in missing_key.json()["issues"]] == [record["number"]]
    assert not missing_key.content.startswith(b"PK")

    monkeypatch.setenv("TEST_ARCHIVE_V1", _KEY_V1)
    entry = next(iter(state.objects.values()))[0]
    original_body = entry["Body"]
    entry["Body"] = original_body[:-1] + bytes([original_body[-1] ^ 1])
    entry["ChecksumSHA256"] = base64.b64encode(hashlib.sha256(entry["Body"]).digest()).decode()
    damaged = client.get(endpoint, headers=_headers(token), params=params)
    assert damaged.status_code == 409, damaged.text
    assert damaged.json()["code"] == "export_blocked"
    assert [issue["number"] for issue in damaged.json()["issues"]] == [record["number"]]
    assert not damaged.content.startswith(b"PK")

    entry["Body"] = original_body
    entry["ChecksumSHA256"] = base64.b64encode(hashlib.sha256(original_body).digest()).decode()
    recovered = client.get(endpoint, headers=_headers(token), params=params)
    assert recovered.status_code == 200, recovered.text
    history = client.get(endpoint + "/history", headers=_headers(token)).json()["items"]
    assert [item["result"] for item in history] == ["created", "failed", "failed", "created"]
    assert [item["sha256"] for item in history] == [
        hashlib.sha256(recovered.content).hexdigest(),
        None,
        None,
        digest.hexdigest(),
    ]
    assert all(item["count"] == 1 and item["include_xml"] for item in history)
    assert len(state.puts) == 1 and not root.exists()


def test_altbeleg_nach_update_archivieren_und_unveraendert_abrufen(
    s3_api, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Frozen synthetic output from 00bc1860, before contacts and DAY, stopped
    # after validation. Never rebuild this fixture with the current renderer.
    client, _, _, state, root = s3_api
    fixtures = Path(__file__).with_name("fixtures")
    row = json.loads((fixtures / "legacy.json").read_bytes())
    pdf = (fixtures / "legacy.pdf").read_bytes()
    snapshot = row.pop("snapshot").encode()
    saved = IssuanceSnapshot.model_validate_json(snapshot)
    assert saved.model_dump_json().encode() == snapshot
    assert hashlib.sha256(pdf).hexdigest() == row["digest"]
    issuer_id = saved.issuer.issuer_id
    with monkeypatch.context() as patch, Session(engine) as session, session.begin():
        patch.setattr("invoices.persistence.issuers.uuid4", lambda: issuer_id)
        create_issuer(session, saved.issuer.profile)
        token = issue_key(session, issuer_id, SCOPES)
    assert _select(client, token).status_code == 200
    invoice_id = row.pop("id")
    with Session(engine) as session, session.begin():
        assert freeze_archive(session, issuer_id, LocalArchive(root))
        session.add(Counter(issuer_id=issuer_id, year=saved.issue_date.year, value=1))
        session.add(
            Invoice(
                issuer_id=issuer_id,
                id=UUID(invoice_id),
                operation_key=row.pop("operation_digest"),
                issue_date=saved.issue_date,
                number=saved.number,
                reference=saved.request.external_reference,
                status="archive_pending",
                link_active=1,
                snapshot=snapshot,
                pdf=pdf,
                **row,
            )
        )
    request = json.loads(snapshot)["request"]
    for _ in range(2):
        retry = _issue(client, token, request)
        assert retry.status_code == 200, retry.text
        assert retry.json()["status"] == "issued" and retry.json()["id"] == invoice_id
        assert retry.json()["tax_cents"] == 51200
    assert len(state.puts) == 1
    assert state.puts[0]["ObjectLockRetainUntilDate"] == datetime(2035, 1, 1, tzinfo=UTC)
    original, xml = _download(client, token, invoice_id)
    assert original == pdf and b"DefinedTradeContact" not in xml
    assert _settings(client, token)["locked"]
    headers = _headers(token) | {"X-Issuer-Version": "1"}
    profile = client.patch("/v1/issuer", headers=headers, json={"contact": {"name": "Klara"}})
    assert profile.status_code == 200, profile.text
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 12, 22))
    request["lines"][0]["unit"] = "DAY"
    new = _issue(client, token, request, "new")
    assert new.status_code == 200 and new.json()["number"] == "RE-2026-000002"
    assert new.json()["tax_cents"] == 60800
    assert b"Klara" in _download(client, token, new.json()["id"])[1]
    assert _download(client, token, invoice_id) == (pdf, xml)
    assert len(state.puts) == 2 and len(state.objects) == 2
    credit = client.post(
        f"/v1/invoices/{invoice_id}/cancellations",
        headers=_headers(token, "cancel-old"),
        json={"reason": "Korrektur"},
    )
    assert credit.status_code == 200, credit.text
    assert credit.json()["tax_cents"] == -51200
    assert _download(client, token, invoice_id) == (pdf, xml)
    export = client.get(
        "/v1/exports/accounting",
        headers=_headers(token),
        params={"period": "2026-12", "include_xml": "true"},
    )
    assert export.status_code == 200, export.text
    with ZipFile(BytesIO(export.content)) as archive:
        assert archive.read(f"Rechnungen/{saved.number}.pdf") == pdf
        assert archive.read(f"XML/{saved.number}.xml") == xml
