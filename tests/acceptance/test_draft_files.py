"""Opt-in persistence for partner applications and interactive draft editing."""

import base64
import json
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin
from pypdf import PdfReader, PdfWriter
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import MAX_BODY_BYTES
from invoices.database import PLATFORM_SCOPES, issue_platform_key
from invoices.persistence.platforms import create_platform

from .test_attachments import _pdf, _post
from .ui_client import post_headers, proxy


def _with_pdf(invoice):
    return invoice | {"attachments": [{"id": "a1", "filename": "Reisekosten.pdf"}]}


def _large_pdf() -> bytes:
    writer = PdfWriter(clone_from=PdfReader(BytesIO(_pdf("red"))))
    writer.add_metadata({"/Subject": "synthetic-" + "x" * MAX_BODY_BYTES})
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _uuid_forms(value: str) -> tuple[str, ...]:
    identifier = UUID(value)
    return str(identifier), str(identifier).upper(), identifier.hex, identifier.hex.upper()


def _draft_uuid_forms(value: str) -> tuple[str, ...]:
    return (*_uuid_forms(value), "{" + value + "}", "urn:uuid:" + value)


@pytest.mark.parametrize("root", ["/v1", "/ui"])
def test_grosse_entwurfsdateien_mit_uuid_varianten(ui, invoice, root):
    client, keys = ui
    auth = {"X-API-Key": keys["first"]} if root == "/v1" else post_headers(client)
    pdf = _large_pdf()
    assert len(pdf) > MAX_BODY_BYTES
    payload = {"invoice": _with_pdf(invoice)}
    created = _post(client, root + "/drafts", payload, pdf, auth)
    assert created.status_code == 201, created.text
    for version, form in enumerate(_draft_uuid_forms(created.json()["id"]), start=1):
        updated = _post(client, root + "/drafts/" + form, payload | {"version": version}, pdf, auth)
        assert updated.status_code == 200, updated.text
        assert updated.json()["version"] == version + 1
    assert _post(client, root + "/drafts/not-a-uuid", payload, pdf, auth).status_code == 413
    assert (
        _post(
            client, root + "/drafts/" + created.json()["id"] + "/delete", payload, pdf, auth
        ).status_code
        == 413
    )
    assert _post(client, root + "/issuer", payload, pdf, auth).status_code == 413


def test_nur_ausdruecklich_gespeicherte_vorschau_hat_entwurf_und_dateien(ui, invoice):
    client, keys = ui
    auth = {"X-API-Key": keys["first"]}
    payload = _with_pdf(invoice)
    payload.pop("template", None)
    data = _pdf("blue")
    preview = "/v1/invoices/preview"
    for query in ("", "?persist=false"):
        result = _post(client, preview + query, payload, data, auth)
        assert result.status_code == 200 and result.content.startswith(b"%PDF")
        assert "X-Draft-Id" not in result.headers and "X-Draft-Version" not in result.headers
    for query in ("?persist=foo", "?persist=false&persist=true"):
        assert _post(client, preview + query, payload, data, auth).status_code == 422
    save = preview + "?persist=true"
    assert _post(client, save, payload, b"broken", auth).status_code == 422
    stale = auth | {"X-Preview-Fingerprint": "0" * 64}
    assert _post(client, save, payload, data, stale).status_code == 409
    assert client.get("/v1/drafts", headers=auth).json() == {"items": [], "total": 0}
    saved = _post(client, save, payload, data, auth)
    assert saved.status_code == 200 and saved.headers["X-Draft-Version"] == "1"
    draft_id = saved.headers["X-Draft-Id"]
    path = "/v1/drafts/" + draft_id
    listing = client.get("/v1/drafts?offset=0", headers=auth).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == draft_id
    assert set(listing["items"][0]) == {"id", "customer", "version", "updated_at"}
    assert client.get(path, headers={"X-API-Key": keys["second"]}).status_code == 404
    detail = client.get(path, headers=auth)
    assert detail.headers["Cache-Control"] == "no-store"
    assert detail.json()["invoice"] == payload
    assert base64.b64decode(detail.json()["files"]["a1"]) == data
    headers = auth | {
        "Idempotency-Key": "saved-preview",
        "X-Draft-Id": draft_id,
        "X-Draft-Version": "1",
        "X-Preview-Fingerprint": saved.headers["X-Preview-Fingerprint"],
    }
    issued = _post(client, "/v1/invoices", payload, data, headers)
    assert issued.json()["status"] == "issued"
    assert client.get(path, headers=auth).status_code == 404
    download = "/v1/invoices/" + issued.json()["id"] + "/attachments/a1"
    assert client.get(download, headers=auth).content == data


