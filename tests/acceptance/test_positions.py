"""Prüft die Erfassung und Anzeige von Rechnungspositionen."""

from uuid import uuid4

import pytest

from .ui_client import post_headers, proxy


def test_positionsformular_bietet_bezeichnung_und_optionale_beschreibung(ui):
    client, _ = ui
    headers = proxy()
    response = client.get("/ui/new", headers=headers)
    assert response.status_code == 200
    assert 'Bezeichnung<input data-line="description" required' in response.text
    assert '<label for="line-details">Beschreibung ' in response.text
    assert '<textarea id="line-details" data-line="details" rows="2" placeholder=' in response.text
    assert "Bis zu 500 Zeichen und 8 Zeilen." in response.text


@pytest.mark.parametrize(
    ("quantity", "label", "net"), [("0.5", "Tage", "400,00"), ("1.0", "Tag", "800,00")]
)
def test_tagessatz_bleibt_im_entwurf_und_in_den_details(ui, invoice, quantity, label, net):
    client, keys = ui
    headers = {"X-API-Key": keys["first"]}
    invoice["lines"][0].update(unit="DAY", quantity=quantity, unit_net_cents=80000)
    preview = client.post("/v1/invoices/preview?persist=true", headers=headers, json=invoice)
    assert preview.status_code == 200
    path = "/v1/drafts/" + preview.headers["X-Draft-Id"]
    saved = client.get(path, headers=headers).json()["invoice"]
    assert saved["lines"] == invoice["lines"]
    issued = client.post(
        "/ui/issue",
        headers={
            **post_headers(client),
            "X-Preview-Fingerprint": preview.headers["X-Preview-Fingerprint"],
            "X-Draft-Id": preview.headers["X-Draft-Id"],
            "X-Draft-Version": preview.headers["X-Draft-Version"],
            "Idempotency-Key": str(uuid4()),
            "X-Confirm": "issue",
        },
        json=saved,
    )
    assert issued.status_code == 200, issued.text
    assert client.get(path, headers=headers).status_code == 404
    detail = client.get(f"/ui/invoices/{issued.json()['id']}", headers=proxy())
    assert detail.status_code == 200
    assert f'<td data-label="Einheit">{label}</td>' in detail.text
    assert f'data-label="Netto">{net}' in detail.text


def test_mehrzeilige_beschreibung_erscheint_geschuetzt_in_details(ui, invoice):
    client, _ = ui
    headers = proxy()
    authorized = post_headers(client)
    invoice["lines"][0]["details"] = "Analyse & Prüfung\n<Entwurf>"
    preview = client.post("/ui/preview", headers=authorized, json=invoice)
    assert preview.status_code == 200
    issued = client.post(
        "/ui/issue",
        headers={
            **authorized,
            "X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"],
            "Idempotency-Key": str(uuid4()),
            "X-Confirm": "issue",
        },
        json=invoice,
    )
    assert issued.status_code == 200, issued.text
    detail = client.get(f"/ui/invoices/{issued.json()['id']}", headers=headers)
    assert detail.status_code == 200
    assert 'class="position-details">Analyse &amp; Prüfung\n&lt;Entwurf&gt;</div>' in detail.text
    assert "<Entwurf>" not in detail.text


@pytest.mark.parametrize(
    "details", ["x" * 501, "x" * 500 + " ", "\n".join(["Zeile"] * 9), "A\tB", "A\t"]
)
def test_ungueltige_positionsbeschreibung_wird_abgelehnt(ui, invoice, details):
    client, _ = ui
    authorized = post_headers(client)
    invoice["lines"][0]["details"] = details
    response = client.post(
        "/ui/preview",
        headers=authorized,
        json=invoice,
    )
    assert response.status_code == 422
    assert response.json()["field"] == "body.lines.0.details"
