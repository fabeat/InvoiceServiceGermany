"""Exercise accounting exports through the authenticated HTTP interface."""

import csv
import json
from base64 import b64encode
from collections.abc import Iterator
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any
from uuid import UUID
from zipfile import ZipFile

import facturx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.archive import ArchiveError
from invoices.contracts import IssuanceSnapshot, Issuer
from invoices.database import SCOPES, issue_key
from invoices.documents import render_invoice
from invoices.documents.cii import build_xml
from invoices.domain.calculation import calculate
from invoices.persistence import Invoice, create_issuer

EXPORT = "/v1/exports/accounting"
HEADER = [
    "Belegnummer",
    "Belegart",
    "Ausstellungsdatum",
    "Leistungsbeginn",
    "Leistungsende",
    "Empfänger",
    "Externe Referenz",
    "Bezugsbeleg",
    "Netto",
    "Steuersatz (%)",
    "Steuer",
    "Brutto",
    "PDF-Pfad",
]


class ExportClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 4, 20, 12, 30, 45, tzinfo=tz)


@pytest.fixture
def accounting_api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str], Path]]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile)
        keys = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
            "reader": issue_key(session, first.issuer_id, ("invoice:read",)),
            "forbidden": issue_key(session, first.issuer_id, ("issuer:read",)),
        }
        keys["issuer_id"] = str(first.issuer_id)
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    monkeypatch.setattr("invoices.accounting.datetime", ExportClock)
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 4, 20))
    root = tmp_path / "archive"
    with TestClient(create_app(engine, archive_root=root)) as client:
        yield client, keys, root


def auth(token: str, key: str | None = None) -> dict[str, str]:
    headers = {"X-API-Key": token}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def issue(client: TestClient, token: str, invoice: dict[str, Any], key: str) -> dict[str, Any]:
    response = client.post("/v1/invoices", headers=auth(token, key), json=invoice)
    assert response.status_code == 200, response.text
    return response.json()


def download(client: TestClient, token: str, period: str, xml: bool = False):
    return client.get(
        EXPORT, headers=auth(token), params={"period": period, "include_xml": str(xml).lower()}
    )


def unpack(response, issuer_id: str, period: str, xml: bool):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    digest = sha256(response.content).digest()
    assert response.headers["content-digest"] == f"sha-256=:{b64encode(digest).decode()}:"
    assert int(response.headers["content-length"]) == len(response.content)
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        assert len(archive.namelist()) == len(set(archive.namelist()))
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files.pop("manifest.json"))
    assert manifest["schema_version"] == "1"
    assert manifest["issuer_id"] == issuer_id
    assert manifest["include_xml"] is xml
    assert manifest["summary"]["period"] == period
    assert manifest["summary"]["created_at"] == "2026-04-20T12:30:45+02:00"
    assert manifest["files"] == {name: sha256(data).hexdigest() for name, data in files.items()}
    rows = list(
        csv.reader(StringIO(files["Rechnungsuebersicht.csv"].decode("utf-8-sig")), delimiter=";")
    )
    assert rows[0] == HEADER
    return manifest["summary"], rows[1:], files


def assert_originals(client: TestClient, token: str, records, files, xml: bool) -> None:
    expected = {"Rechnungsuebersicht.csv"}
    for record in records:
        number = record["number"]
        expected.add(f"Rechnungen/{number}.pdf")
        path = f"/v1/invoices/{record['id']}"
        pdf = client.get(path + "/pdf", headers=auth(token))
        original_xml = client.get(path + "/xml", headers=auth(token))
        assert pdf.status_code == original_xml.status_code == 200
        assert files[f"Rechnungen/{number}.pdf"] == pdf.content
        assert sha256(pdf.content).hexdigest() == record["sha256"]
        assert PdfReader(BytesIO(pdf.content)).attachments["factur-x.xml"] == [original_xml.content]
        if xml:
            expected.add(f"XML/{number}.xml")
            assert files[f"XML/{number}.xml"] == original_xml.content
        else:
            assert f"XML/{number}.xml" not in files
    assert set(files) == expected