@pytest.mark.parametrize("root", ["/v1", "/ui"])
def test_austausch_und_entfernung_mit_versionspruefung(ui, invoice, root):
    client, keys = ui
    auth = {"X-API-Key": keys["first"]} if root == "/v1" else post_headers(client)
    path = root + "/drafts"
    payload = {"invoice": _with_pdf(invoice)}
    first, second = _pdf("red"), _pdf("blue")
    result = _post(client, path, payload, first, auth)
    assert result.status_code == 201
    saved = result.json()
    assert base64.b64decode(saved["files"]["a1"]) == first
    path += "/" + saved["id"]
    payload["version"] = 1
    assert _post(client, path, payload, b"invalid", auth).status_code == 422
    assert client.get(path, headers=auth).json() == saved
    updated = _post(client, path, payload, second, auth)
    assert updated.status_code == 200 and updated.json()["version"] == 2
    assert _post(client, path, payload, first, auth).status_code == 409
    assert base64.b64decode(client.get(path, headers=auth).json()["files"]["a1"]) == second
    cleared = client.post(path, json={"invoice": invoice, "version": 2}, headers=auth)
    assert cleared.status_code == 200 and "files" not in cleared.json()
    assert "attachments" not in client.get(path, headers=auth).json()["invoice"]


def test_bildmetadaten_vor_der_speicherung_entfernen(ui, invoice):
    client, keys = ui
    auth = {"X-API-Key": keys["first"]}
    image = BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Description", "synthetic-private-location")
    Image.new("RGB", (20, 20), "red").save(image, format="PNG", pnginfo=metadata)
    item = {"id": "photo", "filename": "Ort.png", "strip_metadata": True}
    payload = {"invoice": invoice | {"attachments": [item]}}
    result = client.post(
        "/v1/drafts",
        headers=auth,
        data={"invoice": json.dumps(payload)},
        files={"photo": ("Ort.png", image.getvalue(), "image/png")},
    )
    assert result.status_code == 201
    saved = result.json()
    content = base64.b64decode(saved["files"]["photo"])
    assert b"synthetic-private-location" in image.getvalue()
    assert b"synthetic-private-location" not in content
    assert not saved["invoice"]["attachments"][0].get("strip_metadata")
    assert client.get("/ui/new?draft_id=" + saved["id"], headers=proxy()).status_code == 200

    preview = client.post(
        "/v1/invoices/preview?persist=true",
        headers=auth,
        data={"invoice": json.dumps(payload["invoice"])},
        files={"photo": ("Ort.png", image.getvalue(), "image/png")},
    )
    path = "/v1/drafts/" + preview.headers["X-Draft-Id"]
    loaded = client.get(path, headers=auth).json()
    assert loaded["files"] == saved["files"]
    # Reloaded files are already sanitized. Approval must bind these bytes.
    renewed = client.post(
        "/v1/invoices/preview",
        headers=auth,
        data={"invoice": json.dumps(loaded["invoice"])},
        files={"photo": ("Ort.png", content, "image/png")},
    )
    assert renewed.status_code == 200
    assert renewed.headers["X-Preview-Fingerprint"] != preview.headers["X-Preview-Fingerprint"]
    assert client.get("/v1/drafts", headers=auth).json()["total"] == 2


def test_plattform_vorschau_und_liste_trennen_rechte_und_firmen(
    engine: Engine, examples: Path, tmp_path: Path, invoice
):
    with Session(engine) as session, session.begin():
        platform = create_platform(session, "Integration")
        admin = issue_platform_key(session, platform, PLATFORM_SCOPES)
        preview = issue_platform_key(session, platform, ("invoice:preview",))
    with TestClient(create_app(engine, archive_root=tmp_path)) as client:
        auth = {"X-API-Key": admin}
        limited = {"X-API-Key": preview}
        profile = json.loads((examples / "founding-issuer.json").read_bytes())
        for company in ("first", "second"):
            result = client.post(
                "/v1/issuers", json=profile | {"external_id": company}, headers=auth
            )
            assert result.status_code == 201
        root = "/v1/issuers/first"
        url = root + "/invoices/preview"
        assert client.post(url + "?persist=false", json=invoice, headers=limited).status_code == 200
        assert client.post(url + "?persist=true", json=invoice, headers=limited).status_code == 403
        assert client.get(root + "/drafts", headers=limited).status_code == 403
        assert client.get(root + "/drafts", headers=auth).json()["total"] == 0
        result = client.post(url + "?persist=true", json=invoice, headers=auth)
        assert result.headers["X-Draft-Version"] == "1"
        path = root + "/drafts/" + result.headers["X-Draft-Id"]
        pdf = _large_pdf()
        data = {"invoice": _with_pdf(invoice), "version": 1}
        for version, form in enumerate(_uuid_forms(result.headers["X-Draft-Id"]), start=1):
            target = root + "/drafts/" + form
            updated = _post(client, target, data | {"version": version}, pdf, auth)
            assert updated.status_code == 200, updated.text
            assert (
                _post(client, target, data | {"version": version}, pdf, limited).status_code == 403
            )
        assert client.get(root + "/drafts", headers=auth).json()["total"] == 1
        assert client.get("/v1/issuers/second/drafts", headers=auth).json()["total"] == 0
        assert client.get(path.replace("first", "second"), headers=auth).status_code == 404
        assert base64.b64decode(client.get(path, headers=auth).json()["files"]["a1"]) == pdf
