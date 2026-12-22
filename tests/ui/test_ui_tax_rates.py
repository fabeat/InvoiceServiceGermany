"""Prüft Steuervorgaben und gespeicherte Steuergruppen mit synthetischen Belegen."""

import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, IssuerSnapshot
from invoices.documents.units import quantity_unit_label
from invoices.domain.calculation import calculate
from invoices.persistence import create_issuer
from invoices.ui import money

ORIGIN = "https://office.example.org"
PROVIDER = "https://identity.example.org"
SECRET = "a" * 64


@pytest.fixture
def tax_ui(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
    for key, value in {
        "UI_ENABLED": "true",
        "UI_ORIGIN": ORIGIN,
        "UI_PROXY_SECRET": SECRET,
        "UI_PROVIDER": PROVIDER,
        "UI_ACCESS": json.dumps(
            [
                {
                    "provider": PROVIDER,
                    "sub": "owner",
                    "issuer_id": str(issuer.issuer_id),
                    "role": "editor",
                    "manage_issuer": True,
                }
            ]
        ),
    }.items():
        monkeypatch.setenv(key, value)
    with TestClient(create_app(engine, archive_root=tmp_path), base_url=ORIGIN) as client:
        yield client


def test_profilvorgabe_aktualisiert_formular_und_kann_geloescht_werden(tax_ui: TestClient) -> None:
    proxy = {"Remote-Sub": "owner", "X-UI-Proxy-Secret": SECRET}
    page = tax_ui.get("/ui/issuer", headers=proxy)
    assert page.status_code == 200
    assert 'id="issuer-tax-rate-mode"' in page.text
    assert 'id="issuer-tax-rate-custom"' in page.text
    assert "Landwirtschaft" in page.text and "Forstwirtschaft" in page.text
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page.text)
    assert token is not None
    headers = {**proxy, "Origin": ORIGIN, "X-CSRF-Token": token[1], "X-Issuer-Version": "1"}
    assert tax_ui.get("/ui/form-settings", headers=proxy).json()["default_tax_rate"] is None
    result = tax_ui.post("/ui/issuer", headers=headers, json={"default_tax_rate": "7.8"})
    assert result.status_code == 200
    settings = tax_ui.get("/ui/form-settings", headers=proxy)
    assert settings.headers["cache-control"] == "no-store"
    assert settings.json()["default_tax_rate"] == "7.8"
    new = tax_ui.get("/ui/new", headers=proxy)
    assert new.status_code == 200
    assert "data-default-tax-rate='&#34;7.8&#34;'" in new.text or '"7.8"' in new.text
    assert 'data-line="tax_rate_mode"' in new.text
    assert tax_ui.get("/ui/tax-rate.js", headers=proxy).status_code == 200
    headers["X-Issuer-Version"] = "2"
    result = tax_ui.post(
        "/ui/issuer",
        headers=headers,
        json={"tax_category": "small_business", "default_tax_rate": None},
    )
    assert result.status_code == 200
    settings = tax_ui.get("/ui/form-settings", headers=proxy).json()
    assert settings["tax_category"] == "small_business"
    assert settings["default_tax_rate"] is None


