"""Creation, draft access and promotion through the public and UI endpoints."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import PLATFORM_SCOPES, SCOPES, issue_key, issue_platform_key
from invoices.persistence import ArchiveSetting, Counter, Delivery, Invoice, create_issuer
from invoices.persistence.platforms import create_platform

from .ui_client import post_headers, proxy


def test_gruendung_bis_zur_ausstellung(
    engine: Engine, tmp_path: Path, examples: Path, monkeypatch: pytest.MonkeyPatch, invoice
) -> None:
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    with Session(engine) as session, session.begin():
        platform = create_platform(session, "Beispiel")
        token = issue_platform_key(session, platform, PLATFORM_SCOPES)
    profile = json.loads((examples / "founding-issuer.json").read_bytes())
    profile["external_id"] = "start"
    root = "/v1/issuers/start"
    with TestClient(
        create_app(engine, archive_root=tmp_path / "archive"), headers={"X-API-Key": token}
    ) as client:
        for invalid in ({"tax_number": "12 345 678 901"}, {"vat_id": "DE1234"}):
            assert client.post("/v1/issuers", json=profile | invalid).status_code == 422
        assert client.post("/v1/issuers", json=profile).status_code == 201
        assert client.get(root).json()["founding_mode"]
        saved = client.post(root + "/drafts", json={"invoice": invoice})
        assert saved.status_code == 201 and saved.headers["Cache-Control"] == "no-store"
        draft = saved.json()
        path = root + "/drafts/" + draft["id"]
        assert client.get(path).json() == draft
        preview = client.post(root + "/invoices/preview", json=invoice)
        assert preview.status_code == 200
        headers = {"Idempotency-Key": "example", "X-Draft-Id": draft["id"], "X-Draft-Version": "1"}
        blocked = client.post(
            root + "/invoices", json=invoice | {"email_to": "test@example.org"}, headers=headers
        )
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "tax_identifier_missing"
        assert not client.get(root).json()["invoice_prefix_locked"]
        assert not client.get(root + "/archive").json()["locked"]
        with Session(engine) as session:
            for model in (Invoice, Counter, Delivery, ArchiveSetting):
                assert session.scalar(select(func.count()).select_from(model)) == 0
        assert client.get(path).json() == draft
        changed = client.patch(
            root,
            json={"vat_id": "DE123456788", "invoice_prefix": "FG"},
            headers={"X-Issuer-Version": "1"},
        )
        assert changed.status_code == 200 and not changed.json().get("founding_mode")
        url = root + "/invoices"
        assert (
            client.post(
                url,
                json=invoice,
                headers=headers
                | {"X-Preview-Fingerprint": preview.headers["X-Preview-Fingerprint"]},
            ).status_code
            == 409
        )
        saved_again = client.post(path, json={"invoice": invoice, "version": 1})
        assert saved_again.json()["version"] == 2
        conflict = client.post(url, json=invoice, headers=headers)
        assert conflict.status_code == 409 and conflict.json()["code"] == "draft_changed"
        assert not client.get(root).json()["invoice_prefix_locked"]
        headers["X-Draft-Version"] = "2"
        headers["X-Preview-Fingerprint"] = client.post(url + "/preview", json=invoice).headers[
            "X-Preview-Fingerprint"
        ]
        issued = client.post(url, json=invoice, headers=headers).json()
        assert issued["status"] == "issued" and issued["number"].startswith("FG-")
        assert issued["number"].endswith("-000001")
        assert client.get(path).status_code == 404
        assert client.get(root + "/drafts").json() == {"items": [], "total": 0}
        assert client.post(url, json=invoice, headers=headers).json()["id"] == issued["id"]
        assert (
            client.post(url, json=invoice, headers=headers | {"X-Draft-Version": "1"}).status_code
            == 409
        )
        rejected = client.patch(root, json={"vat_id": None}, headers={"X-Issuer-Version": "2"})
        assert rejected.status_code == 409 and rejected.json()["code"] == "tax_identifier_required"
        original_url = url + "/" + issued["id"] + "/xml"
        original = client.get(original_url).content
        assert b"DE123456788" in original
        for version, changes in enumerate(
            (
                {"vat_id": None, "tax_number": "22/123/45678"},
                {"city": "Bremen", "tax_number": "23/456/78901"},
                {"tax_number": None, "vat_id": "DE987654321"},
            ),
            start=2,
        ):
            updated = client.patch(root, json=changes, headers={"X-Issuer-Version": str(version)})
            assert updated.status_code == 200 and not updated.json().get("founding_mode")
        assert client.get(original_url).content == original
        assert client.post(url, json=invoice, headers=headers).json()["id"] == issued["id"]
        assert client.get(url + "/" + issued["id"] + "/pdf").status_code == 200


def test_entwuerfe_und_berechtigungen(ui, invoice) -> None:
    client, keys = ui
    first = {"X-API-Key": keys["first"]}
    second = {"X-API-Key": keys["second"]}
    invoice.pop("template")
    files = [{"id": "a", "filename": "text.pdf"}]
    assert (
        client.post(
            "/v1/drafts", json={"invoice": invoice | {"attachments": files}}, headers=first
        ).status_code
        == 422
    )
    assert client.post("/ui/drafts", json={"invoice": invoice}, headers=proxy()).status_code == 403
    assert client.get("/ui/drafts", headers=proxy("viewer-123")).status_code == 403
    saved = client.post("/ui/drafts", json={"invoice": invoice}, headers=post_headers(client))
    assert saved.status_code == 201
    draft = saved.json()
    assert "template" not in draft["invoice"]
    path = "/v1/drafts/" + draft["id"]
    assert client.get(path, headers=first).json() == draft
    assert client.get(path, headers=second).status_code == 404
    assert (
        client.get("/ui/new?draft_id=" + draft["id"], headers=proxy("other-123")).status_code == 404
    )
    assert client.get("/ui/drafts", headers=proxy("other-123")).json()["total"] == 0
    assert client.get("/ui/new?draft_id=" + draft["id"], headers=proxy()).status_code == 200
    assert client.post(path + "/delete", json={"version": 1}, headers=second).status_code == 404
    assert (
        client.post(path, json={"version": 1, "invoice": invoice}, headers=second).status_code
        == 404
    )
    for extra in ({"X-Draft-Id": draft["id"]}, {"X-Draft-Version": "1"}):
        assert (
            client.post(
                "/v1/invoices",
                headers=first | extra | {"Idempotency-Key": "incomplete"},
                json=invoice,
            ).status_code
            == 422
        )
    assert client.post(path + "/delete", json={"version": 1}, headers=first).status_code == 200
    assert client.get(path, headers=first).status_code == 404


def test_fremder_entwurf_und_fehlende_rechte(
    engine: Engine, examples: Path, tmp_path: Path, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    with Session(engine) as session, session.begin():
        profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        company = create_issuer(session, profile)
        other = create_issuer(session, profile)
        token = issue_key(session, company.issuer_id, SCOPES)
        limited = issue_key(session, company.issuer_id, ("invoice:issue",))
        foreign = issue_key(session, other.issuer_id, SCOPES)
    with TestClient(create_app(engine, archive_root=tmp_path / "archive")) as client:
        saved = client.post(
            "/v1/drafts", json={"invoice": invoice}, headers={"X-API-Key": foreign}
        ).json()
        headers = {
            "X-Draft-Id": saved["id"],
            "X-Draft-Version": "1",
            "Idempotency-Key": str(uuid4()),
        }
        for key, status in ((limited, 403), (token, 404)):
            assert (
                client.post(
                    "/v1/invoices", headers=headers | {"X-API-Key": key}, json=invoice
                ).status_code
                == status
            )
        assert client.get("/v1/drafts", headers={"X-API-Key": foreign}).json()["total"] == 1
        assert not client.get("/v1/issuer", headers={"X-API-Key": token}).json()[
            "invoice_prefix_locked"
        ]


def test_unveraenderte_steuernummer_im_altprofil(
    engine: Engine, examples: Path, tmp_path: Path
) -> None:
    data = json.loads((examples / "issuer.json").read_bytes()) | {"tax_number": "12345678901"}
    with Session(engine) as session, session.begin():
        company = create_issuer(session, Issuer.model_validate(data))
        token = issue_key(session, company.issuer_id, ("issuer:write",))
    with TestClient(
        create_app(engine, archive_root=tmp_path / "archive"), headers={"X-API-Key": token}
    ) as client:
        for version, changes in enumerate(
            ({"city": "Bremen"}, {"city": "Berlin", "tax_number": data["tax_number"]}), start=1
        ):
            response = client.patch(
                "/v1/issuer", headers={"X-Issuer-Version": str(version)}, json=changes
            )
            assert (
                response.status_code == 200
                and response.json()["profile"]["tax_number"] == data["tax_number"]
            )
        assert (
            client.patch(
                "/v1/issuer", headers={"X-Issuer-Version": "3"}, json={"tax_number": "98765432109"}
            ).status_code
            == 422
        )


def test_leere_folgeseite_springt_zurueck(ui, invoice) -> None:
    client, keys = ui
    auth = {"X-API-Key": keys["first"]}
    for _ in range(26):
        saved = client.post("/v1/drafts", json={"invoice": invoice}, headers=auth)
        assert saved.status_code == 201
    last = client.get("/v1/drafts?offset=25", headers=auth).json()["items"]
    assert len(last) == 1
    page = "/ui/?draft_offset=25"
    assert last[0]["id"] in client.get(page, headers=proxy()).text
    removed = client.post(
        f"/ui/drafts/{last[0]['id']}/delete",
        json={"version": last[0]["version"]},
        headers=post_headers(client),
    )
    assert removed.status_code == 200
    listing = client.get(page, headers=proxy())
    assert listing.text.count("data-draft-delete=") == 25
    assert listing.status_code == 200
    assert invoice["customer"]["name"] in listing.text
    assert "draft_offset=" not in listing.text
