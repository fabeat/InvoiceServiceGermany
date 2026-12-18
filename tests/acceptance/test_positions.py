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
    assert '<textarea data-line="details" rows="2" placeholder=' in response.text
    assert "Bis zu 500 Zeichen und 8 Zeilen." in response.text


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
