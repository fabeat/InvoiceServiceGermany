"""Exercise account archive settings through the public HTTP API."""

import json
from collections.abc import Iterator
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.archive import ArchiveError
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer


@pytest.fixture
def archive_accounts(
    engine: Engine, examples: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, str]:
    monkeypatch.delenv("ARCHIVE_S3_CONFIG", raising=False)
    # The local hybrid checks still run when veraPDF is unavailable.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        return {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
            "second_id": str(second.issuer_id),
            "archive": issue_key(session, first.issuer_id, ("archive:manage",)),
            "issuer": issue_key(session, first.issuer_id, ("issuer:read", "issuer:write")),
            "reader": issue_key(session, first.issuer_id, ("invoice:read",)),
        }


@pytest.fixture
def archive_api(
    engine: Engine, archive_accounts: dict[str, str], tmp_path: Path
) -> Iterator[tuple[TestClient, dict[str, str], Path]]:
    root = tmp_path / "archive"
    with TestClient(create_app(engine, archive_root=root)) as client:
        yield client, archive_accounts, root


@pytest.fixture
def archive_invoice(examples: Path) -> dict[str, Any]:
    return json.loads((examples / "invoice.json").read_text())


def _headers(token: str, key: str | None = None) -> dict[str, str]:
    headers = {"X-API-Key": token}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _problem(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    problem = response.json()
    assert problem["code"] == code
    assert problem["message"] and len(problem["request_id"]) == 32
    assert response.headers["cache-control"] == "no-store"


def _settings(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get("/v1/issuer/archive", headers=_headers(token))
    assert response.status_code == 200, response.text
    return response.json()


def _change(client: TestClient, token: str, mode: str, version: int):
    return client.put(
        "/v1/issuer/archive", headers=_headers(token), json={"mode": mode, "version": version}
    )


def test_archivrecht_standard_und_versionskonflikte(archive_api) -> None:
    client, tokens, root = archive_api
    _problem(client.get("/v1/issuer/archive"), 401, "unauthorized")
    for key in ("issuer", "reader"):
        _problem(client.get("/v1/issuer/archive", headers=_headers(tokens[key])), 403, "forbidden")
        _problem(_change(client, tokens[key], "disabled", 1), 403, "forbidden")
    _problem(client.get("/v1/issuer", headers=_headers(tokens["archive"])), 403, "forbidden")
    initial = _settings(client, tokens["archive"])
    assert initial == {"mode": "local", "version": 1, "locked": False, "s3_available": False}
    assert _settings(client, tokens["second"]) == initial
    _problem(_change(client, tokens["archive"], "s3", 1), 409, "archive_unavailable")
    assert _settings(client, tokens["archive"]) == initial
    changed = _change(client, tokens["archive"], "disabled", 1)
    assert changed.status_code == 200, changed.text
    assert changed.json() == initial | {"mode": "disabled", "version": 2}
    _problem(_change(client, tokens["archive"], "local", 1), 409, "archive_changed")
    assert _settings(client, tokens["archive"]) == changed.json()
    assert _settings(client, tokens["second"]) == initial
    assert not root.exists()


def test_vorschau_und_validierungsfehler_sperren_die_archivwahl_nicht(
    archive_api, archive_invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, tokens, root = archive_api
    auth = _headers(tokens["first"])
    before = _settings(client, tokens["archive"])
    preview = client.post("/v1/invoices/preview", headers=auth, json=archive_invoice)
    assert preview.status_code == 200, preview.text
    assert _settings(client, tokens["archive"]) == before

    def reject(_: bytes) -> None:
        raise ValueError("Synthetic validation failure")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.documents.validation.check_pdfa", reject)
        failed = client.post(
            "/v1/invoices", headers=_headers(tokens["first"], "fehlversuch"), json=archive_invoice
        )
    _problem(failed, 422, "issuance_failed")
    assert _settings(client, tokens["archive"]) == before
    listing = client.get("/v1/invoices", headers=auth)
    assert listing.status_code == 200 and listing.json()["items"] == []
    changed = _change(client, tokens["archive"], "disabled", before["version"])
    assert changed.status_code == 200, changed.text
    assert not root.exists()
    issued = client.post(
        "/v1/invoices", headers=_headers(tokens["first"], "fehlversuch"), json=archive_invoice
    )
    assert issued.status_code == 200, issued.text
    assert issued.json()["number"].endswith("-000001")
    assert _settings(client, tokens["archive"])["locked"] is True


def test_ohne_archiv_bleiben_originale_storno_und_wiederholung_verfuegbar(
    archive_api, archive_invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, tokens, root = archive_api
    assert _change(client, tokens["archive"], "disabled", 1).status_code == 200
    stored: list[bytes] = []

    def unexpected_store(self, issuer_id, invoice_id, pdf):
        stored.append(pdf)
        raise ArchiveError("Archive must be disabled")

    monkeypatch.setattr("invoices.archive.LocalArchive.store", unexpected_store)
    auth = _headers(tokens["first"])
    headers = _headers(tokens["first"], "original")
    issued = client.post("/v1/invoices", headers=headers, json=archive_invoice)
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert record["status"] == "issued"
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=auth)
    xml = client.get(path + "/xml", headers=auth)
    assert pdf.status_code == xml.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert PdfReader(BytesIO(pdf.content)).attachments == {"factur-x.xml": [xml.content]}
    repeated = client.post("/v1/invoices", headers=headers, json=archive_invoice)
    assert repeated.status_code == 200 and repeated.json()["id"] == record["id"]
    assert client.get(path + "/pdf", headers=auth).content == pdf.content
    assert client.get(path + "/xml", headers=auth).content == xml.content
    cancel_headers = _headers(tokens["first"], "storno")
    reason = {"reason": "Fehler im synthetischen Auftrag"}
    cancelled = client.post(path + "/cancellations", headers=cancel_headers, json=reason)
    assert cancelled.status_code == 200, cancelled.text
    cancellation = cancelled.json()
    assert cancellation["status"] == "issued" and cancellation["original_id"] == record["id"]
    assert cancellation["gross_cents"] == -record["gross_cents"]
    cancel_path = f"/v1/invoices/{cancellation['id']}"
    cancel_pdf = client.get(cancel_path + "/pdf", headers=auth)
    cancel_xml = client.get(cancel_path + "/xml", headers=auth)
    assert cancel_pdf.status_code == cancel_xml.status_code == 200
    assert PdfReader(BytesIO(cancel_pdf.content)).attachments == {
        "factur-x.xml": [cancel_xml.content]
    }
    repeated_cancel = client.post(path + "/cancellations", headers=cancel_headers, json=reason)
    assert repeated_cancel.status_code == 200 and repeated_cancel.json()["id"] == cancellation["id"]
    assert client.get(cancel_path + "/pdf", headers=auth).content == cancel_pdf.content
    _problem(_change(client, tokens["archive"], "local", 2), 409, "archive_locked")
    for suffix in ("", "/pdf", "/xml"):
        _problem(
            client.get(path + suffix, headers=_headers(tokens["second"])), 404, "invoice_missing"
        )
        _problem(
            client.get(cancel_path + suffix, headers=_headers(tokens["second"])),
            404,
            "invoice_missing",
        )
    _problem(
        client.post(
            path + "/cancellations", headers=_headers(tokens["second"], "fremd"), json=reason
        ),
        404,
        "invoice_missing",
    )
    assert _settings(client, tokens["second"])["locked"] is False
    assert not stored and not root.exists()


def test_ausstehender_beleg_sperrt_archivwahl_bis_zum_wiederanlauf(
    archive_api, archive_invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, tokens, root = archive_api

    def unavailable(self, issuer_id, invoice_id, pdf):
        raise ArchiveError("Synthetic archive outage")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.archive.LocalArchive.store", unavailable)
        pending = client.post(
            "/v1/invoices", headers=_headers(tokens["first"], "pending"), json=archive_invoice
        )
    assert pending.status_code == 202, pending.text
    assert pending.json()["status"] == "archive_pending"
    settings = _settings(client, tokens["archive"])
    assert settings["mode"] == "local" and settings["locked"] is True
    _problem(
        _change(client, tokens["archive"], "disabled", settings["version"]), 409, "archive_locked"
    )
    path = f"/v1/invoices/{pending.json()['id']}"
    _problem(client.get(path + "/pdf", headers=_headers(tokens["first"])), 409, "invoice_conflict")
    _problem(client.get(path + "/xml", headers=_headers(tokens["first"])), 409, "invoice_conflict")
    assert not root.exists()
    monkeypatch.setattr("invoices.jobs.time", lambda: 5_000_000_000)
    recovered = client.post(
        "/v1/invoices", headers=_headers(tokens["first"], "pending"), json=archive_invoice
    )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["id"] == pending.json()["id"]
    assert recovered.json()["sha256"] == pending.json()["sha256"]
    assert recovered.json()["status"] == "issued"
    assert client.get(path + "/pdf", headers=_headers(tokens["first"])).status_code == 200
    assert _settings(client, tokens["archive"])["locked"] is True


def test_geaenderter_globaler_pfad_leitet_gesperrtes_ziel_nicht_um(
    archive_api, archive_invoice, engine: Engine, tmp_path: Path
) -> None:
    client, tokens, root = archive_api
    issued = client.post(
        "/v1/invoices", headers=_headers(tokens["first"], "original"), json=archive_invoice
    )
    assert issued.status_code == 200, issued.text
    path = f"/v1/invoices/{issued.json()['id']}"
    auth = _headers(tokens["first"])
    original = client.get(path + "/pdf", headers=auth)
    assert original.status_code == 200 and any(root.rglob("*.pdf"))
    assert _settings(client, tokens["archive"])["locked"] is True
    other_root = tmp_path / "other-archive"
    with TestClient(create_app(engine, archive_root=other_root)) as other:
        assert _settings(other, tokens["archive"])["locked"] is True
        for suffix in ("/pdf", "/xml"):
            _problem(other.get(path + suffix, headers=auth), 503, "archive_unavailable")
        assert not other_root.exists()
    assert client.get(path + "/pdf", headers=auth).content == original.content


@pytest.mark.parametrize("config_error", ["malformed", "foreign_override"])
def test_ungueltige_s3_konfiguration_sperrt_lokale_archivwahl_nicht(
    archive_api, monkeypatch: pytest.MonkeyPatch, config_error: str
) -> None:
    client, tokens, root = archive_api
    raw = (
        "{"
        if config_error == "malformed"
        else json.dumps({"accounts": {tokens["second_id"]: {"bucket": "invalid"}}})
    )
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", raw)
    initial = _settings(client, tokens["archive"])
    assert initial == {"mode": "local", "version": 1, "locked": False, "s3_available": False}
    disabled = _change(client, tokens["archive"], "disabled", initial["version"])
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["mode"] == "disabled" and disabled.json()["s3_available"] is False
    local = _change(client, tokens["archive"], "local", disabled.json()["version"])
    assert local.status_code == 200, local.text
    current = local.json()
    assert current["mode"] == "local" and current["s3_available"] is False
    _problem(
        _change(client, tokens["archive"], "s3", current["version"]), 409, "archive_unavailable"
    )
    assert _settings(client, tokens["archive"]) == current
    assert not root.exists()


def test_ungueltiger_lokaler_pfad_verbraucht_keine_nummer_und_sperrt_nicht(
    engine: Engine,
    archive_accounts: dict[str, str],
    archive_invoice: dict[str, Any],
    tmp_path: Path,
) -> None:
    tokens = archive_accounts
    invalid_root = tmp_path / "bad" / ".." / "archive"
    corrected_root = tmp_path / "archive"
    with TestClient(create_app(engine, archive_root=invalid_root)) as client:
        initial = _settings(client, tokens["archive"])
        failed = client.post(
            "/v1/invoices", headers=_headers(tokens["first"], "lokal"), json=archive_invoice
        )
        _problem(failed, 503, "archive_unavailable")
        assert _settings(client, tokens["archive"]) == initial
        listing = client.get("/v1/invoices", headers=_headers(tokens["first"]))
        assert listing.status_code == 200 and listing.json()["items"] == []
        assert not corrected_root.exists() and not (tmp_path / "bad").exists()

        # A disabled account does not need the invalid local destination.
        changed = _change(client, tokens["second"], "disabled", 1)
        assert changed.status_code == 200, changed.text
        disabled = client.post(
            "/v1/invoices", headers=_headers(tokens["second"], "ohne-archiv"), json=archive_invoice
        )
        assert disabled.status_code == 200, disabled.text
        path = f"/v1/invoices/{disabled.json()['id']}"
        assert client.get(path + "/pdf", headers=_headers(tokens["second"])).status_code == 200
        assert client.get(path + "/xml", headers=_headers(tokens["second"])).status_code == 200
        assert not corrected_root.exists() and not (tmp_path / "bad").exists()

    with TestClient(create_app(engine, archive_root=corrected_root)) as client:
        issued = client.post(
            "/v1/invoices", headers=_headers(tokens["first"], "lokal"), json=archive_invoice
        )
        assert issued.status_code == 200, issued.text
        assert issued.json()["number"].endswith("-000001")
        assert _settings(client, tokens["archive"])["locked"] is True
        assert any(corrected_root.rglob("*.pdf"))
