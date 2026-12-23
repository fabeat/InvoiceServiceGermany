"""Black-box acceptance tests for the optional, tenant-scoped UI."""

import json
import re
from hashlib import sha256
from html import unescape
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.api import create_app
from invoices.persistence.billing import Invoice

from .ui_client import ORIGIN, PROVIDER, SECRET, UI_VARIABLES, post_headers, proxy


def issue_headers(
    client: TestClient, invoice: dict[str, Any], subject: str = "user-123"
) -> dict[str, str]:
    auth = post_headers(client, subject)
    preview = client.post("/ui/preview", json=invoice, headers=auth)
    assert preview.status_code == 200
    return {
        **auth,
        "X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"],
        "Idempotency-Key": str(uuid4()),
        "X-Confirm": "issue",
    }


@pytest.mark.parametrize("enabled", [None, "false"])
def test_ausgeschaltete_oberflaeche_hat_keine_wege(
    enabled: str | None, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in UI_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    if enabled is not None:
        monkeypatch.setenv("UI_ENABLED", enabled)
    with TestClient(create_app(engine, archive_root=tmp_path), base_url=ORIGIN) as client:
        for path in (
            "/ui/",
            "/ui/new",
            "/ui/style.css",
            "/ui/app.js",
            "/ui/http.js",
            "/ui/issuer",
            "/ui/issuer.js",
            "/ui/issuer.css",
            "/ui/design.css",
            "/ui/design.js",
            "/ui/tax-rate.js",
            f"/ui/invoices/{uuid4()}",
        ):
            assert client.get(path, headers=proxy()).status_code == 404
        for path in (
            "/ui/preview",
            "/ui/issue",
            "/ui/issuer",
            "/ui/issuer/logo",
            f"/ui/invoices/{uuid4()}/cancel",
        ):
            assert client.post(path, headers=proxy(), json={}).status_code == 404


@pytest.mark.parametrize("missing", ["UI_ORIGIN", "UI_PROXY_SECRET", "UI_PROVIDER", "UI_ACCESS"])
def test_aktivierung_ohne_vertrauenskette_scheitert(
    missing: str, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in {
        "UI_ENABLED": "true",
        "UI_ORIGIN": ORIGIN,
        "UI_PROXY_SECRET": SECRET,
        "UI_PROVIDER": PROVIDER,
        "UI_ACCESS": json.dumps(
            [{"provider": PROVIDER, "sub": "user-123", "issuer_id": str(uuid4()), "role": "editor"}]
        ),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(missing)
    with pytest.raises(ValueError):
        create_app(engine, archive_root=tmp_path)


@pytest.mark.parametrize("case", ["empty", "duplicate", "other_provider", "empty_subject"])
def test_ungueltige_zuordnungen_verhindern_start(
    case: str, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    grant = {"provider": PROVIDER, "sub": "user-123", "issuer_id": str(uuid4()), "role": "editor"}
    access = {
        "empty": [],
        "duplicate": [grant, grant | {"role": "viewer"}],
        "other_provider": [grant | {"provider": "https://other-id.example.test"}],
        "empty_subject": [grant | {"sub": ""}],
    }[case]
    for name, value in {
        "UI_ENABLED": "true",
        "UI_ORIGIN": ORIGIN,
        "UI_PROXY_SECRET": SECRET,
        "UI_PROVIDER": PROVIDER,
        "UI_ACCESS": json.dumps(access),
    }.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="Ungültige UI-Konfiguration") as error:
        create_app(engine, archive_root=tmp_path)
    assert SECRET not in str(error.value)


def test_identitaet_und_api_schluessel_bleiben_getrennt(ui, invoice) -> None:
    client, tokens = ui
    document = uuid4()
    for path in (
        "/ui/",
        "/ui/new",
        "/ui/style.css",
        "/ui/app.js",
        "/ui/http.js",
        "/ui/issuer.js",
        "/ui/issuer.css",
        "/ui/design.css",
        "/ui/design.js",
        "/ui/tax-rate.js",
        "/ui/issuer",
        f"/ui/invoices/{document}",
        f"/ui/invoices/{document}/pdf",
        f"/ui/invoices/{document}/xml",
    ):
        for auth in (
            {},
            {"Remote-Sub": "user-123"},
            {"X-UI-Proxy-Secret": SECRET},
            {"Remote-Sub": "user-123", "X-UI-Proxy-Secret": "forged"},
            proxy("unknown-user"),
            {"X-API-Key": tokens["first"]},
        ):
            assert client.get(path, headers=auth).status_code == 403
    assert client.get("/ui/new", headers=proxy()).status_code == 200
    assert client.get("/v1/issuer", headers=proxy()).status_code == 401
    assert client.post("/v1/invoices/preview", json=invoice, headers=proxy()).status_code == 401


def test_schreibwege_benoetigen_origin_csrf_json_und_bestaetigung(ui, invoice) -> None:
    client, _ = ui
    auth = post_headers(client)
    for path in ("/ui/preview", "/ui/issue", f"/ui/invoices/{uuid4()}/cancel"):
        for invalid in (
            {key: value for key, value in auth.items() if key != "Origin"},
            {**auth, "Origin": "https://attacker.example.test"},
            {key: value for key, value in auth.items() if key != "X-CSRF-Token"},
            {**auth, "X-CSRF-Token": "forged"},
        ):
            assert client.post(path, json=invoice, headers=invalid).status_code == 403
        assert client.post(
            path, content=b"{}", headers={**auth, "Content-Type": "text/plain"}
        ).status_code in (400, 415, 422)
    for path in ("/ui/issue", f"/ui/invoices/{uuid4()}/cancel"):
        assert client.post(path, json=invoice, headers=auth).status_code in (400, 403, 422)
    viewer = post_headers(client, "viewer-123")
    assert client.get("/ui/new", headers=proxy("viewer-123")).status_code == 403
    for path in ("/ui/preview", "/ui/issue", f"/ui/invoices/{uuid4()}/cancel"):
        assert client.post(path, json=invoice, headers=viewer).status_code == 403


def test_doppelte_identitaets_und_schutzheader_werden_abgewiesen(ui, invoice) -> None:
    client, _ = ui
    auth = post_headers(client)
    for name, value in (("Remote-Sub", "editor-456"), ("X-UI-Proxy-Secret", SECRET)):
        headers = [*proxy().items(), (name.lower(), value)]
        assert client.get("/ui/", headers=headers).status_code == 403
    for name, value in (
        ("Remote-Sub", "editor-456"),
        ("X-UI-Proxy-Secret", SECRET),
        ("Origin", ORIGIN),
        ("X-CSRF-Token", auth["X-CSRF-Token"]),
    ):
        headers = [*auth.items(), (name.lower(), value)]
        assert client.post("/ui/preview", json=invoice, headers=headers).status_code == 403


def test_host_und_ausgabeschutz_der_oberflaeche(ui, invoice) -> None:
    client, _ = ui
    auth = post_headers(client)
    wrong_host = {**auth, "Host": "attacker.example.test"}
    assert client.get("/ui/", headers=wrong_host).status_code == 403
    assert client.post("/ui/preview", json=invoice, headers=wrong_host).status_code == 403
    duplicate_host = [
        *proxy().items(),
        ("Host", "invoices.example.test"),
        ("Host", "attacker.example.test"),
    ]
    assert client.get("/ui/", headers=duplicate_host).status_code == 403
    response = client.get("/ui/", headers=proxy())
    assert response.status_code == 200 and SECRET not in response.text
    assert response.headers["cache-control"] == "no-store"
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy


def test_csrf_ist_an_identitaet_gebunden_und_laeuft_ab(
    ui, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = ui
    now = 1_700_000_000
    monkeypatch.setattr("invoices.ui.access.time", lambda: now)
    auth = post_headers(client)
    for subject in ("editor-456", "other-123"):
        crossed = {**auth, **proxy(subject)}
        response = client.post("/ui/preview", json=invoice, headers=crossed)
        assert response.status_code == 403
        assert response.json()["code"] == "ui_expired"

    # Check both inclusive validity boundaries before testing expired and future tokens.
    for timestamp in (now, now + 3600):
        monkeypatch.setattr("invoices.ui.access.time", lambda timestamp=timestamp: timestamp)
        response = client.post("/ui/preview", json=invoice, headers=auth)
        assert response.status_code == 200

    for timestamp in (now + 3601, now - 1):
        monkeypatch.setattr("invoices.ui.access.time", lambda timestamp=timestamp: timestamp)
        response = client.post("/ui/preview", json=invoice, headers=auth)
        assert response.status_code == 403
        assert response.json()["code"] == "ui_expired"


def test_doppelte_bestaetigung_und_auftragsschluessel_erzeugen_keine_belege(ui, invoice) -> None:
    client, _ = ui
    auth = issue_headers(client, invoice)
    for invalid in (
        {key: value for key, value in auth.items() if key != "X-Confirm"},
        {**auth, "X-Confirm": "cancel"},
        {key: value for key, value in auth.items() if key != "Idempotency-Key"},
    ):
        assert client.post("/ui/issue", json=invoice, headers=invalid).status_code in (
            400,
            403,
            422,
        )
    changed = client.post(
        "/ui/issue", json=invoice | {"external_reference": "Geändert"}, headers=auth
    )
    assert changed.status_code == 409
    for name in ("X-Confirm", "Idempotency-Key", "X-Preview-Fingerprint"):
        headers = [*auth.items(), (name.lower(), auth[name])]
        response = client.post("/ui/issue", json=invoice, headers=headers)
        assert response.status_code in (400, 403, 422)
    listing = client.get("/ui/", headers=proxy())
    assert "Noch keine Belege" in listing.text

    issued = client.post("/ui/issue", json=invoice, headers=auth)
    assert issued.status_code == 200, issued.text
    path = f"/ui/invoices/{issued.json()['id']}/cancel"
    cancel = {**post_headers(client), "Idempotency-Key": str(uuid4()), "X-Confirm": "cancel"}
    for invalid in (
        {key: value for key, value in cancel.items() if key != "X-Confirm"},
        {**cancel, "X-Confirm": "issue"},
        {key: value for key, value in cancel.items() if key != "Idempotency-Key"},
    ):
        assert client.post(
            path, json={"reason": "Falscher Auftrag"}, headers=invalid
        ).status_code in (400, 403, 422)
    for name in ("X-Confirm", "Idempotency-Key"):
        headers = [*cancel.items(), (name.lower(), cancel[name])]
        response = client.post(path, json={"reason": "Falscher Auftrag"}, headers=headers)
        assert response.status_code in (400, 403, 422)
    detail = client.get(path.removesuffix("/cancel"), headers=proxy())
    assert detail.status_code == 200 and "Storno öffnen" not in detail.text


def test_suche_und_statusfilter_bleiben_beim_aussteller(ui, invoice) -> None:
    client, _ = ui
    records = []
    for subject, reference in (
        ("user-123", "Alpha-UI-123"),
        ("user-123", "Beta-UI-456"),
        ("other-123", "Fremd-UI-789"),
    ):
        payload = invoice | {"external_reference": reference}
        response = client.post(
            "/ui/issue", json=payload, headers=issue_headers(client, payload, subject)
        )
        assert response.status_code == 200, response.text
        records.append(response.json())
    listing = client.get("/ui/", headers=proxy())
    assert listing.status_code == 200
    assert "Alpha-UI-123" in listing.text and "Beta-UI-456" in listing.text
    assert "Fremd-UI-789" not in listing.text
    for query in ("Alpha-UI-123", records[0]["number"]):
        result = client.get("/ui/", params={"q": query, "status": "issued"}, headers=proxy())
        assert result.status_code == 200
        assert "Alpha-UI-123" in result.text
        assert "Beta-UI-456" not in result.text and "Fremd-UI-789" not in result.text
    for params in ({"q": "Fremd-UI-789"}, {"status": "failed"}):
        result = client.get("/ui/", params=params, headers=proxy())
        assert result.status_code == 200
        assert "Keine passenden Belege" in result.text
        assert "<table" not in result.text
    viewer = client.get("/ui/", headers=proxy("viewer-123"))
    assert viewer.status_code == 200 and "Neue Rechnung" not in viewer.text


def test_dateinamen_verwenden_die_unicode_regeln_des_dienstes(ui) -> None:
    client, _ = ui
    response = client.get("/ui/new", headers=proxy())
    table = re.search(r"data-casefold='([^']+)'", response.text)
    assert table is not None
    folds = json.loads(unescape(table[1]))
    for name in ("Straße.JPG", "STRAẞE.jpg", "Σςσ.png", "İ.pdf", "𐐀.HEIC", "ſﬃ.png", "ı.jpg"):
        assert "".join(folds.get(char, char) for char in name) == name.casefold()


def test_vorlagen_sind_als_beschriftete_auswahl_verfuegbar(ui) -> None:
    client, _ = ui
    page = client.get("/ui/new", headers=proxy())
    assert page.status_code == 200
    options = re.findall(r'<label class="template-option">(.*?)</label>', page.text, re.S)
    assert len(options) == 4
    for option, (template, label) in zip(
        options,
        (
            ("classic", "Klassisch"),
            ("modern", "Modern"),
            ("minimal", "Minimal"),
            ("plain", "Schlicht"),
        ),
        strict=True,
    ):
        radio = re.search(
            r'<input [^>]*type="radio" name="template" value="([^"]+)"([^>]*)>', option
        )
        assert radio and radio.group(1) == template
        assert ("checked" in radio.group(2)) == (template == "classic")
        assert f"<strong>{label}</strong>" in option


@pytest.mark.parametrize("template", ["classic", "modern", "minimal", "plain"])
def test_vorschau_ausstellung_abruf_storno_und_api_vertrag(ui, invoice, template) -> None:
    client, tokens = ui
    invoice = invoice | {"template": {"id": template}}
    auth = post_headers(client)
    api_auth = {"X-API-Key": tokens["first"]}
    preview = client.post("/ui/preview", json=invoice, headers=auth)
    assert preview.status_code == 200, preview.text[:200] if preview.status_code != 200 else ""
    assert preview.headers["content-type"].startswith("application/pdf")
    assert preview.headers["cache-control"] == "no-store"
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(preview.content)).pages)
    assert "ENTWURF" in text
    assert "Rechnungsnummer · VORSCHAU" in text
    fingerprint = preview.headers["x-preview-fingerprint"]
    api_preview = client.post("/v1/invoices/preview", json=invoice, headers=api_auth)
    assert api_preview.status_code == 200
    assert api_preview.headers["x-preview-fingerprint"] == fingerprint

    issue_auth = {
        **auth,
        "X-Preview-Fingerprint": fingerprint,
        "Idempotency-Key": str(uuid4()),
        "X-Confirm": "issue",
    }
    issued = client.post("/ui/issue", json=invoice, headers=issue_auth)
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert record["status"] == "issued"
    assert (record["net_cents"], record["tax_cents"], record["gross_cents"]) == (
        320000,
        60800,
        380800,
    )
    repeated = client.post("/ui/issue", json=invoice, headers=issue_auth)
    assert repeated.status_code == 200 and repeated.json()["id"] == record["id"]
    changed = client.post(
        "/ui/issue", json=invoice | {"external_reference": "Anderer Auftrag"}, headers=issue_auth
    )
    assert changed.status_code == 409
    document = record["id"]
    ui_path = f"/ui/invoices/{document}"
    api_path = f"/v1/invoices/{document}"
    detail = client.get(ui_path, headers=proxy())
    assert detail.status_code == 200 and record["number"] in detail.text
    pdf = client.get(ui_path + "/pdf", headers=proxy())
    xml = client.get(ui_path + "/xml", headers=proxy())
    assert pdf.status_code == xml.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert pdf.content == client.get(api_path + "/pdf", headers=api_auth).content
    assert xml.content == client.get(api_path + "/xml", headers=api_auth).content

    other = post_headers(client, "other-123")
    for suffix in ("", "/pdf", "/xml"):
        assert client.get(ui_path + suffix, headers=proxy("other-123")).status_code == 404
    cancel_headers = {**auth, "Idempotency-Key": str(uuid4()), "X-Confirm": "cancel"}
    reason = {"reason": "Falscher Auftrag"}
    assert (
        client.post(
            ui_path + "/cancel",
            json=reason,
            headers={**other, "Idempotency-Key": str(uuid4()), "X-Confirm": "cancel"},
        ).status_code
        == 404
    )
    cancelled = client.post(ui_path + "/cancel", json=reason, headers=cancel_headers)
    assert cancelled.status_code == 200, cancelled.text
    correction = cancelled.json()
    assert correction["original_id"] == document
    assert (correction["net_cents"], correction["tax_cents"], correction["gross_cents"]) == (
        -320000,
        -60800,
        -380800,
    )
    replay = client.post(ui_path + "/cancel", json=reason, headers=cancel_headers)
    assert replay.status_code == 200 and replay.json()["id"] == correction["id"]
    assert (
        client.post(
            ui_path + "/cancel", json={"reason": "Anderer Grund"}, headers=cancel_headers
        ).status_code
        == 409
    )
    assert client.get(ui_path + "/pdf", headers=proxy()).content == pdf.content
    correction_xml = client.get(f"/ui/invoices/{correction['id']}/xml", headers=proxy())
    assert correction_xml.status_code == 200
    assert (
        ET.fromstring(correction_xml.content).findtext(".//{*}ExchangedDocument/{*}TypeCode")
        == "381"
    )

    api_issued = client.post(
        "/v1/invoices", json=invoice, headers={**api_auth, "Idempotency-Key": str(uuid4())}
    )
    assert api_issued.status_code == 200
    for field in ("net_cents", "tax_cents", "gross_cents"):
        assert api_issued.json()[field] == record[field]


def test_ausgabe_und_liste_zeigen_texte_escaped_und_ausstellergebunden(ui, invoice) -> None:
    client, _ = ui
    attack = '<script>alert("synthetisch")</script>'
    invoice = invoice | {"external_reference": attack}
    auth = post_headers(client)
    preview = client.post("/ui/preview", json=invoice, headers=auth)
    assert preview.status_code == 200
    issued = client.post(
        "/ui/issue",
        json=invoice,
        headers={
            **auth,
            "X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"],
            "Idempotency-Key": str(uuid4()),
            "X-Confirm": "issue",
        },
    )
    assert issued.status_code == 200
    listing = client.get("/ui/", headers=proxy())
    detail = client.get(f"/ui/invoices/{issued.json()['id']}", headers=proxy())
    assert listing.status_code == detail.status_code == 200
    assert attack not in listing.text and attack not in detail.text
    assert attack in unescape(listing.text) or attack in unescape(detail.text)
    other = client.get("/ui/", headers=proxy("other-123"))
    assert other.status_code == 200
    assert issued.json()["number"] not in other.text


def test_ui_assets_sind_nur_fuer_angemeldete_nutzer_verfuegbar(ui) -> None:
    client, tokens = ui
    for url, mime in [
        ("/ui/style.css", "text/css"),
        ("/ui/app.js", "text/javascript"),
        ("/ui/http.js", "text/javascript"),
        ("/ui/issuer.js", "text/javascript"),
        ("/ui/issuer.css", "text/css"),
        ("/ui/design.css", "text/css"),
        ("/ui/design.js", "text/javascript"),
        ("/ui/tax-rate.js", "text/javascript"),
    ]:
        result = client.get(url, headers=proxy("viewer-123"))
        assert result.status_code == 200 and result.content
        assert result.headers["content-type"].startswith(mime)
        assert result.headers["cache-control"] == "no-store"
        assert result.headers["x-content-type-options"] == "nosniff"
        assert SECRET not in result.text and tokens["first"] not in result.text


def test_ui_bestaetigung_erfordert_eindeutigen_auftrag(ui, invoice) -> None:
    client, _ = ui
    headers = issue_headers(client, invoice)
    for extra in ({"Idempotency-Key": "not-a-uuid"}, {"X-Preview-Fingerprint": "wrong"}):
        response = client.post("/ui/issue", json=invoice, headers=headers | extra)
        assert response.status_code == 403
    assert "Noch keine Belege" in client.get("/ui/", headers=proxy()).text


def test_ausstehendes_storno_zeigt_beleg_und_verhindert_doppelte_aktion(
    ui, invoice, engine
) -> None:
    client, tokens = ui
    issued = client.post("/ui/issue", json=invoice, headers=issue_headers(client, invoice))
    assert issued.status_code == 200
    original_id = UUID(issued.json()["id"])
    path = f"/ui/invoices/{original_id}"
    cancelled = client.post(
        path + "/cancel",
        json={"reason": "Synthetischer Fehler"},
        headers={**post_headers(client), "Idempotency-Key": str(uuid4()), "X-Confirm": "cancel"},
    )
    assert cancelled.status_code == 200
    cancellation_id = UUID(cancelled.json()["id"])

    # Simulate the worker's intermediate states without generating another document.
    for status in ("reserved", "archive_pending", "failed", "issued"):
        with Session(engine) as session, session.begin():
            cancellation = session.scalar(select(Invoice).where(Invoice.id == cancellation_id))
            assert cancellation is not None
            issuer_id = cancellation.issuer_id
            cancellation.status = status
            cancellation.link_active = None if status == "failed" else 1
        with Session(engine) as session:
            pending = ledger.pending_cancellation(session, issuer_id, original_id)
            assert ledger.pending_cancellation(session, uuid4(), original_id) is None
        api_detail = client.get(
            f"/v1/invoices/{original_id}", headers={"X-API-Key": tokens["first"]}
        )
        assert api_detail.status_code == 200
        assert api_detail.json()["cancellation_id"] == (
            str(cancellation_id) if status == "issued" else None
        )
        detail = client.get(path, headers=proxy())
        assert detail.status_code == 200
        if status in ("reserved", "archive_pending"):
            assert pending == cancellation_id
            assert f"/ui/invoices/{cancellation_id}" in detail.text
            assert "Storno öffnen" in detail.text and "cancel-dialog" not in detail.text
        elif status == "failed":
            assert pending is None
            assert f"/ui/invoices/{cancellation_id}" not in detail.text
            assert "cancel-dialog" in detail.text
        else:
            assert pending is None
            assert f"/ui/invoices/{cancellation_id}" in detail.text
            assert "Storno öffnen" in detail.text and "cancel-dialog" not in detail.text


def test_issue_status_is_bound_to_editor_and_issuer(
    ui: tuple[TestClient, dict[str, str]], invoice: dict[str, Any]
) -> None:
    client, _ = ui
    headers = issue_headers(client, invoice)
    url = "/ui/issue/status"
    key = {"Idempotency-Key": headers["Idempotency-Key"]}
    auth = post_headers(client)
    assert client.post(url, headers=auth, json={}).status_code == 403
    assert client.post(url, headers={**auth, "Idempotency-Key": "bad"}, json={}).status_code == 403
    assert client.post(url, headers={**proxy(), **key}, json={}).status_code == 403
    assert client.post(url, headers={**auth, **key}, json={}).json() == {"id": None}
    issued = client.post("/ui/issue", headers=headers, json=invoice).json()
    found = client.post(url, headers={**post_headers(client), **key}, json={})
    assert found.headers["cache-control"] == "no-store"
    assert found.json() == {"id": issued["id"]}
    for subject in ("editor-456", "other-123"):
        result = client.post(url, headers={**post_headers(client, subject), **key}, json={})
        assert result.json() == {"id": None}
    viewer = post_headers(client, "viewer-123")
    assert client.post(url, headers={**viewer, **key}, json={}).status_code == 403
    cancellation_key = {"Idempotency-Key": str(uuid4())}
    credit = client.post(
        f"/ui/invoices/{issued['id']}/cancel",
        headers={**auth, **cancellation_key, "X-Confirm": "cancel"},
        json={"reason": "Doppelt erfasst"},
    )
    assert credit.is_success
    assert client.post(url, headers={**auth, **cancellation_key}, json={}).json() == {"id": None}


def test_form_settings_follow_profile_without_changing_scope(
    ui: tuple[TestClient, dict[str, str]],
) -> None:
    client, tokens = ui
    url = "/ui/form-settings"
    original = client.get(url, headers=proxy())
    scope = original.json()["scope"]
    assert original.headers["cache-control"] == "no-store"
    assert scope in client.get("/ui/new", headers=proxy()).text
    assert client.get(url, headers=proxy("viewer-123")).status_code == 403
    for subject in ("other-123", "editor-456"):
        assert client.get(url, headers=proxy(subject)).json()["scope"] != scope
    assert original.json()["template"] == {"id": "classic"}
    changes = {"tax_category": "small_business", "payment_terms_days": 30}
    design = {"id": "modern", "accent": "#aa33bb"}
    updated = client.patch(
        "/v1/issuer",
        headers={"X-API-Key": tokens["first"], "X-Issuer-Version": "1"},
        json=changes | {"default_template": design},
    )
    assert updated.is_success
    assert client.get(url, headers=proxy()).json() == {
        "scope": scope,
        "founding_mode": False,
        "template": design,
        "default_tax_rate": None,
        **changes,
    }


def test_diagnose_zeigt_nur_bekannte_fehlercodes(ui, invoice, engine: Engine) -> None:
    client, _ = ui
    headers = issue_headers(client, invoice)
    document = client.post("/ui/issue", json=invoice, headers=headers).json()["id"]
    for error in ("archive_failed", "internal_test_diagnostic"):
        with Session(engine) as session, session.begin():
            row = session.scalar(select(Invoice).where(Invoice.id == UUID(document)))
            assert row
            row.status = "archive_pending"
            row.error = error
        detail = client.get(f"/ui/invoices/{document}", headers=proxy("viewer-123"))
        assert detail.status_code == 200
        assert document in detail.text and "archive_pending" in detail.text
        assert (error in detail.text) == (error == "archive_failed")
        assert "internal_test_diagnostic" not in detail.text


def test_ausstellerdesign_gilt_fuer_ui_ohne_explizite_vorlage(ui, invoice) -> None:
    client, _ = ui
    owner = post_headers(client, "owner-a")
    design = {"id": "minimal", "accent": "#206374"}
    updated = client.post(
        "/ui/issuer",
        headers={**owner, "X-Issuer-Version": "1"},
        json={"default_template": design},
    )
    assert updated.status_code == 200 and updated.json()["profile"]["default_template"] == design
    for subject, expected in (("user-123", design), ("other-123", {"id": "classic"})):
        page = client.get("/ui/new", headers=proxy(subject))
        initial = re.search(r"data-design='([^']+)'", page.text)
        assert initial and json.loads(unescape(initial[1])) == expected
    del invoice["template"]
    response = client.post("/ui/issue", json=invoice, headers=issue_headers(client, invoice))
    assert response.status_code == 200
    assert response.json()["rules"].startswith("minimal-1:")