def test_storno_und_neuausstellung_ueber_monatsgrenzen(
    accounting_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _ = accounting_api
    token = keys["first"]
    march_invoice = invoice | {"service_period": {"start": "2026-03-01", "end": "2026-03-31"}}
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 3, 31))
    original = issue(client, token, march_invoice, "maerz")
    other_invoice = march_invoice | {
        "customer": march_invoice["customer"] | {"name": "Andere Musterfirma"},
        "external_reference": "fremde-referenz",
    }
    other = issue(client, keys["second"], other_invoice, "fremd")
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 4, 1))
    response = client.post(
        f"/v1/invoices/{original['id']}/cancellations",
        headers=auth(token, "storno"),
        json={"reason": "Auftrag aufgehoben"},
    )
    assert response.status_code == 200, response.text
    cancellation = response.json()
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 4, 2))
    replacement_request = march_invoice | {
        "replaces_invoice_id": original["id"],
        "lines": [march_invoice["lines"][0] | {"quantity": "16"}],
    }
    replacement = issue(client, token, replacement_request, "ersatz")

    march, march_rows, march_files = unpack(
        download(client, token, "2026-03", True), keys["issuer_id"], "2026-03", True
    )
    assert march["interim"] is False
    assert [
        march[k]
        for k in ("invoice_count", "cancellation_count", "net_cents", "tax_cents", "gross_cents")
    ] == [1, 0, 320000, 60800, 380800]
    assert len(march_rows) == 1
    assert march_rows[0][:6] == [
        original["number"],
        "Rechnung",
        "31.03.2026",
        "01.03.2026",
        "31.03.2026",
        invoice["customer"]["name"],
    ]
    assert march_rows[0][7:] == [
        "",
        "3200,00",
        "19",
        "608,00",
        "3808,00",
        f"Rechnungen/{original['number']}.pdf",
    ]
    assert march_rows[0][6] == invoice["external_reference"]
    assert_originals(client, token, [original], march_files, True)

    april, april_rows, april_files = unpack(
        download(client, token, "2026-04"), keys["issuer_id"], "2026-04", False
    )
    assert april["interim"] is True
    assert [
        april[k]
        for k in ("invoice_count", "cancellation_count", "net_cents", "tax_cents", "gross_cents")
    ] == [1, 1, -160000, -30400, -190400]
    assert [row[:3] for row in april_rows] == [
        [cancellation["number"], "Storno", "01.04.2026"],
        [replacement["number"], "Neuausstellung", "02.04.2026"],
    ]
    assert [row[7:12] for row in april_rows] == [
        [original["number"], "-3200,00", "19", "-608,00", "-3808,00"],
        [original["number"], "1600,00", "19", "304,00", "1904,00"],
    ]
    assert_originals(client, token, [cancellation, replacement], april_files, False)
    summary = client.get(
        EXPORT + "/summary", headers=auth(keys["reader"]), params={"period": "2026-04"}
    )
    assert summary.status_code == 200 and summary.json() == april
    assert summary.headers["cache-control"] == "no-store"
    april_download = download(client, token, "2026-04")
    assert (
        april_download.headers["content-disposition"]
        == 'attachment; filename="Buchhaltung_2026-04_Zwischenstand_2026-04-20.zip"'
    )
    other_zip = download(client, keys["second"], "2026-03", True)
    with ZipFile(BytesIO(other_zip.content)) as archive:
        other_manifest = json.loads(archive.read("manifest.json"))
        assert other_manifest["issuer_id"] != keys["issuer_id"]
        other_csv = list(
            csv.reader(
                StringIO(archive.read("Rechnungsuebersicht.csv").decode("utf-8-sig")), delimiter=";"
            )
        )
        assert len(other_csv) == 2
        assert other_csv[1][0] == other["number"]
        assert other_csv[1][5:7] == ["Andere Musterfirma", "fremde-referenz"]
        assert (
            archive.read(f"Rechnungen/{other['number']}.pdf")
            != march_files[f"Rechnungen/{original['number']}.pdf"]
        )
    assert (
        client.get(EXPORT + "/summary", headers=auth(token), params={"period": "2026-Q1"}).json()[
            "gross_cents"
        ]
        == 380800
    )
    assert (
        client.get(EXPORT + "/summary", headers=auth(token), params={"period": "2026"}).json()[
            "gross_cents"
        ]
        == 190400
    )


