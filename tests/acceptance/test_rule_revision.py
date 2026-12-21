"""Verify tax-rule revisions at the public approval boundary."""

from unittest.mock import Mock

import pytest

from invoices import ledger
from invoices.domain import calculation


def test_steuerrevision_bricht_alte_freigabe_und_erhaelt_ausgestellte_originale(
    ui, invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, tokens = ui
    auth = {"X-API-Key": tokens["first"]}
    assert calculation.TAX_RULE_REVISION == "de-3"
    monkeypatch.setattr(calculation, "TAX_RULE_REVISION", "de-2")
    preview = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert preview.status_code == 200
    old_digest = preview.headers["x-preview-fingerprint"]
    headers = auth | {"Idempotency-Key": "alt", "X-Preview-Fingerprint": old_digest}
    issued = client.post("/v1/invoices", json=invoice, headers=headers)
    assert issued.status_code == 200, issued.text
    original = issued.json()
    assert "tax de-2" in original["rules"]
    path = f"/v1/invoices/{original['id']}/pdf"
    pdf = client.get(path, headers=auth)
    assert pdf.status_code == 200

    monkeypatch.setattr(calculation, "TAX_RULE_REVISION", "de-3")
    with monkeypatch.context() as patch:
        patch.setattr(
            ledger, "validated_pdf", Mock(side_effect=AssertionError("Unexpected render"))
        )
        repeated = client.post("/v1/invoices", json=invoice, headers=headers)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json() == original
        assert client.get(path, headers=auth).content == pdf.content

    stale = client.post("/v1/invoices", json=invoice, headers=headers | {"Idempotency-Key": "neu"})
    assert stale.status_code == 409
    stale_preview = client.post(
        "/v1/invoices/preview", json=invoice, headers=auth | {"X-Preview-Fingerprint": old_digest}
    )
    assert stale_preview.status_code == 409 and stale_preview.json()["code"] == "preview_changed"
    fresh = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert fresh.status_code == 200
    new_digest = fresh.headers["x-preview-fingerprint"]
    assert new_digest != old_digest
    confirmed = client.post(
        "/v1/invoices",
        json=invoice,
        headers=auth | {"Idempotency-Key": "neu", "X-Preview-Fingerprint": new_digest},
    )
    assert confirmed.status_code == 200, confirmed.text
    updated = confirmed.json()
    assert "tax de-3" in updated["rules"]
    assert all(
        updated[field] == original[field] for field in ("net_cents", "tax_cents", "gross_cents")
    )
