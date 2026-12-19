"""Exercise the accounting UI using isolated issuers and synthetic records."""

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from hashlib import sha256
from html import unescape
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.archive_settings import ArchiveChange, freeze_archive, local_archive, update_settings
from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, IssuerSnapshot
from invoices.errors import Problem
from invoices.persistence import Invoice, create_issuer
from invoices.persistence.exports import history, record_export
from invoices.service import prepare_preview
from invoices.ui import accounting_selection

ORIGIN = "https://office.example.org"
SECRET = "a" * 64
PROVIDER = "https://identity.example.org"


def proxy(subject: str) -> dict[str, str]:
    return {"Remote-Sub": subject, "X-UI-Proxy-Secret": SECRET}


@pytest.fixture
def accounting_ui(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, IssuerSnapshot, IssuerSnapshot]]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Anderes Konto"}))
    grants = [
        {"provider": PROVIDER, "sub": sub, "issuer_id": str(issuer_id), "role": role}
        for sub, issuer_id, role in (
            ("viewer", first.issuer_id, "viewer"),
            ("editor", first.issuer_id, "editor"),
            ("other", second.issuer_id, "viewer"),
        )
    ]
    for key, value in {
        "UI_ENABLED": "true",
        "UI_ORIGIN": ORIGIN,
        "UI_PROXY_SECRET": SECRET,
        "UI_PROVIDER": PROVIDER,
        "UI_ACCESS": json.dumps(grants),
    }.items():
        monkeypatch.setenv(key, value)
    with TestClient(
        create_app(engine, archive_root=tmp_path / "archive"), base_url=ORIGIN
    ) as client:
        yield client, first, second


@pytest.mark.parametrize(
    ("params", "period", "kind", "value"),
    [
        ({"year": 2020, "kind": "month", "month": 2}, "2020-02", "month", "Februar"),
        ({"year": 2020, "kind": "quarter", "quarter": 3}, "2020-Q3", "quarter", "3. Quartal"),
        ({"year": 2020, "kind": "year"}, "2020", "year", "2020"),
    ],
)
def test_auswahl_und_zusammenfassung_fuer_leser_und_bearbeiter(
    accounting_ui, params, period, kind, value
) -> None:
    client, _, _ = accounting_ui
    for subject in ("viewer", "editor"):
        listing = client.get("/ui/", headers=proxy(subject))
        assert 'href="/ui/accounting"' in listing.text
        response = client.get("/ui/accounting", params=params, headers=proxy(subject))
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert f"Zusammenfassung · {period}" in response.text
        assert re.search(rf'value="{kind}" checked', response.text)
        assert value in response.text
        assert f"ZIP für {period} herunterladen" in response.text
        assert 'name="include_xml"' in response.text
        assert "unverschlüsselt" in response.text
        assert 'src="/ui/accounting.js"' in response.text
        assert client.get("/ui/accounting.js", headers=proxy(subject)).status_code == 200