def test_leere_zeitraeume_rechte_und_exportverlauf(accounting_api) -> None:
    client, keys, _ = accounting_api
    for suffix in ("", "/summary", "/history"):
        params = {} if suffix == "/history" else {"period": "2026-02"}
        for headers, status, code in (
            ({}, 401, "unauthorized"),
            (auth("ungueltig"), 401, "unauthorized"),
            (auth(keys["forbidden"]), 403, "forbidden"),
        ):
            response = client.get(EXPORT + suffix, headers=headers, params=params)
            assert response.status_code == status and response.json()["code"] == code
    for period in ("2026-05", "2027", "2026-Q2X", "2026-13", "2026-2"):
        for suffix in ("", "/summary"):
            response = client.get(
                EXPORT + suffix, headers=auth(keys["reader"]), params={"period": period}
            )
            assert response.status_code == 422
    history_url = EXPORT + "/history"
    assert client.get(history_url, headers=auth(keys["reader"])).json() == {
        "items": [],
        "next_cursor": None,
    }
    responses = []
    for period, xml in (("2026-02", False), ("2026-Q1", True), ("2025", False)):
        response = download(client, keys["reader"], period, xml)
        summary, rows, files = unpack(response, keys["issuer_id"], period, xml)
        assert not summary["interim"]
        assert [
            summary[k]
            for k in (
                "invoice_count",
                "cancellation_count",
                "net_cents",
                "tax_cents",
                "gross_cents",
            )
        ] == [0] * 5
        assert rows == [] and set(files) == {"Rechnungsuebersicht.csv"}
        assert (
            response.headers["content-disposition"]
            == f'attachment; filename="Buchhaltung_{period}.zip"'
        )
        responses.append(response)
    page = client.get(history_url, headers=auth(keys["reader"]), params={"limit": 2})
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    items = page.json()["items"]
    assert [item["period"] for item in items] == ["2025", "2026-Q1"]
    for item, response in zip(items, reversed(responses[1:]), strict=True):
        assert item["sha256"] == sha256(response.content).hexdigest()
        assert item["result"] == "created" and item["count"] == 0
        assert item["actor"] == "api:" + sha256(keys["reader"].encode()).hexdigest()
        assert item["created_at"] == "2026-04-20T12:30:45+02:00"
    assert [item["include_xml"] for item in items] == [False, True]
    cursor = page.json()["next_cursor"]
    assert cursor == items[-1]["id"]
    older = client.get(
        history_url, headers=auth(keys["reader"]), params={"limit": 2, "cursor": cursor}
    ).json()
    assert older["next_cursor"] is None and len(older["items"]) == 1
    assert older["items"][0]["sha256"] == sha256(responses[0].content).hexdigest()
    assert client.get(history_url, headers=auth(keys["second"])).json() == {
        "items": [],
        "next_cursor": None,
    }
    for params in ({"limit": 0}, {"limit": 101}, {"cursor": 0}):
        assert (
            client.get(history_url, headers=auth(keys["reader"]), params=params).status_code == 422
        )