def test_gruendungsmodus_und_entwurfsverwaltung_im_arbeitsbereich(
    tax_ui: TestClient, examples: Path
) -> None:
    proxy = {"Remote-Sub": "owner", "X-UI-Proxy-Secret": SECRET}
    issuer_page = tax_ui.get("/ui/issuer", headers=proxy)
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', issuer_page.text)
    assert token is not None
    headers = {**proxy, "Origin": ORIGIN, "X-CSRF-Token": token[1], "X-Issuer-Version": "1"}
    result = tax_ui.post("/ui/issuer", headers=headers, json={"tax_number": None})
    assert result.status_code == 200
    assert tax_ui.get("/ui/form-settings", headers=proxy).json()["founding_mode"] is True
    profile = tax_ui.get("/ui/issuer", headers=proxy).text
    assert 'id="issuer-vat"' in profile and "Keine persönliche Steuer-ID" in profile
    editor = tax_ui.get("/ui/new", headers=proxy).text
    assert 'data-founding-mode="true"' in editor
    assert re.search(r'id="issue-button"[^>]*disabled', editor)
    assert 'id="preview-button"' in editor and 'id="draft-save"' in editor

    invoice = json.loads((examples / "invoice.json").read_text())
    invoice["customer"]["name"] = "Test <Kunde>"
    saved = tax_ui.post("/ui/drafts", headers=headers, json={"invoice": invoice})
    assert saved.status_code == 201
    draft = saved.json()
    listing = tax_ui.get("/ui/", headers=proxy).text
    assert "Gründungsmodus aktiv" in listing and "Test &lt;Kunde&gt;" in listing
    assert re.search(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}", listing)
    reopened = tax_ui.get(f"/ui/new?draft_id={draft['id']}", headers=proxy)
    assert reopened.status_code == 200 and "\\u003cKunde\\u003e" in reopened.text
    updated = tax_ui.post(
        f"/ui/drafts/{draft['id']}", headers=headers, json={"invoice": invoice, "version": 1}
    )
    assert updated.status_code == 200 and updated.json()["version"] == 2
    stale = tax_ui.post(f"/ui/drafts/{draft['id']}/delete", headers=headers, json={"version": 1})
    assert stale.status_code == 409
    deleted = tax_ui.post(f"/ui/drafts/{draft['id']}/delete", headers=headers, json={"version": 2})
    assert deleted.status_code == 200
    assert tax_ui.get(f"/ui/new?draft_id={draft['id']}", headers=proxy).status_code == 404


@pytest.mark.parametrize("storno", [False, True])
def test_detailansicht_zeigt_gespeicherte_saetze_und_gruppensummen(
    examples: Path, storno: bool
) -> None:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    request = InvoiceRequest.model_validate_json((examples / "invoice-mixed.json").read_bytes())
    totals = calculate(request, profile)
    snapshot = IssuanceSnapshot(
        issuer=IssuerSnapshot(issuer_id=uuid4(), version=1, profile=profile),
        request=request,
        totals=totals,
        issue_date=date(2026, 12, 1),
        due_date=date(2026, 12, 15),
        number="RE-1",
    )
    directory = Path(__file__).resolve().parents[2] / "src/invoices/ui/templates"
    env = Environment(
        loader=FileSystemLoader(directory), autoescape=True, undefined=StrictUndefined
    )
    env.globals["quantity_unit_label"] = quantity_unit_label
    env.filters.update(
        money=money,
        datum=lambda value: value.isoformat(),
        state=lambda value: value,
        mail_time=lambda value: str(value),
    )
    invoice = SimpleNamespace(
        id=uuid4(),
        number="RE-1",
        status="issued",
        issue_date=snapshot.issue_date,
        original_id=uuid4() if storno else None,
        cancellation_id=None,
        replaces_invoice_id=None,
        reference=None,
        error=None,
        net_cents=totals.net_cents,
        tax_cents=totals.tax_cents,
        gross_cents=totals.gross_cents,
    )
    html = env.get_template("detail.html").render(
        invoice=invoice,
        snapshot=snapshot,
        issuer=profile,
        csrf="test",
        settings_page=None,
        can_issue=False,
        can_cancel=False,
        can_manage_issuer=False,
        can_manage_archive=False,
        can_manage_smtp=False,
        can_send_invoice=False,
        pending_cancellation_id=None,
    )
    for rate in ("19", "5,5", "7,8"):
        assert f"{rate} %" in html
    for group in totals.groups:
        sign = -1 if storno else 1
        assert money(sign * group.net_cents) in html
        assert money(sign * group.tax_cents) in html
    for amount in totals.line_net_cents:
        assert money(-amount if storno else amount) in html


def test_steuersteuerung_im_browsermodul() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js ist für die optionale JavaScript-Prüfung nicht installiert.")
    script = Path(__file__).with_name("tax-rate.test.mjs")
    result = subprocess.run(
        [node, "--test", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
