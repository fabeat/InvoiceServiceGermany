"""Check issuer boundaries and frozen originals through the public HTTP API."""

import csv
import json
import logging
from datetime import datetime
from hashlib import sha256
from io import BytesIO, StringIO
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader


def _headers(token: str, key: str | None = None) -> dict[str, str]:
    headers = {"X-API-Key": token}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _issue(client: TestClient, token: str, key: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/v1/invoices", headers=_headers(token, key), json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _cancel(client: TestClient, token: str, invoice_id: str) -> dict[str, Any]:
    response = client.post(
        f"/v1/invoices/{invoice_id}/cancellations",
        headers=_headers(token, "storno"),
        json={"reason": "Synthetische Korrektur"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _original(client: TestClient, token: str, record: dict[str, Any]) -> tuple[bytes, bytes]:
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=_headers(token))
    xml = client.get(path + "/xml", headers=_headers(token))
    assert pdf.status_code == xml.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert dict(PdfReader(BytesIO(pdf.content)).attachments) == {"factur-x.xml": [xml.content]}
    assert ET.fromstring(xml.content).findtext(".//{*}ExchangedDocument/{*}ID") == record["number"]
    return pdf.content, xml.content


def _missing(response: Any) -> None:
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "invoice_missing"
    assert response.headers["cache-control"] == "no-store"


def _export(
    client: TestClient, token: str, period: str
) -> tuple[dict[str, Any], list[list[str]], dict[str, bytes]]:
    response = client.get(
        "/v1/exports/accounting",
        headers=_headers(token),
        params={"period": period, "include_xml": "true"},
    )
    assert response.status_code == 200, response.text
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files.pop("manifest.json"))
    assert manifest["files"] == {name: sha256(data).hexdigest() for name, data in files.items()}
    rows = list(
        csv.reader(StringIO(files["Rechnungsuebersicht.csv"].decode("utf-8-sig")), delimiter=";")
    )
    return manifest, rows[1:], files


def test_fremde_bezuege_und_versand_aendern_weder_belege_noch_exportverlauf(
    ui, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue_date = datetime.now(ZoneInfo("Europe/Berlin")).date()
    monkeypatch.setattr("invoices.routes.berlin_today", lambda: issue_date)
    client, keys = ui
    first, second = keys["first"], keys["second"]
    payload_a = invoice | {"external_reference": "Nur-A"}
    payload_b = invoice | {"external_reference": "Nur-B"}
    a = _issue(client, first, "original", payload_a)
    b = _issue(client, second, "original", payload_b)
    originals = {
        a["id"]: _original(client, first, a),
        b["id"]: _original(client, second, b),
    }
    # Both targets are eligible for replacement by their own issuer.
    ca = _cancel(client, first, a["id"])
    cb = _cancel(client, second, b["id"])
    for token, own, foreign, payload in ((first, a, b, payload_a), (second, b, a, payload_b)):
        foreign_path = f"/v1/invoices/{foreign['id']}"
        _missing(
            client.post(
                "/v1/invoices",
                headers=_headers(token, "ersatz"),
                json=payload | {"replaces_invoice_id": foreign["id"]},
            )
        )
        _missing(
            client.post(
                foreign_path + "/cancellations",
                headers=_headers(token, "fremd-storno"),
                json={"reason": "Fremder Bezug"},
            )
        )
        _missing(
            client.post(
                foreign_path + "/deliveries",
                headers=_headers(token, "versand"),
                json={"recipient": "fremd@example.org"},
            )
        )
        _missing(client.get(foreign_path + "/deliveries", headers=_headers(token)))
        assert (
            client.get(f"/v1/invoices/{own['id']}/deliveries", headers=_headers(token)).json() == []
        )
        assert _original(client, token, own) == originals[own["id"]]

    ra = _issue(client, first, "ersatz", payload_a | {"replaces_invoice_id": a["id"]})
    rb = _issue(client, second, "ersatz", payload_b | {"replaces_invoice_id": b["id"]})
    assert ra["replaces_invoice_id"] == a["id"]
    assert rb["replaces_invoice_id"] == b["id"]
    assert a["issue_date"][:7] == b["issue_date"][:7]
    period = a["issue_date"][:7]
    manifests = []
    for token, own, credit, replacement, reference in (
        (first, a, ca, ra, "Nur-A"),
        (second, b, cb, rb, "Nur-B"),
    ):
        manifest, rows, files = _export(client, token, period)
        manifests.append(manifest)
        assert [row[0] for row in rows] == [own["number"], credit["number"], replacement["number"]]
        assert {row[6] for row in rows} == {reference}
        expected = {"Rechnungsuebersicht.csv"}
        for record in (own, credit, replacement):
            pdf, xml = _original(client, token, record)
            if record["id"] == own["id"]:
                assert (pdf, xml) == originals[own["id"]]
            pdf_name = f"Rechnungen/{record['number']}.pdf"
            xml_name = f"XML/{record['number']}.xml"
            assert files[pdf_name] == pdf
            assert files[xml_name] == xml
            expected.update((pdf_name, xml_name))
        assert set(files) == expected
        history = client.get("/v1/exports/accounting/history", headers=_headers(token))
        assert history.status_code == 200
        assert len(history.json()["items"]) == 1
        assert history.json()["items"][0]["count"] == 3
    assert manifests[0]["issuer_id"] != manifests[1]["issuer_id"]


def test_profilwechsel_storno_und_ersatz_bewahren_beleginhalte(ui, invoice) -> None:
    client, keys = ui
    token = keys["first"]
    auth = _headers(token)
    original_profile = client.get("/v1/issuer", headers=auth).json()
    other_profile = client.get("/v1/issuer", headers=_headers(keys["second"])).json()
    original = _issue(client, token, "original", invoice)
    before = _original(client, token, original)

    changed = client.patch(
        "/v1/issuer",
        headers=auth | {"X-Issuer-Version": str(original_profile["version"])},
        json={"name": "Neue Musterkanzlei", "street": "Neuer Musterweg 9"},
    )
    assert changed.status_code == 200, changed.text
    assert client.get("/v1/issuer", headers=_headers(keys["second"])).json() == other_profile
    credit = _cancel(client, token, original["id"])
    replacement = _issue(client, token, "ersatz", invoice | {"replaces_invoice_id": original["id"]})

    assert _original(client, token, original) == before
    detail = client.get(f"/v1/invoices/{original['id']}", headers=auth).json()
    assert detail == original | {"cancellation_id": credit["id"]}
    credit_bytes = _original(client, token, credit)
    replacement_bytes = _original(client, token, replacement)
    for record, (_, xml), seller, type_code in (
        (original, before, original_profile["profile"]["name"], "380"),
        (credit, credit_bytes, original_profile["profile"]["name"], "381"),
        (replacement, replacement_bytes, "Neue Musterkanzlei", "380"),
    ):
        root = ET.fromstring(xml)
        assert root.findtext(".//{*}SellerTradeParty/{*}Name") == seller
        assert root.findtext(".//{*}ExchangedDocument/{*}TypeCode") == type_code
        assert record["status"] == "issued"
    assert credit["original_id"] == replacement["replaces_invoice_id"] == original["id"]
    assert credit["net_cents"] == -original["net_cents"]
    assert credit["tax_cents"] == -original["tax_cents"]
    assert credit["gross_cents"] == -original["gross_cents"]
    assert (
        ET.fromstring(credit_bytes[1]).findtext(
            ".//{*}InvoiceReferencedDocument/{*}IssuerAssignedID"
        )
        == original["number"]
    )
    for document, contents in ((credit, credit_bytes), (replacement, replacement_bytes)):
        assert _original(client, token, document) == contents
    assert _original(client, token, original) == before


def test_fehler_und_protokolle_verraten_keine_synthetischen_belegdaten(
    ui, invoice, caplog: pytest.LogCaptureFixture
) -> None:
    client, keys = ui
    caplog.set_level(logging.DEBUG)
    marker = "VertraulicherPruefwert731"
    payload = invoice | {
        "customer": invoice["customer"] | {"name": marker},
        "lines": [invoice["lines"][0] | {"description": marker + " 🪼"}],
    }
    valid = payload | {"lines": [invoice["lines"][0] | {"description": marker}]}
    issued = _issue(client, keys["first"], "gueltig", valid)
    response = client.post("/v1/invoices", headers=_headers(keys["first"], "fehler"), json=payload)
    assert response.status_code == 422, response.text
    unauthorized = client.post("/v1/invoices/preview", headers=_headers(marker), json=payload)
    assert unauthorized.status_code == 401
    assert marker not in response.text
    assert marker not in unauthorized.text
    assert marker not in caplog.text
    assert all(token not in caplog.text for token in keys.values())
    listing = client.get("/v1/invoices", headers=_headers(keys["first"]))
    assert listing.json()["items"] == [issued]
