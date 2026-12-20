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
from pypdf import PdfWriter
from sqlalchemy import Engine, update
from sqlalchemy.orm import Session

from invoices import accounting
from invoices.api import create_app
from invoices.archive_settings import ArchiveChange, freeze_archive, local_archive, update_settings
from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, IssuerSnapshot, Preview
from invoices.documents.finalize import validated_pdf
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
    # Keep local document validation active when veraPDF is unavailable.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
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


def synthetic_original(prepared: Preview, number: str) -> bytes:
    snapshot = IssuanceSnapshot(**dict(prepared), number=number)
    return validated_pdf(snapshot)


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


def test_alle_originale_aus_der_vorschau_pruefen_ohne_exportverlauf(
    accounting_ui, engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, first, second = accounting_ui
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    prepared = prepare_preview(request, first, date(2020, 3, 1))
    originals = {
        number: synthetic_original(prepared, number)
        for number in ("RE-2020-000001", "RE-2020-000002", "RE-2020-000003")
    }
    update_settings(engine, first.issuer_id, ArchiveChange(mode="disabled", version=1))
    with Session(engine) as session, session.begin():
        freeze_archive(session, first.issuer_id, local_archive(tmp_path / "archive"))
        for number, status, pdf in (
            ("RE-2020-000001", "archive_pending", originals["RE-2020-000001"]),
            ("RE-2020-000002", "issued", b"Beschaedigt"),
            ("RE-2020-000003", "issued", originals["RE-2020-000003"]),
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
                    pdf=pdf,
                    digest=sha256(originals[number]).hexdigest(),
                    link_active=1,
                    rules="synthetisch",
                )
            )
        session.add(
            Invoice(
                issuer_id=second.issuer_id,
                issue_date=date(2020, 3, 1),
                number="RE-2020-000004",
                operation_key=str(uuid4()),
                request_hash="a" * 64,
                status="reserved",
                snapshot=b"{}",
                link_active=1,
                rules="synthetisch",
            )
        )

    preview = client.get("/ui/accounting?period=2020-03", headers=proxy("viewer"))
    assert preview.status_code == 409
    assert "RE-2020-000001" in preview.text and "RE-2020-000002" not in preview.text
    assert "Alle Originale prüfen" in preview.text
    form = re.search(
        r'<button class="button button-secondary accounting-check-originals" type="submit"\s*'
        r'form="accounting-picker" formaction="([^"]+)" name="period" value="([^"]+)">',
        preview.text,
    )
    assert form and form[2] == "2020-03"
    checked: list[str] = []
    read_original = accounting.original_document

    def track_original(db, archive, issuer_id, info, reader):
        checked.append(info.number)
        return read_original(db, archive, issuer_id, info, reader)

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "Die Originalprüfung darf keinen Export erstellen oder protokollieren."
        )

    with monkeypatch.context() as patch:
        patch.setattr(accounting, "original_document", track_original)
        patch.setattr(accounting, "AccountingZip", forbidden)
        patch.setattr(accounting, "record_export", forbidden)
        patch.setattr("invoices.ui.summarize", forbidden)
        stale = client.get(
            form[1],
            params={"period": form[2], "year": 2020, "kind": "month", "month": 4},
            headers=proxy("viewer"),
        )
        assert stale.status_code == 409 and "Die Auswahl wurde geändert" in stale.text
        assert not checked
        response = client.get(
            form[1],
            params={
                "period": form[2],
                "year": 2020,
                "kind": "month",
                "month": 3,
                "quarter": 1,
                "issuer_id": str(second.issuer_id),
            },
            headers=proxy("viewer") | {"Sec-Fetch-Site": "same-origin"},
        )
        assert response.status_code == 409
        assert response.headers["cache-control"] == "no-store"
        assert "RE-2020-000001" in response.text and "RE-2020-000002" in response.text
        assert "Das Original ist nicht abrufbar" in response.text
        assert "RE-2020-000004" not in response.text
        assert checked == ["RE-2020-000002", "RE-2020-000003"]
        with Session(engine) as session, session.begin():
            session.execute(
                update(Invoice)
                .where(Invoice.issuer_id == first.issuer_id, Invoice.number == "RE-2020-000001")
                .values(status="issued")
            )
            session.execute(
                update(Invoice)
                .where(Invoice.issuer_id == first.issuer_id, Invoice.number == "RE-2020-000002")
                .values(pdf=originals["RE-2020-000002"])
            )
        checked.clear()
        success = client.get(form[1], params={"period": form[2]}, headers=proxy("editor"))
        assert success.status_code == 200
        assert "wurden erfolgreich geprüft" in success.text
        assert "ZIP für 2020-03 herunterladen" in success.text
        assert checked == ["RE-2020-000001", "RE-2020-000002", "RE-2020-000003"]
    assert not history(engine, first.issuer_id).items
    assert not history(engine, second.issuer_id).items
    download = client.get("/ui/accounting/download?period=2020-03", headers=proxy("viewer"))
    assert download.status_code == 200 and download.headers["content-type"] == "application/zip"
    assert len(history(engine, first.issuer_id).items) == 1
    other = client.get("/ui/accounting/check?period=2020-03", headers=proxy("other"))
    assert other.status_code == 409
    assert "RE-2020-000004" in other.text and "RE-2020-000001" not in other.text
    assert not history(engine, second.issuer_id).items


