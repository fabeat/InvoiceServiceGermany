"""Exercise the reference workflow through the public HTTP interface."""

import json
import re
from base64 import b64encode
from collections.abc import Iterator
from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer


@pytest.fixture
def workflow_api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    # The hybrid document checks still run when veraPDF is unavailable.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        # Identical profiles make the issuer boundary independent of display names.
        second = create_issuer(session, profile)
        keys = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
            "reader": issue_key(session, first.issuer_id, ("invoice:read",)),
            "issuer": issue_key(session, first.issuer_id, ("issuer:write",)),
        }
    with TestClient(create_app(engine, archive_root=tmp_path / "archive")) as client:
        yield client, keys


def _headers(token: str, key: str | None = None, fingerprint: str | None = None) -> dict[str, str]:
    headers = {"X-API-Key": token}
    if key is not None:
        headers["Idempotency-Key"] = key
    if fingerprint is not None:
        headers["X-Preview-Fingerprint"] = fingerprint
    return headers


def _problem(response: Any, status: int, code: str, field: str | None = None) -> None:
    assert response.status_code == status, response.text
    problem = response.json()
    assert set(problem) == {"code", "message", "field", "request_id"}
    assert problem["code"] == code
    assert problem["message"] and problem["field"] == field
    assert re.fullmatch(r"[0-9a-f]{32}", problem["request_id"])
    assert response.headers["cache-control"] == "no-store"


def _lose_response(client: TestClient, path: str, payload: dict[str, Any], headers: dict[str, str]):
    response = client.post(path, json=payload, headers=headers)
    # TestClient has completed the server request. Drop the reply before the client can use it.
    assert response.status_code == 200
    response.close()
    raise TimeoutError("Synthetic connection loss after server completion")


def _content_digest(response: Any) -> None:
    digest = b64encode(sha256(response.content).digest()).decode("ascii")
    assert response.headers["content-digest"] == f"sha-256=:{digest}:"


def _original(client: TestClient, token: str, record: dict[str, Any]) -> tuple[bytes, bytes]:
    path = f"/v1/invoices/{record['id']}"
    auth = _headers(token)
    pdf = client.get(path + "/pdf", headers=auth)
    xml = client.get(path + "/xml", headers=auth)
    assert pdf.status_code == xml.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert xml.headers["content-type"].startswith("application/xml")
    assert pdf.headers["cache-control"] == xml.headers["cache-control"] == "no-store"
    for extension, response in (("pdf", pdf), ("xml", xml)):
        _content_digest(response)
        assert response.headers["content-disposition"] == (
            f'attachment; filename="{record["number"]}.{extension}"'
        )
        assert response.headers["x-content-type-options"] == "nosniff"
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    reader = PdfReader(BytesIO(pdf.content))
    assert dict(reader.attachments) == {"factur-x.xml": [xml.content]}
    assert ET.fromstring(xml.content).findtext(".//{*}ExchangedDocument/{*}ID") == record["number"]
    return pdf.content, xml.content


