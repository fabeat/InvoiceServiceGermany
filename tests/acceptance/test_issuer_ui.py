"""Exercise issuer administration and preview parity through public HTTP routes."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import Engine, select

from invoices.api import create_app
from invoices.persistence import Base

from .ui_client import ORIGIN, post_headers, proxy

SYNTHETIC_IBAN = "DE36000000000000000000"


def png(width: int = 20, height: int = 10) -> bytes:
    output = BytesIO()
    Image.new("RGB", (width, height), "green").save(output, format="PNG")
    return output.getvalue()


def database_state(engine: Engine) -> dict[str, list[str]]:
    # Include values as well as row counts to detect mutations of existing counters.
    with engine.connect() as connection:
        return {
            table.name: sorted(repr(tuple(row)) for row in connection.execute(select(table)))
            for table in Base.metadata.sorted_tables
        }


def pdf_layout(content: bytes) -> list[tuple[tuple[float, ...], tuple[tuple, ...], str]]:
    pages = []
    for page in PdfReader(BytesIO(content)).pages:
        runs: list[tuple] = []

        def visit(text, cm, tm, font, size, runs=runs):
            if text.strip():
                runs.append(
                    (
                        text,
                        tuple(round(value, 3) for value in cm),
                        tuple(round(value, 3) for value in tm),
                        str(font.get("/BaseFont")) if font else "",
                        round(size, 3),
                    )
                )

        text = page.extract_text(visitor_text=visit)
        pages.append((tuple(float(value) for value in page.mediabox), tuple(runs), text))
    return pages


def test_ausstellerrechte_und_schutzheader(ui) -> None:
    client, keys = ui
    for subject in ("user-123", "disabled-a", "viewer-123"):
        assert client.get("/ui/issuer", headers=proxy(subject)).status_code == 403
        headers = post_headers(client, subject)
        version = {**headers, "X-Issuer-Version": "1"}
        assert (
            client.post("/ui/issuer", json={"city": "Bremen"}, headers=version).status_code == 403
        )
        assert (
            client.post(
                "/ui/issuer/logo", content=png(), headers={**version, "Content-Type": "image/png"}
            ).status_code
            == 403
        )
    for headers in ({}, proxy("unknown"), {"X-API-Key": keys["first"]}):
        assert client.get("/ui/issuer", headers=headers).status_code == 403
        assert client.post("/ui/issuer", json={}, headers=headers).status_code == 403
        assert client.post("/ui/issuer/logo", content=png(), headers=headers).status_code == 403

    auth = post_headers(client, "owner-a")
    for route, content_type, body in (
        ("/ui/issuer", "application/json", b'{"city":"Bremen"}'),
        ("/ui/issuer/logo", "image/png", png()),
    ):
        valid = {**auth, "X-Issuer-Version": "1", "Content-Type": content_type}
        for invalid in (
            {key: value for key, value in valid.items() if key != "Origin"},
            {**valid, "Origin": "https://attacker.example.test"},
            {key: value for key, value in valid.items() if key != "X-CSRF-Token"},
            {**valid, "X-CSRF-Token": "forged"},
            {**valid, **proxy("owner-b")},
        ):
            assert client.post(route, content=body, headers=invalid).status_code == 403
        for name in ("Origin", "X-CSRF-Token", "X-Issuer-Version"):
            duplicated = [*valid.items(), (name.lower(), valid[name])]
            assert client.post(route, content=body, headers=duplicated).status_code in (403, 422)
        missing_version = {key: value for key, value in valid.items() if key != "X-Issuer-Version"}
        assert client.post(route, content=body, headers=missing_version).status_code in (403, 422)
    wrong_type = client.post("/ui/issuer/logo", json={}, headers={**auth, "X-Issuer-Version": "1"})
    assert wrong_type.status_code == 415 and wrong_type.json()["code"] == "png_required"
    assert client.post(
        "/ui/issuer",
        content=png(),
        headers={**auth, "X-Issuer-Version": "1", "Content-Type": "image/png"},
    ).status_code in (400, 415, 422)
    for token in keys.values():
        assert client.get("/v1/issuer", headers={"X-API-Key": token}).json()["version"] == 1


def test_aussteller_versionen_bank_logo_und_originale(ui, invoice) -> None:
    client, keys = ui
    first = {"X-API-Key": keys["first"]}
    second = {"X-API-Key": keys["second"]}
    auth = post_headers(client, "owner-a")
    other_auth = post_headers(client, "owner-b")
    page = client.get("/ui/issuer", headers=proxy("owner-a"))
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert "Beispielstudio GmbH" in page.text and "Andere Kanzlei" not in page.text
    other_page = client.get("/ui/issuer", headers=proxy("owner-b"))
    assert other_page.status_code == 200 and "Andere Kanzlei" in other_page.text
    assert "Beispielstudio GmbH" not in other_page.text
    before_other = client.get("/v1/issuer", headers=second).json()

    preview = client.post("/ui/preview", json=invoice, headers=auth)
    assert preview.status_code == 200
    fingerprint = preview.headers["x-preview-fingerprint"]
    issue_headers = {
        **auth,
        "X-Preview-Fingerprint": fingerprint,
        "Idempotency-Key": str(uuid4()),
        "X-Confirm": "issue",
    }
    issued = client.post("/ui/issue", json=invoice, headers=issue_headers)
    assert issued.status_code == 200, issued.text
    document = issued.json()["id"]
    ui_path = f"/ui/invoices/{document}"
    api_path = f"/v1/invoices/{document}"
    originals = {
        extension: client.get(f"{api_path}/{extension}", headers=first).content
        for extension in ("pdf", "xml")
    }
    assert sha256(originals["pdf"]).hexdigest() == issued.json()["sha256"]
    original_text = "\n".join(page[2] for page in pdf_layout(originals["pdf"]))
    assert "Beispielstudio GmbH" in original_text
    assert "Neue Testkanzlei" not in original_text
    assert b"Beispielstudio GmbH" in originals["xml"]

    changes = {"name": "Neue Testkanzlei", "iban": SYNTHETIC_IBAN, "payment_terms_days": 30}
    updated = client.post("/ui/issuer", json=changes, headers={**auth, "X-Issuer-Version": "1"})
    assert updated.status_code == 200, updated.text
    assert updated.headers["cache-control"] == "no-store"
    assert updated.json()["version"] == 2
    assert updated.json()["profile"]["iban"] == SYNTHETIC_IBAN
    assert updated.json() == client.get("/v1/issuer", headers=first).json()
    assert client.get("/v1/issuer", headers=second).json() == before_other
    assert SYNTHETIC_IBAN in client.get("/ui/issuer", headers=proxy("owner-a")).text
    assert SYNTHETIC_IBAN not in client.get("/ui/issuer", headers=proxy("owner-b")).text

    stale = client.post(
        "/ui/issuer", json={"city": "Bremen"}, headers={**auth, "X-Issuer-Version": "1"}
    )
    assert stale.status_code == 409 and stale.json()["code"] == "issuer_changed"
    invalid_bank = client.post(
        "/ui/issuer",
        json={"iban": "DE00000000000000000000"},
        headers={**auth, "X-Issuer-Version": "2"},
    )
    assert invalid_bank.status_code == 422
    assert "DE00000000000000000000" not in invalid_bank.text
    assert (
        client.post(
            "/ui/issuer",
            json={"issuer_id": str(uuid4()), "city": "Bremen"},
            headers={**auth, "X-Issuer-Version": "2"},
        ).status_code
        == 422
    )

    before_logo = client.post("/ui/preview", json=invoice, headers=auth)
    assert before_logo.status_code == 200
    before_logo_fingerprint = before_logo.headers["x-preview-fingerprint"]
    assert before_logo_fingerprint != fingerprint
    logo_headers = {**auth, "X-Issuer-Version": "2", "Content-Type": "image/png"}
    for invalid in (b"synthetic invalid image", png(1025, 1)):
        response = client.post("/ui/issuer/logo", content=invalid, headers=logo_headers)
        assert response.status_code == 422 and response.json()["code"] == "invalid_logo"
    too_large = client.post("/ui/issuer/logo", content=b"x" * 262145, headers=logo_headers)
    assert too_large.status_code == 413
    assert client.get("/v1/issuer", headers=first).json()["version"] == 2
    logo = client.post("/ui/issuer/logo", content=png(), headers=logo_headers)
    assert logo.status_code == 200, logo.text
    assert logo.headers["cache-control"] == "no-store"
    assert logo.json()["version"] == 3 and logo.json()["has_logo"] is True
    assert logo.json() == client.get("/v1/issuer", headers=first).json()
    stale_logo = client.post("/ui/issuer/logo", content=png(), headers=logo_headers)
    assert stale_logo.status_code == 409 and stale_logo.json()["code"] == "issuer_changed"
    assert client.get("/v1/issuer", headers=second).json() == before_other

    updated_other = client.post(
        "/ui/issuer", json={"city": "Bremen"}, headers={**other_auth, "X-Issuer-Version": "1"}
    )
    assert updated_other.status_code == 200 and updated_other.json()["version"] == 2
    assert updated_other.json() == client.get("/v1/issuer", headers=second).json()
    assert client.get("/v1/issuer", headers=first).json() == logo.json()

    stale_issue = client.post(
        "/ui/issue",
        json=invoice,
        headers={**issue_headers, "Idempotency-Key": str(uuid4())},
    )
    assert stale_issue.status_code == 409
    assert stale_issue.json()["code"] == "invoice_conflict"
    stale_api = client.post(
        "/v1/invoices/preview",
        json=invoice,
        headers={**first, "X-Preview-Fingerprint": fingerprint},
    )
    assert stale_api.status_code == 409 and stale_api.json()["code"] == "preview_changed"
    fresh = client.post("/ui/preview", json=invoice, headers=auth)
    assert fresh.status_code == 200
    assert fresh.headers["x-preview-fingerprint"] != before_logo_fingerprint
    logo_stale = client.post(
        "/ui/issue",
        json=invoice,
        headers={
            **issue_headers,
            "X-Preview-Fingerprint": before_logo_fingerprint,
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert logo_stale.status_code == 409 and logo_stale.json()["code"] == "invoice_conflict"
    for extension, original in originals.items():
        assert client.get(f"{ui_path}/{extension}", headers=proxy("owner-a")).content == original
        assert client.get(f"{api_path}/{extension}", headers=first).content == original
        assert client.get(f"{ui_path}/{extension}", headers=proxy("owner-b")).status_code == 404


def test_vorschau_api_und_ui_gleiche_inhalte_layout_und_keine_speicherung(
    ui, invoice, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys = ui
    auth = post_headers(client, "owner-a")
    api_auth = {"X-API-Key": keys["first"]}
    before = database_state(engine)
    files_before = sorted(path for path in tmp_path.rglob("*") if path.is_file())
    layout_signatures = []
    fingerprints = set()
    templates = ("classic", "modern", "minimal", "plain")
    for template in templates:
        payload = invoice | {"template": {"id": template}}
        browser = client.post("/ui/preview", json=payload, headers=auth)
        api = client.post("/v1/invoices/preview", json=payload, headers=api_auth)
        assert browser.status_code == api.status_code == 200
        assert browser.headers["content-type"] == api.headers["content-type"] == "application/pdf"
        assert browser.headers["cache-control"] == api.headers["cache-control"] == "no-store"
        digest = browser.headers["x-preview-fingerprint"]
        assert digest == api.headers["x-preview-fingerprint"] and len(digest) == 64
        fingerprints.add(digest)
        ui_pages, api_pages = pdf_layout(browser.content), pdf_layout(api.content)
        assert ui_pages == api_pages
        text = "\n".join(page[2] for page in ui_pages)
        for label in (
            "ENTWURF",
            "Rechnungsnummer · VORSCHAU",
            "Musterfirma GmbH",
            "Beispielweg 5",
            "10115 Berlin",
            "Softwareentwicklung",
            "3.200,00 €",
            "608,00 €",
            "3.808,00 €",
        ):
            assert label in text
        layout_signatures.append(ui_pages)
    assert len(fingerprints) == len(templates)
    assert all(
        layout_signatures[i] != layout_signatures[j]
        for i in range(len(templates))
        for j in range(i)
    )
    assert database_state(engine) == before
    assert sorted(path for path in tmp_path.rglob("*") if path.is_file()) == files_before

    # The same API remains usable with the optional UI disabled.
    monkeypatch.setenv("UI_ENABLED", "false")
    with TestClient(create_app(engine, archive_root=tmp_path), base_url=ORIGIN) as api_only:
        assert api_only.get("/ui/issuer", headers=proxy("owner-a")).status_code == 404
        for template in templates:
            payload = invoice | {"template": {"id": template}}
            preview = api_only.post("/v1/invoices/preview", json=payload, headers=api_auth)
            assert preview.status_code == 200
            assert preview.headers["x-preview-fingerprint"] in fingerprints
            assert pdf_layout(preview.content) == layout_signatures[templates.index(template)]
    assert database_state(engine) == before
    assert sorted(path for path in tmp_path.rglob("*") if path.is_file()) == files_before


def test_profilkontakt_bleibt_beim_unternehmen_und_kann_entfernt_werden(ui) -> None:
    client, _ = ui
    owner = post_headers(client, "owner-a")
    contact = {"name": "Nord & Süd", "phone": "+49 30 123456", "email": "team@example.org"}

    def change(version, changes):
        result = client.post(
            "/ui/issuer", headers=owner | {"X-Issuer-Version": str(version)}, json=changes
        )
        assert result.status_code == 200, result.text
        return result.json()["profile"]

    assert change(1, {"contact": contact})["contact"] == contact
    assert change(2, {"city": "Mainz"})["contact"] == contact
    assert "Nord &amp; Süd" in client.get("/ui/issuer", headers=proxy("owner-a")).text
    assert client.get("/ui/form-settings", headers=proxy()).json()["contact"] == contact
    assert "contact" not in client.get("/ui/form-settings", headers=proxy("owner-b")).json()
    assert change(3, {"contact": {"phone": "030 12345"}})["contact"] == {"phone": "030 12345"}
    assert "contact" not in change(4, {"contact": None})
    assert "contact" not in client.get("/ui/form-settings", headers=proxy()).json()
