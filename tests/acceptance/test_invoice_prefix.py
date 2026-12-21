"""Exercise invoice prefix ownership and locking through the public API."""

import csv
import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from io import BytesIO, StringIO
from pathlib import Path
from threading import Barrier
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.archive import ArchiveError
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer


class ExportClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2027, 1, 2, 12, 0, tzinfo=tz)


@pytest.fixture
def prefix_api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        keys = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
            "reader": issue_key(session, first.issuer_id, ("issuer:read",)),
        }
    # Keep local document validation except for the optional external PDF/A executable.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2026, 12, 31))
    monkeypatch.setattr("invoices.accounting.datetime", ExportClock)
    with TestClient(create_app(engine, archive_root=tmp_path / "archive")) as client:
        yield client, keys


def _auth(token: str, **headers: str) -> dict[str, str]:
    return {"X-API-Key": token, **headers}


def _profile(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get("/v1/issuer", headers=_auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def _change(client: TestClient, token: str, version: int, **changes: Any):
    return client.patch(
        "/v1/issuer", headers=_auth(token, **{"X-Issuer-Version": str(version)}), json=changes
    )


def _issue(client: TestClient, token: str, invoice: dict[str, Any], key: str, **headers: str):
    return client.post(
        "/v1/invoices", headers=_auth(token, **{"Idempotency-Key": key, **headers}), json=invoice
    )


def _locked(response) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "invoice_prefix_locked"
    assert response.json()["field"] == "body.invoice_prefix"


def _assert_original(client: TestClient, token: str, record: dict[str, Any]) -> tuple[bytes, bytes]:
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=_auth(token))
    xml = client.get(path + "/xml", headers=_auth(token))
    assert pdf.status_code == xml.status_code == 200
    reader = PdfReader(BytesIO(pdf.content))
    assert reader.attachments["factur-x.xml"] == [xml.content]
    assert record["number"] in "\n".join(page.extract_text() for page in reader.pages)
    root = ET.fromstring(xml.content)
    assert root.findtext(".//{*}ExchangedDocument/{*}ID") == record["number"]
    return pdf.content, xml.content


def _assert_export(
    client: TestClient, token: str, period: str, records: list[dict[str, Any]]
) -> None:
    response = client.get(
        "/v1/exports/accounting",
        headers=_auth(token),
        params={"period": period, "include_xml": "true"},
    )
    assert response.status_code == 200, response.text[:200]
    with ZipFile(BytesIO(response.content)) as archive:
        rows = list(
            csv.DictReader(
                StringIO(archive.read("Rechnungsuebersicht.csv").decode("utf-8-sig")), delimiter=";"
            )
        )
        manifest = json.loads(archive.read("manifest.json"))
        assert {row["Belegnummer"] for row in rows} == {record["number"] for record in records}
        expected = {"Rechnungsuebersicht.csv", "manifest.json"}
        for record in records:
            number = record["number"]
            pdf_path, xml_path = f"Rechnungen/{number}.pdf", f"XML/{number}.xml"
            expected.update((pdf_path, xml_path))
            pdf, xml = _assert_original(client, token, record)
            assert archive.read(pdf_path) == pdf and archive.read(xml_path) == xml
            assert any(row["Belegnummer"] == number and row["PDF-Pfad"] == pdf_path for row in rows)
        assert set(archive.namelist()) == expected
        assert set(manifest["files"]) == expected - {"manifest.json"}


def test_praefix_vor_erstvergabe_aenderbar_und_danach_ausstellergebunden(
    prefix_api, invoice
) -> None:
    client, keys = prefix_api
    first, second = keys["first"], keys["second"]
    initial = _profile(client, first)
    other = _profile(client, second)
    assert initial["profile"]["invoice_prefix"] == other["profile"]["invoice_prefix"] == "RE"
    assert initial["invoice_prefix_locked"] is other["invoice_prefix_locked"] is False
    assert _change(client, keys["reader"], 1, invoice_prefix="FG-RE").status_code == 403

    preview = client.post("/v1/invoices/preview", headers=_auth(first), json=invoice)
    assert preview.status_code == 200, preview.text[:200]
    assert _profile(client, first) == initial
    changed = _change(client, first, 1, invoice_prefix="FG-RE")
    assert changed.status_code == 200, changed.text
    assert changed.json()["profile"]["invoice_prefix"] == "FG-RE"
    assert changed.json()["invoice_prefix_locked"] is False
    stale = _issue(
        client,
        first,
        invoice,
        "veraltet",
        **{"X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"]},
    )
    assert stale.status_code == 409, stale.text
    assert _profile(client, first)["invoice_prefix_locked"] is False

    current_preview = client.post("/v1/invoices/preview", headers=_auth(first), json=invoice)
    assert current_preview.status_code == 200
    issued = _issue(
        client,
        first,
        invoice,
        "erste",
        **{"X-Preview-Fingerprint": current_preview.headers["x-preview-fingerprint"]},
    )
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert record["number"] == "FG-RE-2026-000001"
    assert _profile(client, first)["invoice_prefix_locked"] is True
    _locked(_change(client, first, 2, invoice_prefix="NEU", name="Nicht speichern"))
    assert _profile(client, first)["profile"]["name"] == initial["profile"]["name"]
    assert _profile(client, second) == other

    unchanged = _change(client, first, 2, invoice_prefix="FG-RE", name="Neue Musterkanzlei")
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["profile"]["name"] == "Neue Musterkanzlei"
    assert unchanged.json()["invoice_prefix_locked"] is True
    renamed = _change(client, first, unchanged.json()["version"], city="Bremen")
    assert renamed.status_code == 200 and renamed.json()["invoice_prefix_locked"] is True
    assert _change(client, second, 1, invoice_prefix="AB2").status_code == 200
    second_issue = _issue(client, second, invoice, "erste")
    assert second_issue.status_code == 200, second_issue.text
    assert second_issue.json()["number"] == "AB2-2026-000001"
    assert client.get(f"/v1/invoices/{record['id']}/pdf", headers=_auth(second)).status_code == 404
    retried = _issue(
        client,
        first,
        invoice,
        "erste",
        **{"X-Preview-Fingerprint": current_preview.headers["x-preview-fingerprint"]},
    )
    assert retried.status_code == 200 and retried.json()["id"] == record["id"]