def test_referenzfall_nach_verlorener_antwort_und_vollstorno(
    workflow_api: tuple[TestClient, dict[str, str]], invoice: dict[str, Any], examples: Path
) -> None:
    client, keys = workflow_api
    auth = _headers(keys["first"])
    preview = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert preview.status_code == 200, preview.text
    _content_digest(preview)
    assert preview.headers["content-type"] == "application/pdf"
    assert preview.headers["cache-control"] == "no-store"
    assert preview.headers["content-disposition"] == 'inline; filename="entwurf.pdf"'
    fingerprint = preview.headers["x-preview-fingerprint"]
    assert re.fullmatch(r"[0-9a-f]{64}", fingerprint)
    issue_headers = _headers(keys["first"], "referenzfall", fingerprint)

    with pytest.raises(TimeoutError, match="after server completion"):
        _lose_response(client, "/v1/invoices", invoice, issue_headers)

    listing = client.get("/v1/invoices", headers=auth)
    assert listing.status_code == 200, listing.text
    assert len(listing.json()["items"]) == 1
    record = listing.json()["items"][0]
    assert record["status"] == "issued"
    assert (record["net_cents"], record["tax_cents"], record["gross_cents"]) == (
        320000,
        60800,
        380800,
    )
    pdf, xml = _original(client, keys["first"], record)
    assert ET.fromstring(xml).findtext(".//{*}GrandTotalAmount") == "3808.00"

    updated = client.patch(
        "/v1/issuer",
        json={"name": "Neue Kanzlei"},
        headers=_headers(keys["first"]) | {"X-Issuer-Version": "1"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2

    replay = client.post("/v1/invoices", json=invoice, headers=issue_headers)
    assert replay.status_code == 200, replay.text
    assert replay.headers["location"] == f"/v1/invoices/{record['id']}"
    assert replay.json() == record
    assert _original(client, keys["first"], replay.json()) == (pdf, xml)

    path = f"/v1/invoices/{record['id']}"
    reason = json.loads((examples / "cancellation.json").read_text())
    cancel_headers = _headers(keys["first"], "referenzfall-storno")
    with pytest.raises(TimeoutError, match="after server completion"):
        _lose_response(client, path + "/cancellations", reason, cancel_headers)
    cancelled = client.post(path + "/cancellations", json=reason, headers=cancel_headers)
    assert cancelled.status_code == 200, cancelled.text
    credit = cancelled.json()
    assert cancelled.headers["location"] == f"/v1/invoices/{credit['id']}"
    assert credit["status"] == "issued" and credit["original_id"] == record["id"]
    assert credit["number"] != record["number"]
    assert (credit["net_cents"], credit["tax_cents"], credit["gross_cents"]) == (
        -320000,
        -60800,
        -380800,
    )
    _, credit_xml = _original(client, keys["first"], credit)
    credit_root = ET.fromstring(credit_xml)
    assert credit_root.findtext(".//{*}ExchangedDocument/{*}TypeCode") == "381"
    assert (
        credit_root.findtext(".//{*}InvoiceReferencedDocument/{*}IssuerAssignedID")
        == record["number"]
    )
    detail = client.get(path, headers=auth)
    assert detail.status_code == 200 and detail.json()["cancellation_id"] == credit["id"]
    assert _original(client, keys["first"], record) == (pdf, xml)
    assert len(client.get("/v1/invoices", headers=auth).json()["items"]) == 2


def test_rechte_fremde_belege_und_stabiler_fehlervertrag(
    workflow_api: tuple[TestClient, dict[str, str]], invoice: dict[str, Any]
) -> None:
    client, keys = workflow_api
    issue_headers = _headers(keys["first"], "auftrag")
    _problem(client.post("/v1/invoices", json=invoice), 401, "unauthorized")
    _problem(
        client.post("/v1/invoices", json=invoice, headers=_headers(keys["reader"], "a")),
        403,
        "forbidden",
    )
    issued = client.post("/v1/invoices", json=invoice, headers=issue_headers)
    assert issued.status_code == 200, issued.text
    path = f"/v1/invoices/{issued.json()['id']}"
    for suffix in ("", "/pdf", "/xml"):
        _problem(
            client.get(path + suffix, headers=_headers(keys["second"])), 404, "invoice_missing"
        )
        _problem(client.get(path + suffix, headers=_headers(keys["issuer"])), 403, "forbidden")
    _problem(
        client.post(
            path + "/cancellations",
            json={"reason": "Fehler"},
            headers=_headers(keys["second"], "storno"),
        ),
        404,
        "invoice_missing",
    )
    _problem(
        client.post(
            path + "/cancellations",
            json={"reason": "Fehler"},
            headers=_headers(keys["reader"], "storno"),
        ),
        403,
        "forbidden",
    )
    changed = invoice | {"external_reference": "Anderer Auftrag"}
    _problem(
        client.post("/v1/invoices", json=changed, headers=issue_headers), 409, "invoice_conflict"
    )
    invoice["lines"][0]["tax_category"] = "small_business"
    invalid = client.post("/v1/invoices/preview", json=invoice, headers=_headers(keys["first"]))
    _problem(invalid, 422, "invalid_lines", "body.lines.0.tax_category")
    listing = client.get("/v1/invoices", headers=_headers(keys["first"]))
    assert listing.status_code == 200 and len(listing.json()["items"]) == 1


@pytest.mark.parametrize("stored", [True, False], ids=["gespeichert", "nicht-gespeichert"])
def test_wiederaufnahme_am_folgetag(
    workflow_api: tuple[TestClient, dict[str, str]],
    invoice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    stored: bool,
) -> None:
    client, keys = workflow_api
    auth = _headers(keys["first"])
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 12, 18))
    preview = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert preview.status_code == 200, preview.text
    fingerprint = preview.headers["x-preview-fingerprint"]
    issue_headers = _headers(keys["first"], "folgetag", fingerprint)
    prior = None
    original = None
    if stored:
        with pytest.raises(TimeoutError, match="after server completion"):
            _lose_response(client, "/v1/invoices", invoice, issue_headers)
        listing = client.get("/v1/invoices", headers=auth)
        assert listing.status_code == 200
        assert len(listing.json()["items"]) == 1
        prior = listing.json()["items"][0]
        assert prior["status"] == "issued" and prior["issue_date"] == "2026-12-18"
        original = _original(client, keys["first"], prior)
    else:
        # The first attempt never reached the service, so there is no stored order.
        assert client.get("/v1/invoices", headers=auth).json()["items"] == []

    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 12, 19))
    retry = client.post("/v1/invoices", json=invoice, headers=issue_headers)
    if prior is not None:
        assert retry.status_code == 200, retry.text
        assert retry.json() == prior
        assert retry.headers["location"] == f"/v1/invoices/{prior['id']}"
        assert _original(client, keys["first"], retry.json()) == original
    else:
        _problem(retry, 409, "invoice_conflict")
        assert client.get("/v1/invoices", headers=auth).json()["items"] == []

    _problem(
        client.post(
            "/v1/invoices/preview",
            json=invoice,
            headers=auth | {"X-Preview-Fingerprint": fingerprint},
        ),
        409,
        "preview_changed",
    )
    fresh = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert fresh.status_code == 200, fresh.text
    new_fingerprint = fresh.headers["x-preview-fingerprint"]
    assert new_fingerprint != fingerprint
    # Only a proven missing order may start a new operation after approval.
    new_headers = _headers(keys["first"], "folgetag" if stored else "folgetag-neu", new_fingerprint)
    confirmed = client.post("/v1/invoices", json=invoice, headers=new_headers)
    if prior is not None:
        # Reusing the stored key with a different approval must conflict.
        _problem(confirmed, 409, "invoice_conflict")
        assert _original(client, keys["first"], prior) == original
    else:
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["issue_date"] == "2026-12-19"
        assert confirmed.json()["number"].endswith("-000001")
        new_original = _original(client, keys["first"], confirmed.json())
        repeated = client.post("/v1/invoices", json=invoice, headers=new_headers)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json() == confirmed.json()
        assert _original(client, keys["first"], repeated.json()) == new_original
    assert len(client.get("/v1/invoices", headers=auth).json()["items"]) == 1


