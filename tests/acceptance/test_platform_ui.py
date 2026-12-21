"""Admin and single-company UI boundaries using disposable data."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.database import PlatformEvent, key_digest
from invoices.persistence.platforms import create_platform, register_company
from invoices.platform_contracts import REGISTRATION_EXAMPLE, Registration

from .test_attachments import _post
from .test_draft_files import _large_pdf, _uuid_forms, _with_pdf
from .ui_client import ORIGIN, PROVIDER, SECRET, CsrfMetadata, proxy


@pytest.fixture
def admin_ui(engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    with Session(engine) as session, session.begin():
        platform = create_platform(session, "Kanzleien")
        other = create_platform(session, "Andere Plattform")
        company = register_company(
            session,
            other,
            Registration.model_validate(REGISTRATION_EXAMPLE | {"name": "Geheim GmbH"}),
        )
    grants = [
        {"role": "admin", "platform_id": str(platform), "sub": "admin"},
        {"role": "admin", "platform_id": str(other), "sub": "other"},
        {"role": "admin", "platform_id": str(uuid4()), "sub": "missing"},
        {
            "role": "editor",
            "issuer_id": str(company.issuer_id),
            "manage_issuer": True,
            "sub": "editor",
        },
    ]
    for name, value in {
        "UI_PROVIDER": PROVIDER,
        "UI_ORIGIN": ORIGIN,
        "UI_PROXY_SECRET": SECRET,
        "UI_ENABLED": "true",
        "UI_ACCESS": json.dumps([grant | {"provider": PROVIDER} for grant in grants]),
    }.items():
        monkeypatch.setenv(name, value)
    with TestClient(create_app(engine, archive_root=tmp_path), base_url=ORIGIN) as client:
        yield client, f"/ui/c/{company.issuer_id}"


def auth(client: TestClient, root: str = "/ui", sub: str = "admin"):
    page = client.get(root + "/admin", headers=proxy(sub))
    assert page.status_code == 200
    metadata = CsrfMetadata()
    metadata.feed(page.text)
    assert metadata.token
    return proxy(sub) | {"Origin": ORIGIN, "X-CSRF-Token": metadata.token}


@pytest.mark.parametrize("variant", range(4), ids=["lower", "upper", "compact", "compact-upper"])
def test_plattform_oberflaeche_erkennt_uuid_varianten_bei_dateien(
    admin_ui, invoice, monkeypatch, variant
):
    client, root = admin_ui
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    company = _uuid_forms(root.rsplit("/", 1)[1])[variant]
    headers = auth(client, root, "other")
    pdf = _large_pdf()
    payload = _with_pdf(invoice)
    created = _post(client, root + "/drafts", {"invoice": payload}, pdf, headers)
    assert created.status_code == 201, created.text
    draft_id = _uuid_forms(created.json()["id"])[variant]
    prefix = "/ui/c/" + company
    target = f"{prefix}/drafts/{draft_id}"
    update = {"invoice": payload, "version": 1}
    assert _post(client, target, update, pdf, headers | proxy("admin")).status_code == 403
    updated = _post(client, target, update, pdf, headers)
    assert updated.status_code == 200, updated.text
    preview = _post(client, prefix + "/preview", payload, pdf, headers)
    assert preview.status_code == 200, preview.text
    assert _post(client, prefix + "/issue", payload, pdf, headers).status_code == 403
    assert _post(client, prefix + "/issue/status", payload, pdf, headers).status_code == 413
    issued = _post(
        client,
        prefix + "/issue",
        payload,
        pdf,
        headers
        | {
            "X-Confirm": "issue",
            "Idempotency-Key": str(uuid4()),
            "X-Preview-Fingerprint": preview.headers["X-Preview-Fingerprint"],
        },
    )
    assert issued.status_code == 200, issued.text


def test_getrennte_unternehmen_und_tabs(admin_ui):
    client, foreign = admin_ui
    page = client.get("/ui/", headers=proxy("admin"))
    assert page.url.path == "/ui/admin" and "Geheim GmbH" not in page.text
    for route in ("/ui/admin.js", "/ui/admin.css", "/ui/http.js", "/ui/app.js"):
        assert client.get(route, headers=proxy("admin")).status_code == 200
    for route in ("/ui/admin", foreign + "/admin", foreign + "/issuer", foreign + "/"):
        assert client.get(route, headers=proxy("editor")).status_code == 403
    assert "Unternehmen wechseln" not in client.get("/ui/", headers=proxy("editor")).text
    for route in (foreign + "/admin", foreign + "/", "/ui/issuer", foreign + "/form-settings"):
        assert client.get(route, headers=proxy("admin")).status_code == 403
    assert client.get("/ui/admin", headers=proxy("missing")).status_code == 403
    headers = auth(client)
    assert (
        client.post(
            "/ui/admin/companies", json=REGISTRATION_EXAMPLE, headers=proxy("admin")
        ).status_code
        == 403
    )
    roots = []
    for name in ("alpha", "beta"):
        data = REGISTRATION_EXAMPLE | {"name": name + " GmbH", "external_id": name}
        result = client.post("/ui/admin/companies", json=data, headers=headers)
        assert result.status_code == 201
        assert client.post("/ui/admin/companies", json=data, headers=headers).status_code == 409
        selected = client.post("/ui/admin/select", json={"external_id": name}, headers=headers)
        assert selected.json() == result.json()
        root = f"/ui/c/{result.json()['issuer_id']}"
        roots.append(root)
        for route in ("/", "/new", "/issuer", "/archive", "/smtp", "/accounting", "/admin"):
            screen = client.get(root + route, headers=proxy("admin"))
            assert screen.status_code == 200
            assert name + " GmbH" in screen.text and "Geheim GmbH" not in screen.text
            assert root + "/admin" in screen.text
        assert root + "/new" in client.get(root + "/", headers=proxy("admin")).text
    assert (
        client.post(
            "/ui/admin/select", json={"external_id": "firm_123"}, headers=headers
        ).status_code
        == 403
    )
    first, second = roots
    update = auth(client, first) | {"X-Issuer-Version": "1"}
    for path in (foreign, second):
        assert (
            client.post(path + "/issuer", json={"name": "Neu"}, headers=update).status_code == 403
        )
    assert client.post(first + "/issuer", json={"name": "Neu"}, headers=update).status_code == 200
    assert "beta GmbH" in client.get(second + "/issuer", headers=proxy("admin")).text


def test_schluessel_nur_im_erlaubten_bereich(admin_ui, engine):
    client, root = admin_ui
    headers = auth(client, root, "other")
    admin = auth(client)
    url = root + "/admin/keys"
    payload = {"kind": "company", "scopes": ["issuer:read"]}
    for bad in (
        payload | {"scopes": []},
        payload | {"scopes": ["alles"]},
        payload | {"issuer_id": str(uuid4())},
    ):
        assert client.post(url, headers=headers, json=bad).status_code == 422
    assert (
        client.post(url, headers=headers, json=payload | {"scopes": ["issuer:create"]}).status_code
        == 403
    )
    assert client.post("/ui/admin/keys", headers=admin, json=payload).status_code == 403
    for kind in ("company", "platform"):
        result = client.post(url, headers=headers, json=payload | {"kind": kind})
        assert result.status_code == 201 and result.headers["cache-control"] == "no-store"
        key = result.json()["key"]
        digest = result.json()["digest"]
        assert key_digest(key) == digest
        page = client.get(root + "/admin", headers=headers)
        assert key not in page.text and digest in page.text
        assert digest not in client.get("/ui/admin", headers=admin).text
        api = "/v1/issuers/firm_123" if kind == "platform" else "/v1/issuer"
        credential = {"X-API-Key": key}
        assert client.get(api, headers=credential).json()["profile"]["name"] == "Geheim GmbH"
        body = {"kind": kind, "digest": digest}
        assert client.post("/ui/admin/revoke", headers=admin, json=body).status_code == 404
        assert client.get(api, headers=credential).status_code == 200
        assert client.post(root + "/admin/revoke", headers=headers, json=body).status_code == 200
        assert client.get(api, headers=credential).status_code == 401
        with Session(engine) as session:
            events = session.scalars(
                select(PlatformEvent)
                .where(PlatformEvent.key_digest == digest)
                .order_by(PlatformEvent.id)
            ).all()
            assert [event.operation for event in events] == [
                kind + "-key:create",
                kind + "-key:revoke",
            ]
            assert all(len(event.actor) == 64 for event in events)