def test_originalpruefung_verlangt_anmeldung_und_sichere_herkunft(
    accounting_ui, engine: Engine
) -> None:
    client, first, _ = accounting_ui
    path = "/ui/accounting/check?period=2020"
    assert client.get(path).status_code == 403
    assert client.get(path, headers=proxy("unbekannt")).status_code == 403
    for site in ("same-site", "cross-site"):
        assert (
            client.get(path, headers=proxy("viewer") | {"Sec-Fetch-Site": site}).status_code == 403
        )
    for site in ("none", "same-origin"):
        assert (
            client.get(path, headers=proxy("viewer") | {"Sec-Fetch-Site": site}).status_code == 200
        )
    invalid = client.get("/ui/accounting/check?period=2020-Q5", headers=proxy("viewer"))
    assert invalid.status_code == 422 and "gültigen Zeitraum" in invalid.text
    assert not history(engine, first.issuer_id).items


@pytest.mark.parametrize("status", [503, 500])
def test_fehler_der_originalpruefung_werden_angezeigt_oder_weitergegeben(
    accounting_ui, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    client, _, _ = accounting_ui

    def failed(*args: object) -> None:
        raise Problem(status, "test_error", "Die Prüfung ist nicht verfügbar.")

    monkeypatch.setattr("invoices.ui.verify_period", failed)
    response = client.get("/ui/accounting/check?period=2020", headers=proxy("viewer"))
    assert response.status_code == status
    if status == 500:
        assert response.json()["code"] == "test_error"
    else:
        assert "Die Prüfung ist nicht verfügbar." in response.text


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
    original = synthetic_original(prepared, "RE-2020-000001")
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


@pytest.mark.parametrize("format", ["kein_pdf", "leeres_pdf"])
def test_original_ohne_hybriddokument_scheitert_trotz_passender_pruefsumme(
    accounting_ui, engine: Engine, examples: Path, tmp_path: Path, format: str
) -> None:
    client, first, _ = accounting_ui
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    prepared = prepare_preview(request, first, date(2020, 3, 1))
    snapshot = IssuanceSnapshot(**dict(prepared), number="RE-2020-000001")
    if format == "leeres_pdf":
        output = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.write(output)
        original = output.getvalue()
    else:
        original = b"Kein PDF"
    update_settings(engine, first.issuer_id, ArchiveChange(mode="disabled", version=1))
    with Session(engine) as session, session.begin():
        freeze_archive(session, first.issuer_id, local_archive(tmp_path / "archive"))
        session.add(
            Invoice(
                issuer_id=first.issuer_id,
                issue_date=snapshot.issue_date,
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

    check = client.get("/ui/accounting/check?period=2020-03", headers=proxy("viewer"))
    assert check.status_code == 409
    assert "RE-2020-000001" in check.text and "Das Original ist nicht abrufbar" in check.text
    assert not history(engine, first.issuer_id).items
    for include_xml in (False, True):
        response = client.get(
            "/ui/accounting/download",
            params={"period": "2020-03", "include_xml": str(include_xml).lower()},
            headers=proxy("viewer"),
        )
        assert response.status_code == 409
        assert "RE-2020-000001" in response.text
        assert "Das Original ist nicht abrufbar" in response.text
        assert "application/zip" not in response.headers["content-type"]
        item = history(engine, first.issuer_id).items[0]
        assert (item.result, item.count, item.include_xml) == ("failed", 1, include_xml)
    assert len(history(engine, first.issuer_id).items) == 2


def test_ungueltiger_belegstand_und_beschaedigtes_original_zaehlen_einmal(
    accounting_ui, engine: Engine, tmp_path: Path
) -> None:
    client, first, _ = accounting_ui
    update_settings(engine, first.issuer_id, ArchiveChange(mode="disabled", version=1))
    with Session(engine) as session, session.begin():
        freeze_archive(session, first.issuer_id, local_archive(tmp_path / "archive"))
        for number, status in (
            ("RE-2020-000001", "issued"),
            ("RE-2020-000002", "archive_pending"),
        ):
            session.add(
                Invoice(
                    issuer_id=first.issuer_id,
                    issue_date=date(2020, 3, 1),
                    number=number,
                    operation_key=str(uuid4()),
                    request_hash="a" * 64,
                    status=status,
                    snapshot=b"{}",
                    pdf=b"Beschaedigt",
                    digest=sha256(b"Original").hexdigest(),
                    link_active=1,
                    rules="synthetisch",
                )
            )

    def assert_issues(response) -> None:
        assert response.status_code == 409
        issues = re.findall(r"<li><strong>([^<]+)</strong> · ([^<]+)</li>", response.text)
        assert len(issues) == 3
        reasons = [reason for number, reason in issues if number == "RE-2020-000001"]
        assert any("Belegstand ist ungültig" in reason for reason in reasons)
        assert any("Original ist nicht abrufbar" in reason for reason in reasons)
        assert ("RE-2020-000002", "Die Archivierung läuft noch.") in issues

    assert_issues(client.get("/ui/accounting/check?period=2020-03", headers=proxy("viewer")))
    assert not history(engine, first.issuer_id).items
    assert_issues(client.get("/ui/accounting/download?period=2020-03", headers=proxy("viewer")))
    items = history(engine, first.issuer_id).items
    assert len(items) == 1 and (items[0].result, items[0].count) == ("failed", 2)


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