def test_praefix_bleibt_ueber_jahreswechsel_bei_storno_und_export_erhalten(
    prefix_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys = prefix_api
    token = keys["first"]
    changed = _change(client, token, 1, invoice_prefix="FG-RE")
    assert changed.status_code == 200
    issued = _issue(client, token, invoice, "original")
    assert issued.status_code == 200, issued.text
    original = issued.json()
    assert original["number"] == "FG-RE-2026-000001"
    original_bytes = _assert_original(client, token, original)

    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2027, 1, 1))
    _locked(_change(client, token, 2, invoice_prefix="RE"))
    assert _profile(client, token)["invoice_prefix_locked"] is True
    cancellation = client.post(
        f"/v1/invoices/{original['id']}/cancellations",
        headers=_auth(token, **{"Idempotency-Key": "storno"}),
        json={"reason": "Auftrag aufgehoben"},
    )
    assert cancellation.status_code == 200, cancellation.text
    credit = cancellation.json()
    assert credit["number"] == "FG-RE-2027-000001"
    assert credit["original_id"] == original["id"]
    _, credit_xml = _assert_original(client, token, credit)
    assert (
        ET.fromstring(credit_xml).findtext(".//{*}InvoiceReferencedDocument/{*}IssuerAssignedID")
        == original["number"]
    )
    assert _assert_original(client, token, original) == original_bytes

    replacement = _issue(client, token, invoice | {"replaces_invoice_id": original["id"]}, "ersatz")
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()["number"] == "FG-RE-2027-000002"

    _assert_export(client, token, "2026", [original])
    _assert_export(client, token, "2027", [credit, replacement.json()])


def test_archivfehler_sperrt_praefix_bereits_bei_ausstehendem_beleg(
    prefix_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys = prefix_api
    token = keys["first"]
    assert _change(client, token, 1, invoice_prefix="FG-RE").status_code == 200

    def unavailable(*_args):
        raise ArchiveError("Synthetic archive outage")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.archive.LocalArchive.store", unavailable)
        pending = _issue(client, token, invoice, "ausstehend")
    assert pending.status_code == 202, pending.text
    assert pending.json()["status"] == "archive_pending"
    assert pending.json()["number"] == "FG-RE-2026-000001"
    assert _profile(client, token)["invoice_prefix_locked"] is True
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: date(2027, 1, 1))
    _locked(_change(client, token, 2, invoice_prefix="NEU"))
    assert _profile(client, keys["second"])["invoice_prefix_locked"] is False

    monkeypatch.setattr("invoices.jobs.time", lambda: 5_000_000_000)
    recovered = _issue(client, token, invoice, "ausstehend")
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["id"] == pending.json()["id"]
    assert recovered.json()["number"] == pending.json()["number"]
    assert recovered.json()["sha256"] == pending.json()["sha256"]
    assert _profile(client, token)["invoice_prefix_locked"] is True
    _assert_original(client, token, recovered.json())