def test_fehlende_beschaedigte_und_ausstehende_originale_verhindern_zip(
    accounting_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, root = accounting_api
    token = keys["first"]
    good = issue(client, token, invoice, "gut")
    missing = issue(client, token, invoice, "fehlt")
    corrupt = issue(client, token, invoice, "defekt")
    missing_path = next(root.glob(f"*/{UUID(missing['id']).hex}.pdf"))
    corrupt_path = next(root.glob(f"*/{UUID(corrupt['id']).hex}.pdf"))
    missing_path.unlink()
    corrupt_path.chmod(0o600)
    corrupt_path.write_bytes(b"synthetic damaged original")
    with monkeypatch.context() as patch:

        def unavailable(*_args):
            raise ArchiveError("Synthetic archive failure")

        patch.setattr("invoices.archive.LocalArchive.store", unavailable)
        pending_response = client.post("/v1/invoices", headers=auth(token, "offen"), json=invoice)
    assert pending_response.status_code == 202, pending_response.text
    pending = pending_response.json()
    assert pending["status"] == "archive_pending"
    summary = client.get(EXPORT + "/summary", headers=auth(token), params={"period": "2026-04"})
    assert summary.status_code == 409 and summary.json()["code"] == "export_blocked"
    assert [issue["number"] for issue in summary.json()["issues"]] == [pending["number"]]
    for xml in (False, True):
        blocked = download(client, token, "2026-04", xml)
        assert blocked.status_code == 409 and blocked.headers["content-type"].startswith(
            "application/json"
        )
        assert blocked.json()["code"] == "export_blocked"
        assert blocked.headers["cache-control"] == "no-store"
        issues = {issue["number"]: issue["reason"] for issue in blocked.json()["issues"]}
        assert set(issues) == {missing["number"], corrupt["number"], pending["number"]}
        assert "läuft" in issues[pending["number"]]
        assert all(issues[number] for number in (missing["number"], corrupt["number"]))
        assert good["number"] not in issues
        assert not blocked.content.startswith(b"PK")
    history = client.get(EXPORT + "/history", headers=auth(token)).json()["items"]
    assert len(history) == 2
    assert all(
        item["result"] == "failed" and item["sha256"] is None and item["count"] == 4
        for item in history
    )
    assert [item["include_xml"] for item in history] == [True, False]


def test_deaktiviertes_archiv_liefert_gespeicherte_originale(accounting_api, invoice) -> None:
    client, keys, root = accounting_api
    response = client.put(
        "/v1/issuer/archive", headers=auth(keys["first"]), json={"mode": "disabled", "version": 1}
    )
    assert response.status_code == 200, response.text
    record = issue(client, keys["first"], invoice, "ohne-archiv")
    assert record["status"] == "issued" and not root.exists()
    summary, rows, files = unpack(
        download(client, keys["first"], "2026-04", True), keys["issuer_id"], "2026-04", True
    )
    assert summary["interim"] and summary["gross_cents"] == 380800
    assert len(rows) == 1
    assert_originals(client, keys["first"], [record], files, True)
    assert not root.exists()


def test_textfelder_im_csv_werden_als_text_ausgegeben(accounting_api, invoice) -> None:
    client, keys, _ = accounting_api
    payload = invoice | {
        "external_reference": "=1+1",
        "customer": invoice["customer"] | {"name": "+Musterfirma"},
    }
    record = issue(client, keys["first"], payload, "textfelder")
    _, rows, _ = unpack(
        download(client, keys["first"], "2026-04"), keys["issuer_id"], "2026-04", False
    )
    assert len(rows) == 1 and rows[0][0] == record["number"]
    assert rows[0][5:7] == ["'+Musterfirma", "'=1+1"]


def test_beschaedigte_steuer_und_teilweises_vollstorno_blockieren_export(
    accounting_api, invoice, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, _ = accounting_api
    token = keys["first"]
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 3, 31))
    original = issue(client, token, invoice, "maerz")
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 4, 1))
    response = client.post(
        f"/v1/invoices/{original['id']}/cancellations",
        headers=auth(token, "storno"),
        json={"reason": "Auftrag aufgehoben"},
    )
    assert response.status_code == 200
    credit = response.json()
    other = issue(client, token, invoice, "steuer")
    assert download(client, token, "2026-04").status_code == 200
    with Session(engine) as session, session.begin():
        for item in (credit, other):
            row = session.scalars(select(Invoice).where(Invoice.id == UUID(item["id"]))).one()
            saved = json.loads(row.snapshot)
            if item is credit:
                saved["request"]["lines"][0]["quantity"] = "16"
                saved["totals"].update(
                    line_net_cents=[160000], net_cents=160000, tax_cents=30400, gross_cents=190400
                )
            else:
                saved["totals"]["tax_rate_percent"] = 16
            row.snapshot = json.dumps(saved).encode()
    for path in (EXPORT + "/summary", EXPORT):
        blocked = client.get(path, params={"period": "2026-04"}, headers=auth(keys["reader"]))
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "export_blocked"
        assert {issue["number"] for issue in blocked.json()["issues"]} == {
            credit["number"],
            other["number"],
        }
    assert download(client, token, "2026-03").status_code == 200


