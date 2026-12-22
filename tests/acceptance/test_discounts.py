"""Verify discounted lines through approval, archive, accounting and cancellation."""

import json
from io import BytesIO
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest

from invoices.archive import LocalArchive
from invoices.audit import audit_local
from invoices.export_check import check_export

from .test_accounting import accounting_api as accounting_api
from .test_accounting import assert_originals, auth, download, unpack


def test_positionsrabatt_bleibt_im_entwurf_original_export_und_storno(
    accounting_api, examples, engine
):
    client, keys, root = accounting_api
    token = keys["first"]
    data = json.loads((examples / "discounts.json").read_bytes())
    preview = client.post("/v1/invoices/preview?persist=true", headers=auth(token), json=data)
    assert preview.status_code == 200
    draft = "/v1/drafts/" + preview.headers["X-Draft-Id"]
    saved = client.get(draft, headers=auth(token)).json()["invoice"]
    assert saved["lines"] == data["lines"]
    headers = auth(token, "rabatt") | {
        "X-Preview-Fingerprint": preview.headers["X-Preview-Fingerprint"],
        "X-Draft-Id": preview.headers["X-Draft-Id"],
        "X-Draft-Version": preview.headers["X-Draft-Version"],
    }
    data["lines"][0]["discount_percent"] = "12.51"
    changed = client.post("/v1/invoices", headers=headers, json=data)
    assert changed.status_code == 409
    assert client.get("/v1/invoices", headers=auth(token)).json()["items"] == []
    issued = client.post("/v1/invoices", headers=headers, json=saved)
    assert issued.status_code == 200, issued.text
    original = issued.json()
    assert client.get(draft, headers=auth(token)).status_code == 404
    assert client.post("/v1/invoices", headers=headers, json=saved).json() == original
    credit = client.post(
        f"/v1/invoices/{original['id']}/cancellations",
        headers=auth(token, "storno"),
        json={"reason": "Synthetische Korrektur"},
    )
    assert credit.status_code == 200, credit.text
    for sign, record in ((1, original), (-1, credit.json())):
        assert [record[key] for key in ("net_cents", "tax_cents", "gross_cents")] == [
            sign * 62500,
            sign * 11875,
            sign * 74375,
        ]
        xml = client.get(f"/v1/invoices/{record['id']}/xml", headers=auth(token))
        document = ET.fromstring(xml.content)
        assert [
            (node.get("unitCode"), node.text) for node in document.findall(".//{*}BilledQuantity")
        ] == [("MON", "3"), ("LS", "2")]
        allowances = document.findall(".//{*}SpecifiedTradeAllowanceCharge")
        assert len(allowances) == 1
        assert allowances[0].findtext("{*}ActualAmount") == "75.00"
    response = download(client, token, "2026-04", True)
    summary, rows, files = unpack(response, keys["issuer_id"], "2026-04", True)
    assert summary["gross_cents"] == 0
    assert [row[8] for row in rows] == ["625,00", "-625,00"]
    check_export(BytesIO(response.content), "2026-04", True)
    assert_originals(client, token, (original, credit.json()), files, True)
    report = audit_local(engine, LocalArchive(root), UUID(keys["issuer_id"]))
    assert report.checked == 2 and not report.findings and not report.unexpected_files


@pytest.mark.parametrize("percent", ["0.01", "99.99"])
def test_weggerundeter_rabatt_oder_restbetrag_verhindert_nummernvergabe(
    accounting_api, invoice, percent
):
    client, keys, _ = accounting_api
    token = keys["first"]
    invoice["lines"][0].update(quantity="1", unit_net_cents=2, discount_percent=percent)
    for path in ("/v1/invoices/preview", "/v1/invoices"):
        response = client.post(path, headers=auth(token, "cent"), json=invoice)
        assert response.status_code == 422
        assert response.json()["field"] == "body.lines.0.discount_percent"
        assert response.json()["code"] == "invalid_lines"
    assert client.get("/v1/invoices", headers=auth(token)).json()["items"] == []
