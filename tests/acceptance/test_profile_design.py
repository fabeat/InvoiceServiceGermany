"""Exercise versioned invoice design defaults through the public HTTP API."""

import json
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from pypdf.generic import ContentStream
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer


@pytest.fixture
def design_api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    # The local hybrid checks still run without an installed veraPDF executable.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        tokens = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
            "reader": issue_key(session, first.issuer_id, ("issuer:read",)),
        }
    with TestClient(create_app(engine, archive_root=tmp_path)) as client:
        yield client, tokens


@pytest.fixture
def design_invoice(examples: Path) -> dict[str, Any]:
    payload = json.loads((examples / "invoice.json").read_text())
    # The example selects a template explicitly. Omit it to exercise the profile.
    del payload["template"]
    return payload


def _auth(token: str, **headers: str) -> dict[str, str]:
    return {"X-API-Key": token, **headers}


def _change(client: TestClient, token: str, version: int, **changes: Any):
    return client.patch(
        "/v1/issuer", json=changes, headers=_auth(token, **{"X-Issuer-Version": str(version)})
    )


def _profile(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get("/v1/issuer", headers=_auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def _preview(client: TestClient, token: str, payload: dict[str, Any]):
    response = client.post("/v1/invoices/preview", json=payload, headers=_auth(token))
    assert response.status_code == 200, response.text[:200] if response.status_code != 200 else ""
    return response


def _colors(pdf: bytes) -> set[tuple[int, ...]]:
    reader = PdfReader(BytesIO(pdf))
    return {
        tuple(round(float(component) * 255) for component in operands)
        for page in reader.pages
        for operands, operator in ContentStream(page.get_contents(), reader).operations
        if operator in (b"scn", b"SCN") and len(operands) == 3
    }


def _issue(client: TestClient, token: str, payload: dict[str, Any], key: str, **headers: str):
    return client.post(
        "/v1/invoices",
        json=payload,
        headers=_auth(token, **{"Idempotency-Key": key, **headers}),
    )


def test_vorgabe_ist_versioniert_ersetzbar_zuruecksetzbar_und_ausstellergebunden(
    design_api,
) -> None:
    client, tokens = design_api
    first, second = tokens["first"], tokens["second"]
    initial = _profile(client, first)
    other = _profile(client, second)
    assert initial["version"] == 1
    assert initial["profile"].get("default_template") is None
    assert other["profile"].get("default_template") is None

    selected = {"id": "modern", "accent": "#a1B2c3"}
    assert _change(client, tokens["reader"], 1, default_template=selected).status_code == 403
    response = _change(client, first, 1, default_template=selected)
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2
    assert response.json()["profile"]["default_template"]["id"] == "modern"
    assert response.json()["profile"]["default_template"]["accent"].lower() == "#a1b2c3"
    assert _profile(client, first) == response.json()

    renamed = _change(client, first, 2, name="Neue Kanzlei")
    assert renamed.status_code == 200, renamed.text
    assert (
        renamed.json()["profile"]["default_template"]
        == response.json()["profile"]["default_template"]
    )
    replaced = _change(client, first, 3, default_template={"id": "minimal"})
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["profile"]["default_template"]["id"] == "minimal"
    assert replaced.json()["profile"]["default_template"].get("accent") is None
    stale = _change(client, first, 3, default_template=None)
    assert stale.status_code == 409 and stale.json()["code"] == "issuer_changed"
    reset = _change(client, first, 4, default_template=None)
    assert reset.status_code == 200, reset.text
    assert reset.json()["version"] == 5
    assert reset.json()["profile"].get("default_template") is None
    assert reset.json()["profile"]["name"] == "Neue Kanzlei"
    assert _profile(client, second) == other


@pytest.mark.parametrize(
    "accent", ["#123", "#12345678", "#12GG56", "red", '#read("/etc/passwd")', "../palette.typ"]
)
def test_ungueltige_akzente_aendern_weder_profil_noch_auftrag(
    design_api, design_invoice, accent
) -> None:
    client, tokens = design_api
    before = _profile(client, tokens["first"])
    design = {"id": "modern", "accent": accent}
    invalid_profile = _change(client, tokens["first"], 1, default_template=design)
    assert invalid_profile.status_code == 422
    invalid_invoice = client.post(
        "/v1/invoices/preview",
        json=design_invoice | {"template": design},
        headers=_auth(tokens["first"]),
    )
    assert invalid_invoice.status_code == 422
    assert _profile(client, tokens["first"]) == before


@pytest.mark.parametrize(
    ("accent", "color"),
    [
        ("teal", (23, 104, 94)),
        ("navy", (32, 60, 104)),
        ("berry", (134, 40, 82)),
        ("#a1B2c3", (161, 178, 195)),
        ("#D45E6F", (212, 94, 111)),
    ],
)
def test_profilakzent_und_auftragsauswahl_erscheinen_in_vorschau_und_original(
    design_api, design_invoice, accent: str, color: tuple[int, int, int]
) -> None:
    client, tokens = design_api
    first, second = tokens["first"], tokens["second"]
    default = {"id": "modern", "accent": accent}
    response = _change(client, first, 1, default_template=default)
    assert response.status_code == 200, response.text

    preview = _preview(client, first, design_invoice)
    assert color in _colors(preview.content)
    # An explicit template replaces the entire default, including its accent.
    explicit = design_invoice | {"template": {"id": "modern"}}
    without_accent = _preview(client, first, explicit)
    default_modern = _preview(client, second, design_invoice | {"template": {"id": "modern"}})
    assert _colors(without_accent.content) == _colors(default_modern.content)
    assert color not in _colors(without_accent.content)
    classic = _preview(client, first, design_invoice | {"template": {"id": "classic"}})
    other = _preview(client, second, design_invoice)
    assert _colors(classic.content) == _colors(other.content)
    if accent.startswith("#"):
        assert color not in _colors(classic.content)

    issued = _issue(
        client,
        first,
        design_invoice,
        "profil",
        **{"X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"]},
    )
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert "modern-1:" in record["rules"]
    pdf = client.get(f"/v1/invoices/{record['id']}/pdf", headers=_auth(first))
    assert pdf.status_code == 200 and color in _colors(pdf.content)

    explicit_preview = _preview(client, first, design_invoice | {"template": {"id": "classic"}})
    explicit_issue = _issue(
        client,
        first,
        design_invoice | {"template": {"id": "classic"}},
        "classic",
        **{"X-Preview-Fingerprint": explicit_preview.headers["x-preview-fingerprint"]},
    )
    assert explicit_issue.status_code == 200, explicit_issue.text
    explicit_record = explicit_issue.json()
    assert "classic-1:" in explicit_record["rules"]
    explicit_pdf = client.get(f"/v1/invoices/{explicit_record['id']}/pdf", headers=_auth(first))
    assert explicit_pdf.status_code == 200
    assert _colors(explicit_pdf.content) == _colors(classic.content)


def test_profilwechsel_bindet_freigabe_und_erhaelt_original_retry_und_storno(
    design_api, design_invoice, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, tokens = design_api
    first, second = tokens["first"], tokens["second"]
    initial = _change(client, first, 1, default_template={"id": "modern", "accent": "#a1B2c3"})
    assert initial.status_code == 200, initial.text
    preview = _preview(client, first, design_invoice)
    digest = preview.headers["x-preview-fingerprint"]
    issued = _issue(client, first, design_invoice, "original", **{"X-Preview-Fingerprint": digest})
    assert issued.status_code == 200, issued.text
    original = issued.json()
    path = f"/v1/invoices/{original['id']}"
    old_pdf = client.get(path + "/pdf", headers=_auth(first))
    old_xml = client.get(path + "/xml", headers=_auth(first))
    assert old_pdf.status_code == old_xml.status_code == 200
    assert (161, 178, 195) in _colors(old_pdf.content)

    changed = _change(client, first, 2, default_template={"id": "plain", "accent": "berry"})
    assert changed.status_code == 200, changed.text
    fresh = _preview(client, first, design_invoice)
    assert fresh.headers["x-preview-fingerprint"] != digest
    assert (134, 40, 82) in _colors(fresh.content)
    stale = _issue(client, first, design_invoice, "neu", **{"X-Preview-Fingerprint": digest})
    assert stale.status_code == 409
    with monkeypatch.context() as patch:
        patch.setattr(
            "invoices.ledger.validated_pdf", Mock(side_effect=AssertionError("Unexpected render"))
        )
        retry = _issue(
            client, first, design_invoice, "original", **{"X-Preview-Fingerprint": digest}
        )
        assert retry.status_code == 200, retry.text
        assert retry.json() == original
    assert client.get(path + "/pdf", headers=_auth(first)).content == old_pdf.content
    assert client.get(path + "/xml", headers=_auth(first)).content == old_xml.content

    # A cancellation follows the original's frozen template and issuer data.
    cancellation = client.post(
        path + "/cancellations",
        json={"reason": "Falscher Auftrag"},
        headers=_auth(first, **{"Idempotency-Key": "storno"}),
    )
    assert cancellation.status_code == 200, cancellation.text
    cancelled = cancellation.json()
    assert cancelled["original_id"] == original["id"]
    assert cancelled["gross_cents"] == -original["gross_cents"]
    cancelled_pdf = client.get(f"/v1/invoices/{cancelled['id']}/pdf", headers=_auth(first))
    assert cancelled_pdf.status_code == 200
    assert (161, 178, 195) in _colors(cancelled_pdf.content)
    assert (134, 40, 82) not in _colors(cancelled_pdf.content)
    assert client.get(path + "/pdf", headers=_auth(first)).content == old_pdf.content
    assert client.get(path + "/pdf", headers=_auth(second)).status_code == 404

    # The same idempotency key is independent in another account.
    other = _issue(client, second, design_invoice, "original")
    assert other.status_code == 200, other.text
    assert other.json()["id"] != original["id"]
    assert "classic-1:" in other.json()["rules"]


def test_idempotenz_unterscheidet_fehlende_vorgabe_und_explizites_classic(
    design_api, design_invoice
) -> None:
    client, tokens = design_api
    first = tokens["first"]
    changed = _change(client, first, 1, default_template={"id": "modern", "accent": "berry"})
    assert changed.status_code == 200, changed.text
    original = _issue(client, first, design_invoice, "auswahl")
    assert original.status_code == 200, original.text
    assert "modern-1:" in original.json()["rules"]
    explicit = design_invoice | {"template": {"id": "classic"}}
    conflict = _issue(client, first, explicit, "auswahl")
    assert conflict.status_code == 409, conflict.text
    retry = _issue(client, first, design_invoice, "auswahl")
    assert retry.status_code == 200 and retry.json() == original.json()


def test_auftragsakzent_ersetzt_profil_und_null_stellt_classic_wieder_her(
    design_api, design_invoice
) -> None:
    client, tokens = design_api
    first, second = tokens["first"], tokens["second"]
    selected = _change(client, first, 1, default_template={"id": "modern", "accent": "berry"})
    assert selected.status_code == 200, selected.text
    explicit = design_invoice | {"template": {"id": "modern", "accent": "#D45E6F"}}
    preview = _preview(client, first, explicit)
    colors = _colors(preview.content)
    assert (212, 94, 111) in colors
    assert (134, 40, 82) not in colors
    issued = _issue(
        client,
        first,
        explicit,
        "abweichend",
        **{"X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"]},
    )
    assert issued.status_code == 200, issued.text
    pdf = client.get(f"/v1/invoices/{issued.json()['id']}/pdf", headers=_auth(first))
    assert pdf.status_code == 200
    assert (212, 94, 111) in _colors(pdf.content)
    assert (134, 40, 82) not in _colors(pdf.content)

    reset = _change(client, first, 2, default_template=None)
    assert reset.status_code == 200, reset.text
    restored = _preview(client, first, design_invoice)
    baseline = _preview(client, second, design_invoice)
    assert _colors(restored.content) == _colors(baseline.content)
    restored_issue = _issue(client, first, design_invoice, "zurueckgesetzt")
    assert restored_issue.status_code == 200, restored_issue.text
    assert "classic-1:" in restored_issue.json()["rules"]