def test_falsche_xml_belegart_und_defekter_belegstand_werden_gemeinsam_gemeldet(
    accounting_api, invoice, engine: Engine
) -> None:
    client, keys, _ = accounting_api
    token = keys["first"]
    settings = client.put(
        "/v1/issuer/archive", headers=auth(token), json={"mode": "disabled", "version": 1}
    )
    assert settings.status_code == 200
    original = issue(client, token, invoice, "rechnung")
    response = client.post(
        f"/v1/invoices/{original['id']}/cancellations",
        headers=auth(token, "storno"),
        json={"reason": "Auftrag aufgehoben"},
    )
    assert response.status_code == 200
    numbers = {original["number"], response.json()["number"]}
    altered: dict[UUID, bytes] = {}
    with Session(engine) as session, session.begin():
        for row in session.scalars(
            select(Invoice).where(Invoice.issuer_id == UUID(keys["issuer_id"]))
        ):
            saved = IssuanceSnapshot.model_validate_json(row.snapshot)
            before, after = (b">381<", b">380<") if row.original_id else (b">380<", b">381<")
            xml = build_xml(saved).replace(before, after, 1)
            altered[row.id] = facturx.generate_from_binary(
                render_invoice(saved), xml, afrelationship="alternative"
            )
            row.snapshot = b"{}"

    only_data = download(client, token, "2026-04")
    assert only_data.status_code == 409
    reasons = only_data.json()["issues"]
    assert len(reasons) == 2 and {issue["number"] for issue in reasons} == numbers
    assert all("Belegstand ist ungültig" in issue["reason"] for issue in reasons)

    with Session(engine) as session, session.begin():
        for row in session.scalars(
            select(Invoice).where(Invoice.issuer_id == UUID(keys["issuer_id"]))
        ):
            pdf = altered[row.id]
            row.pdf = pdf
            row.digest = sha256(pdf).hexdigest()
    for include_xml in (False, True):
        blocked = download(client, token, "2026-04", include_xml)
        assert blocked.status_code == 409
        issues = blocked.json()["issues"]
        assert len(issues) == 4
        for number in numbers:
            problems = [item["reason"] for item in issues if item["number"] == number]
            assert any("Belegstand ist ungültig" in problem for problem in problems)
            assert any("Original ist nicht abrufbar" in problem for problem in problems)
    attempts = client.get(EXPORT + "/history", headers=auth(token)).json()["items"]
    assert len(attempts) == 3 and all(item["count"] == 2 for item in attempts)


def assert_export_blocked(response, number: str) -> None:
    assert response.status_code == 409, response.text[:200]
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["code"] == "export_blocked"
    assert any(issue["number"] == number and issue["reason"] for issue in body["issues"])


@pytest.mark.parametrize("include_xml", [False, True])
def test_konsistent_veraenderte_menge_und_betraege_blockieren_export(
    accounting_api, invoice, engine: Engine, include_xml: bool
) -> None:
    client, keys, _ = accounting_api
    original = issue(client, keys["first"], invoice, "rechnung")
    with Session(engine) as session, session.begin():
        row = session.scalars(select(Invoice).where(Invoice.id == UUID(original["id"]))).one()
        saved = json.loads(row.snapshot)
        saved["request"]["lines"][0]["quantity"] = "1"
        snapshot = IssuanceSnapshot.model_validate_json(json.dumps(saved))
        totals = calculate(snapshot.request, snapshot.issuer.profile)
        assert totals.gross_cents != original["gross_cents"]
        saved["totals"] = totals.model_dump(mode="json")
        row.snapshot = json.dumps(saved).encode()

    assert_export_blocked(
        download(client, keys["first"], "2026-04", include_xml), original["number"]
    )


@pytest.mark.parametrize("include_xml", [False, True])
def test_fremdes_original_mit_passender_pruefsumme_blockiert_export(
    accounting_api, invoice, engine: Engine, include_xml: bool
) -> None:
    client, keys, _ = accounting_api
    settings = client.put(
        "/v1/issuer/archive", headers=auth(keys["first"]), json={"mode": "disabled", "version": 1}
    )
    assert settings.status_code == 200
    original = issue(client, keys["first"], invoice, "erste-rechnung")
    other = issue(client, keys["second"], invoice, "zweite-rechnung")
    assert original["number"] == other["number"]
    assert original["issue_date"] == other["issue_date"]
    assert original["sha256"] != other["sha256"]
    with Session(engine) as session, session.begin():
        first = session.scalars(select(Invoice).where(Invoice.id == UUID(original["id"]))).one()
        second = session.scalars(select(Invoice).where(Invoice.id == UUID(other["id"]))).one()
        assert second.pdf and sha256(second.pdf).hexdigest() == other["sha256"]
        first.pdf, first.digest = second.pdf, second.digest

    assert_export_blocked(
        download(client, keys["first"], "2026-04", include_xml), original["number"]
    )
    for extension in ("pdf", "xml"):
        response = client.get(
            f"/v1/invoices/{original['id']}/{extension}", headers=auth(keys["reader"])
        )
        assert response.status_code == 503
        assert response.json()["code"] == "archive_unavailable"