def test_download_und_verlauf_sind_ausstellergebunden(accounting_ui, engine: Engine) -> None:
    client, first, second = accounting_ui
    for subject, include_xml in (("viewer", True), ("editor", False)):
        response = client.get(
            "/ui/accounting/download",
            params={
                "period": "2020-02",
                "include_xml": str(include_xml).lower(),
                "issuer_id": str(second.issuer_id),
            },
            headers=proxy(subject),
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert 'filename="Buchhaltung_2020-02.zip"' in response.headers["content-disposition"]
        with ZipFile(BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["issuer_id"] == str(first.issuer_id)
            assert manifest["include_xml"] == include_xml
            assert manifest["summary"]["gross_cents"] == 0
            assert archive.read("Rechnungsuebersicht.csv").startswith(b"\xef\xbb\xbf")
    items = history(engine, first.issuer_id).items
    assert len(items) == 2
    assert [item.include_xml for item in items] == [False, True]
    assert all(item.actor.startswith("ui:") and item.result == "created" for item in items)
    assert not history(engine, second.issuer_id).items
    page = client.get("/ui/accounting?period=2020", headers=proxy("viewer"))
    assert "Erstellt" in page.text and "ZIP-Prüfsumme" in page.text
    other = client.get("/ui/accounting?period=2020", headers=proxy("other"))
    assert "Noch keine Exporte" in other.text


def test_verlauf_wird_mit_cursor_in_25er_seiten_angezeigt(accounting_ui, engine: Engine) -> None:
    client, first, second = accounting_ui
    for index in range(27):
        record_export(
            engine,
            first.issuer_id,
            created_at=datetime(2020, 3, 1, tzinfo=UTC),
            actor=f"akteur-{index:02d}",
            period="2020",
            include_xml=index % 2 == 0,
            count=index,
            sha256="a" * 64 if index % 2 else None,
        )
    record_export(
        engine,
        second.issuer_id,
        created_at=datetime(2020, 3, 1, tzinfo=UTC),
        actor="fremdes-konto",
        period="2020",
        include_xml=False,
        count=0,
        sha256=None,
    )
    page = client.get("/ui/accounting?period=2020", headers=proxy("viewer"))
    assert page.status_code == 200
    assert page.text.count('<div class="history-heading">') == 25
    assert "Abgebrochen" in page.text
    assert "fremdes-konto" not in page.text
    match = re.search(r'href="([^"]+)">Ältere Einträge', page.text)
    assert match
    older = client.get(unescape(match[1]), headers=proxy("viewer"))
    assert older.status_code == 200
    assert older.text.count('<div class="history-heading">') == 2
    assert "akteur-00" in older.text and "akteur-01" in older.text
    assert "Neueste Einträge" in older.text
    assert "Ältere Einträge" not in older.text


def test_fehlerhafte_originale_und_offene_belege_werden_gemeinsam_gemeldet(
    accounting_ui, engine: Engine, examples: Path
) -> None:
    client, first, _ = accounting_ui
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    prepared = prepare_preview(request, first, date(2020, 3, 1))
    with Session(engine) as session, session.begin():
        for number, status in (
            ("RE-2020-000001", "archive_pending"),
            ("RE-2020-000002", "issued"),
        ):
            snapshot = IssuanceSnapshot(**dict(prepared), number=number)
            session.add(
                Invoice(
                    issuer_id=first.issuer_id,
                    issue_date=date(2020, 3, 1),
                    number=number,
                    reference=request.external_reference,
                    operation_key=str(uuid4()),
                    request_hash="a" * 64,
                    status=status,
                    snapshot=snapshot.model_dump_json().encode(),
                    pdf=b"Beschaedigtes Original",
                    digest=sha256(b"Original").hexdigest(),
                    link_active=1,
                    rules="synthetisch",
                )
            )
    preview = client.get("/ui/accounting?period=2020-03", headers=proxy("viewer"))
    assert preview.status_code == 409
    assert "RE-2020-000001" in preview.text
    assert "Die Archivierung läuft noch." in preview.text
    assert "ZIP für" not in preview.text
    download = client.get("/ui/accounting/download?period=2020-03", headers=proxy("viewer"))
    assert download.status_code == 409
    assert 'role="alert"' in download.text
    assert "RE-2020-000001" in download.text
    assert "RE-2020-000002" in download.text
    assert "Das Original ist nicht abrufbar" in download.text
    assert "application/zip" not in download.headers["content-type"]
    assert history(engine, first.issuer_id).items[0].result == "failed"


def test_ungueltige_zeitraeume_und_fehlende_anmeldung(accounting_ui, engine: Engine) -> None:
    client, first, _ = accounting_ui
    for url in ("/ui/accounting", "/ui/accounting/download?period=2020"):
        assert client.get(url).status_code == 403
        assert client.get(url, headers=proxy("unbekannt")).status_code == 403
    for period in ("2020-13", "9999", "2020-Q5", "falsch"):
        for path in ("/ui/accounting", "/ui/accounting/download"):
            response = client.get(path, params={"period": period}, headers=proxy("viewer"))
            assert response.status_code == 422
            assert "gültigen Zeitraum" in response.text
    assert not history(engine, first.issuer_id).items


def test_auswahlfelder_decken_die_zeitraumarten_ab() -> None:
    today = date(2026, 12, 19)
    assert accounting_selection("2020", today)["kind"] == "year"
    assert accounting_selection("2020-Q2", today)["quarter"] == 2
    assert accounting_selection("2020-02", today)["month"] == 2
    assert accounting_selection("ungueltig", today)["year"] == 2026


def test_zusammenfassung_und_zip_enthalten_den_betrag_des_ausstellers(
    accounting_ui, engine: Engine, examples: Path, tmp_path: Path
) -> None:
    client, first, _ = accounting_ui
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    prepared = prepare_preview(request, first, date(2020, 3, 1))
    original = b"Synthetisches Original"
    update_settings(engine, first.issuer_id, ArchiveChange(mode="disabled", version=1))
    with Session(engine) as session, session.begin():
        freeze_archive(session, first.issuer_id, local_archive(tmp_path / "archive"))
        snapshot = IssuanceSnapshot(**dict(prepared), number="RE-2020-000001")
        session.add(
            Invoice(
                issuer_id=first.issuer_id,
                issue_date=date(2020, 3, 1),
                number=snapshot.number,
                reference=request.external_reference,
                operation_key=str(uuid4()),
                request_hash="a" * 64,
                status="issued",
                snapshot=snapshot.model_dump_json().encode(),
                pdf=original,
                digest=sha256(original).hexdigest(),
                link_active=1,
                rules="synthetisch",
            )
        )
    page = client.get("/ui/accounting?period=2020-03", headers=proxy("viewer"))
    assert page.status_code == 200 and "3.808,00 €" in page.text
    response = client.get("/ui/accounting/download?period=2020-03", headers=proxy("viewer"))
    assert response.status_code == 200
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.read("Rechnungen/RE-2020-000001.pdf") == original
        assert json.loads(archive.read("manifest.json"))["summary"]["gross_cents"] == 380800


@pytest.mark.parametrize("status", [422, 503, 500])
def test_downloadfehler_werden_deutsch_angezeigt_oder_weitergegeben(
    accounting_ui, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    client, _, _ = accounting_ui

    def failed(*args: object) -> None:
        raise Problem(status, "test_error", "Der Export ist nicht verfügbar.")

    monkeypatch.setattr("invoices.ui.export_archive", failed)
    response = client.get("/ui/accounting/download?period=2020", headers=proxy("viewer"))
    assert response.status_code == status
    if status == 500:
        assert response.json()["code"] == "test_error"
    else:
        assert "Der Export ist nicht verfügbar." in response.text


def test_unerwartete_vorschaufehler_werden_weitergegeben(
    accounting_ui, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = accounting_ui

    def failed(*args: object) -> None:
        raise Problem(503, "test_error", "Der Export ist nicht verfügbar.")

    monkeypatch.setattr("invoices.ui.summarize", failed)
    response = client.get("/ui/accounting?period=2020", headers=proxy("viewer"))
    assert response.status_code == 503
    assert response.json()["code"] == "test_error"