def test_gleiche_daten_und_schluessel_bleiben_ausstellergebunden(
    workflow_api: tuple[TestClient, dict[str, str]], invoice: dict[str, Any]
) -> None:
    client, keys = workflow_api
    first = _headers(keys["first"])
    second = _headers(keys["second"])
    first_preview = client.post("/v1/invoices/preview", json=invoice, headers=first)
    second_preview = client.post("/v1/invoices/preview", json=invoice, headers=second)
    assert first_preview.status_code == second_preview.status_code == 200
    first_digest = first_preview.headers["x-preview-fingerprint"]
    second_digest = second_preview.headers["x-preview-fingerprint"]
    assert first_digest != second_digest
    first_order = _headers(keys["first"], "gleicher-schluessel", first_digest)
    issued = client.post("/v1/invoices", json=invoice, headers=first_order)
    assert issued.status_code == 200, issued.text
    _problem(
        client.post(
            "/v1/invoices/preview",
            json=invoice,
            headers=second | {"X-Preview-Fingerprint": first_digest},
        ),
        409,
        "preview_changed",
    )
    _problem(
        client.post(
            "/v1/invoices",
            json=invoice,
            headers=_headers(keys["second"], "gleicher-schluessel", first_digest),
        ),
        409,
        "invoice_conflict",
    )
    assert client.get("/v1/invoices", headers=second).json()["items"] == []
    other = client.post(
        "/v1/invoices",
        json=invoice,
        headers=_headers(keys["second"], "gleicher-schluessel", second_digest),
    )
    assert other.status_code == 200, other.text
    assert other.json()["id"] != issued.json()["id"]
    for own, foreign, token, foreign_token in (
        (issued.json(), other.json(), keys["first"], keys["second"]),
        (other.json(), issued.json(), keys["second"], keys["first"]),
    ):
        own_listing = client.get("/v1/invoices", headers=_headers(token))
        assert own_listing.status_code == 200 and own_listing.json()["items"] == [own]
        _original(client, token, own)
        for suffix in ("", "/pdf", "/xml"):
            _problem(
                client.get(f"/v1/invoices/{foreign['id']}{suffix}", headers=_headers(token)),
                404,
                "invoice_missing",
            )
        _problem(
            client.get(f"/v1/invoices/{own['id']}", headers=_headers(foreign_token)),
            404,
            "invoice_missing",
        )


def test_openapi_beschreibt_status_und_wiederholungsheader(
    workflow_api: tuple[TestClient, dict[str, str]],
) -> None:
    client, _ = workflow_api
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    for path in ("/v1/invoices", "/v1/invoices/{invoice_id}/cancellations"):
        responses = paths[path]["post"]["responses"]
        for status in ("200", "202"):
            assert responses[status]["headers"]["Location"]["schema"]["type"] == "string"
        for status in ("202", "503"):
            schema = responses[status]["headers"]["Retry-After"]["schema"]
            assert schema["type"] == "integer" and schema["minimum"] == 1
    for path, method, media_type in (
        ("/v1/invoices/preview", "post", "application/pdf"),
        ("/v1/invoices/{invoice_id}/pdf", "get", "application/pdf"),
        ("/v1/invoices/{invoice_id}/xml", "get", "application/xml"),
    ):
        success = paths[path][method]["responses"]["200"]
        assert media_type in success["content"]
        assert success["headers"]["Content-Digest"]["schema"]["type"] == "string"