def test_mixed_tax_rates(accounting_api, examples: Path) -> None:
    client, keys, _ = accounting_api
    payload = json.loads((examples / "invoice-mixed.json").read_text())
    payload["service_period"] = {"start": "2026-03-01", "end": "2026-03-31"}
    response = client.patch(
        "/v1/issuer",
        headers=auth(keys["first"]) | {"X-Issuer-Version": "1"},
        json={"default_tax_rate": "7.8"},
    )
    assert response.status_code == 200
    receipt = issue(client, keys["first"], payload, "mixed")
    assert receipt["net_cents"] == 170000
    assert receipt["tax_cents"] == 12800
    assert receipt["gross_cents"] == 182800
    summary, rows, _ = unpack(
        download(client, keys["first"], "2026", True), keys["issuer_id"], "2026", True
    )
    assert summary["invoice_count"] == 1
    assert sorted(row[8:12] for row in rows) == [
        ["1500,00", "7,8", "117,00", "1617,00"],
        ["200,00", "5,5", "11,00", "211,00"],
    ]

    response = client.patch(
        "/v1/issuer",
        headers=auth(keys["first"]) | {"X-Issuer-Version": "2"},
        json={"default_tax_rate": "reduced"},
    )
    assert response.is_success
    assert issue(client, keys["first"], payload, "mixed") == receipt
    credit = client.post(
        f"/v1/invoices/{receipt['id']}/cancellations",
        headers=auth(keys["first"], "cancel-mixed"),
        json={"reason": "Auftrag aufgehoben"},
    )
    assert credit.status_code == 200 and credit.json()["tax_cents"] == -12800
    summary, rows, files = unpack(
        download(client, keys["first"], "2026", True), keys["issuer_id"], "2026", True
    )
    assert summary["invoice_count"] == summary["cancellation_count"] == 1
    assert summary["net_cents"] == summary["tax_cents"] == summary["gross_cents"] == 0
    assert len(rows) == 4
    assert sorted(row[8:12] for row in rows if row[1] == "Storno") == [
        ["-1500,00", "7,8", "-117,00", "-1617,00"],
        ["-200,00", "5,5", "-11,00", "-211,00"],
    ]
    assert_originals(client, keys["first"], [receipt, credit.json()], files, True)


def test_profile_rate_approval_and_small_business_limits(accounting_api, invoice) -> None:
    client, keys, _ = accounting_api
    token = keys["first"]

    def patch(version: int, **changes: Any):
        return client.patch(
            "/v1/issuer", headers=auth(token) | {"X-Issuer-Version": str(version)}, json=changes
        )

    def preview():
        return client.post("/v1/invoices/preview", json=invoice, headers=auth(token))

    assert patch(1, default_tax_rate="8.25").is_success
    approval = preview().headers["x-preview-fingerprint"]
    assert patch(2, default_tax_rate="reduced").is_success
    stale = client.post(
        "/v1/invoices",
        headers=auth(token, "changed") | {"X-Preview-Fingerprint": approval},
        json=invoice,
    )
    assert stale.status_code == 409
    assert (
        "default_tax_rate"
        not in client.get("/v1/issuer", headers=auth(keys["second"])).json()["profile"]
    )
    assert patch(3, tax_category="small_business").status_code == 422
    assert patch(3, tax_category="small_business", default_tax_rate=None).is_success
    invoice["lines"][0].update(tax_category="small_business", tax_rate="7")
    rejected = preview()
    assert rejected.status_code == 422 and rejected.json()["field"] == "body.lines.0.tax_rate"
    del invoice["lines"][0]["tax_rate"]
    assert preview().is_success