def test_fehlgeschlagene_pruefung_sperrt_praefix_nicht(
    prefix_api, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys = prefix_api
    token = keys["first"]

    def reject(_pdf: bytes) -> None:
        raise ValueError("Synthetic validation failure")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.documents.validation.check_pdfa", reject)
        failed = _issue(client, token, invoice, "fehlversuch")
    assert failed.status_code == 422, failed.text
    assert _profile(client, token)["invoice_prefix_locked"] is False
    changed = _change(client, token, 1, invoice_prefix="FG-RE")
    assert changed.status_code == 200, changed.text
    issued = _issue(client, token, invoice, "fehlversuch")
    assert issued.status_code == 200, issued.text
    assert issued.json()["number"] == "FG-RE-2026-000001"


def test_gleichzeitige_praefixaenderung_und_erstvergabe_sind_konsistent(
    prefix_api, invoice
) -> None:
    client, keys = prefix_api
    token = keys["first"]
    barrier = Barrier(2)

    def issue():
        barrier.wait(timeout=10)
        return _issue(client, token, invoice, "parallel")

    def change():
        barrier.wait(timeout=10)
        return _change(client, token, 1, invoice_prefix="FG-RE")

    with ThreadPoolExecutor(max_workers=2) as pool:
        issuing = pool.submit(issue)
        changing = pool.submit(change)
        issued, changed = issuing.result(), changing.result()
    assert changed.status_code in (200, 409), changed.text
    assert issued.status_code in (200, 409), issued.text
    if issued.status_code == 409:
        assert changed.status_code == 200, changed.text
        issued = _issue(client, token, invoice, "parallel")
    assert issued.status_code == 200, issued.text
    profile = _profile(client, token)
    expected = "FG-RE" if changed.status_code == 200 else "RE"
    if changed.status_code == 409:
        _locked(changed)
    assert profile["profile"]["invoice_prefix"] == expected
    assert profile["invoice_prefix_locked"] is True
    assert issued.json()["number"] == f"{expected}-2026-000001"
    _assert_original(client, token, issued.json())


@pytest.mark.parametrize("prefix", [None, "A-2026-X1234"])
def test_standard_und_maximales_praefix_werden_vollstaendig_verwendet(
    prefix_api, invoice, prefix: str | None
) -> None:
    client, keys = prefix_api
    token = keys["first"]
    if prefix is not None:
        changed = _change(client, token, 1, invoice_prefix=prefix)
        assert changed.status_code == 200, changed.text
    issued = _issue(client, token, invoice, "grenzwert")
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert record["number"] == f"{prefix or 'RE'}-2026-000001"
    _assert_original(client, token, record)
    _assert_export(client, token, "2026", [record])
    profile = _profile(client, token)
    assert profile["invoice_prefix_locked"] is True
    _locked(_change(client, token, profile["version"], invoice_prefix="NEU"))


def test_profil_und_sperre_stammen_aus_demselben_stand(ui, invoice, monkeypatch):
    from invoices.persistence import get_issuer

    from .ui_client import proxy

    client, keys = ui
    first = keys["first"]
    previous = []

    def capture(session, issuer_id):
        snapshot = get_issuer(session, issuer_id)
        previous.append(snapshot)
        return snapshot

    with monkeypatch.context() as context:
        context.setattr("invoices.api.get_issuer", capture)
        assert _profile(client, first)["version"] == 1
    assert _change(client, first, 1, invoice_prefix="NEU", name="Neu GmbH").status_code == 200
    assert _issue(client, first, invoice, "first-number").status_code == 200

    # Authentication finished just before the concurrent change and allocation.
    def stale(session, issuer_id):
        assert issuer_id == previous[0].issuer_id
        return previous[0]

    monkeypatch.setattr("invoices.api.get_issuer", stale)
    monkeypatch.setattr("invoices.ui.get_issuer", stale)
    result = _profile(client, first)
    assert (
        result["version"],
        result["profile"]["invoice_prefix"],
        result["invoice_prefix_locked"],
    ) == (2, "NEU", True)
    page = client.get("/ui/issuer", headers=proxy("owner-a"))
    assert 'value="NEU"' in page.text and 'value="Neu GmbH"' in page.text
    assert '<span id="issuer-version">2</span>' in page.text
    assert 'id="issuer-prefix-lock" class="field-help" hidden' not in page.text
