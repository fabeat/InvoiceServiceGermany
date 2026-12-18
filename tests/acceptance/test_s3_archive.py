"""Exercise S3 archive selection and recovery through the public HTTP API."""

import base64
import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache, wraps
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.session import get_session
from botocore.validate import validate_parameters
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer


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


def test_timeout_nach_upload_verwendet_vorhandene_version(
    s3_api, invoice, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _, state, root = s3_api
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
        _download(restarted, keys["first"], record["id"])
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
