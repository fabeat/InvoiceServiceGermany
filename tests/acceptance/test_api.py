"""Acceptance tests for the tenant-scoped, transient preview API."""

import json
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.documents import DocumentRenderError
from invoices.domain.calculation import InvalidLines
from invoices.persistence import Base, create_issuer


@pytest.fixture
def api(engine: Engine, examples: Path) -> Iterator[tuple[TestClient, dict[str, str]]]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        tokens = {
            "a": issue_key(session, first.issuer_id, SCOPES),
            "b": issue_key(session, second.issuer_id, SCOPES),
            "read": issue_key(session, first.issuer_id, ("issuer:read",)),
        }
    with TestClient(create_app(engine)) as client:
        yield client, tokens


@pytest.fixture
def invoice(examples: Path) -> dict[str, Any]:
    return json.loads((examples / "invoice.json").read_text())


def headers(token: str, **extra: str) -> dict[str, str]:
    return {"X-API-Key": token, **extra}


def png(width: int = 20, height: int = 10) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), "green").save(buffer, format="PNG")
    return buffer.getvalue()


def assert_problem(response, status: int, code: str) -> None:
    assert response.status_code == status
    problem = response.json()
    assert problem["code"] == code
    assert problem["message"]
    assert len(problem["request_id"]) == 32
    assert response.headers["cache-control"] == "no-store"


def test_ausstellergrenzen_rechte_und_logo(api, invoice) -> None:
    client, tokens = api
    assert_problem(client.get("/v1/issuer"), 401, "unauthorized")
    assert_problem(client.get("/v1/issuer", headers=headers("ungueltig")), 401, "unauthorized")
    assert_problem(
        client.post("/v1/invoices/preview", json=invoice, headers=headers(tokens["read"])),
        403,
        "forbidden",
    )
    assert_problem(
        client.patch(
            "/v1/issuer",
            json={"name": "Nicht erlaubt"},
            headers=headers(tokens["read"], **{"X-Issuer-Version": "1"}),
        ),
        403,
        "forbidden",
    )
    other = client.get("/v1/issuer", headers=headers(tokens["b"])).json()
    logo_headers = headers(tokens["a"], **{"X-Issuer-Version": "1", "Content-Type": "image/png"})
    uploaded = client.put("/v1/issuer/logo", content=png(), headers=logo_headers)
    assert uploaded.status_code == 200
    assert uploaded.json()["version"] == 2
    assert uploaded.json()["has_logo"] is True
    assert client.get("/v1/issuer", headers=headers(tokens["b"])).json() == other
    assert_problem(
        client.put("/v1/issuer/logo", content=png(), headers=logo_headers), 409, "issuer_changed"
    )
    updated = client.patch(
        "/v1/issuer",
        json={"name": "Neue Kanzlei"},
        headers=headers(tokens["a"], **{"X-Issuer-Version": "2"}),
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 3
    assert updated.json()["profile"]["name"] == "Neue Kanzlei"
    assert updated.json()["has_logo"] is True
    assert_problem(
        client.patch(
            "/v1/issuer",
            json={"name": "Veraltet"},
            headers=headers(tokens["a"], **{"X-Issuer-Version": "2"}),
        ),
        409,
        "issuer_changed",
    )
    assert client.get("/v1/issuer", headers=headers(tokens["b"])).json() == other


def test_vorschauen_sind_fluechtig_und_fingerabdruck_bindet_stand(api, invoice, engine) -> None:
    client, tokens = api
    auth = headers(tokens["a"])
    with engine.connect() as connection:
        before = {
            table.name: connection.scalar(select(func.count()).select_from(table))
            for table in Base.metadata.sorted_tables
        }
    responses = [client.post("/v1/invoices/preview", json=invoice, headers=auth) for _ in range(10)]
    digests = set()
    for response in responses:
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["cache-control"] == "no-store"
        digests.add(response.headers["x-preview-fingerprint"])
    assert len(digests) == 1
    digest = digests.pop()
    assert len(digest) == 64
    text = "\n".join(
        page.extract_text() for page in PdfReader(BytesIO(responses[-1].content)).pages
    )
    assert all(
        value in text
        for value in (
            "ENTWURF",
            "Rechnungsnummer · VORSCHAU",
            "3.200,00 €",
            "608,00 €",
            "3.808,00 €",
        )
    )
    with engine.connect() as connection:
        after = {
            table.name: connection.scalar(select(func.count()).select_from(table))
            for table in Base.metadata.sorted_tables
        }
    assert after == before
    accepted = headers(tokens["a"], **{"X-Preview-Fingerprint": digest})
    assert client.post("/v1/invoices/preview", json=invoice, headers=accepted).status_code == 200
    changed = invoice | {"external_reference": "Neue Referenz"}
    assert_problem(
        client.post("/v1/invoices/preview", json=changed, headers=accepted), 409, "preview_changed"
    )
    assert (
        client.patch(
            "/v1/issuer",
            json={"name": "Neue Kanzlei"},
            headers=headers(tokens["a"], **{"X-Issuer-Version": "1"}),
        ).status_code
        == 200
    )
    assert_problem(
        client.post("/v1/invoices/preview", json=invoice, headers=accepted), 409, "preview_changed"
    )
    assert (
        client.post("/v1/invoices/preview", json=invoice, headers=auth).headers[
            "x-preview-fingerprint"
        ]
        != digest
    )


def test_kleinunternehmer_und_steuerkategorie(api, invoice) -> None:
    client, tokens = api
    auth = headers(tokens["a"])
    assert (
        client.patch(
            "/v1/issuer",
            json={"tax_category": "small_business"},
            headers=headers(tokens["a"], **{"X-Issuer-Version": "1"}),
        ).status_code
        == 200
    )
    assert_problem(
        client.post("/v1/invoices/preview", json=invoice, headers=auth), 422, "invalid_lines"
    )
    invoice["lines"][0]["tax_category"] = "small_business"
    response = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert response.status_code == 200
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
    assert all(value in text for value in ("ENTWURF", "§ 19 UStG", "3.200,00 €", "0,00 €"))
    assert "608,00 €" not in text


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"tax_category": "small_business"}, "body.lines.1.tax_category"),
        ({"quantity": "0.0001", "unit_net_cents": 1}, "body.lines.1"),
    ],
)
def test_ungueltige_position_zeigt_sicheren_pfad(api, invoice, changes, field) -> None:
    client, tokens = api
    secret = "VERTRAULICHE-POSITION"
    invoice["lines"].append(invoice["lines"][0] | {"description": secret} | changes)
    response = client.post("/v1/invoices/preview", json=invoice, headers=headers(tokens["a"]))
    assert_problem(response, 422, "invalid_lines")
    assert response.json()["field"] == field
    assert secret not in response.text


def test_allgemeiner_positionsfehler_zeigt_keine_daten(api, invoice, monkeypatch) -> None:
    client, tokens = api

    def fail(*_):
        raise InvalidLines("VERTRAULICHE-DATEN")

    monkeypatch.setattr("invoices.service.calculate", fail)
    response = client.post("/v1/invoices/preview", json=invoice, headers=headers(tokens["a"]))
    assert_problem(response, 422, "invalid_lines")
    assert response.json()["field"] == "lines"
    assert "VERTRAULICHE-DATEN" not in response.text


def test_ungueltige_eingaben_geben_keine_vertraulichen_daten_zurueck(api, invoice) -> None:
    client, tokens = api
    auth = headers(tokens["a"])
    secret = "VERTRAULICHE-EINGABE"
    unknown = invoice | {secret: secret}
    response = client.post("/v1/invoices/preview", json=unknown, headers=auth)
    assert_problem(response, 422, "invalid_input")
    assert secret not in response.text
    invoice["lines"][0]["unit_net_cents"] = secret
    response = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert_problem(response, 422, "invalid_input")
    assert secret not in response.text
    response = client.post(
        "/v1/invoices/preview",
        content=b'{"secret":',
        headers=headers(tokens["a"], **{"Content-Type": "application/json"}),
    )
    assert_problem(response, 422, "invalid_input")
    assert "secret" not in response.text
    assert_problem(
        client.patch(
            "/v1/issuer", json={}, headers=headers(tokens["a"], **{"X-Issuer-Version": "1"})
        ),
        422,
        "empty_patch",
    )
    response = client.patch(
        "/v1/issuer",
        json={"iban": "DE00000000000000000000"},
        headers=headers(tokens["a"], **{"X-Issuer-Version": "1"}),
    )
    assert_problem(response, 422, "invalid_issuer")
    assert "DE00000000000000000000" not in response.text
    assert_problem(
        client.patch("/v1/issuer", json={"name": "Neue Kanzlei"}, headers=auth),
        422,
        "invalid_input",
    )


def test_logo_und_anfragegroesse_werden_geprueft(api) -> None:
    client, tokens = api
    auth = headers(tokens["a"], **{"X-Issuer-Version": "1", "Content-Type": "image/png"})
    for invalid in (b"vertraulicher Inhalt", png(1025, 1)):
        response = client.put("/v1/issuer/logo", content=invalid, headers=auth)
        assert_problem(response, 422, "invalid_logo")
        assert "vertraulicher Inhalt" not in response.text
    chunks = iter((b"x" * 131072, b"x" * 131073))
    assert_problem(client.put("/v1/issuer/logo", content=chunks, headers=auth), 413, "too_large")
    assert client.get("/v1/issuer", headers=headers(tokens["a"])).json()["version"] == 1


def test_rendererfehler_bleibt_lokal_und_verraet_keine_daten(api, invoice, monkeypatch) -> None:
    client, tokens = api

    def fail(_):
        raise DocumentRenderError("vertrauliche Rechnung")

    monkeypatch.setattr("invoices.routes.render_preview", fail)
    response = client.post("/v1/invoices/preview", json=invoice, headers=headers(tokens["a"]))
    assert_problem(response, 500, "preview_failed")
    assert "vertrauliche Rechnung" not in response.text
    assert client.get("/v1/issuer", headers=headers(tokens["a"])).json()["version"] == 1


def test_small_rate_checks_group_before_approval(api, invoice) -> None:
    client, tokens = api
    token = tokens["a"]
    line = invoice["lines"][0] | {"quantity": "1", "unit_net_cents": 245000, "tax_rate": "0.01"}
    invoice["lines"] = [line, line.copy()]
    preview = "/v1/invoices/preview"
    assert client.post(preview, json=invoice, headers=headers(token)).is_success
    invoice["lines"][1]["unit_net_cents"] = 255000
    for url in (preview, "/v1/invoices"):
        result = client.post(
            url, json=invoice, headers=headers(token, **{"Idempotency-Key": "low-rate"})
        )
        assert_problem(result, 422, "invalid_lines")
        assert result.json()["field"] == "body.lines.0.tax_rate"
        assert "BR-CO-17" in result.json()["message"]
    for row in invoice["lines"]:
        row["tax_rate"] = "0.50"
    assert client.post(preview, json=invoice, headers=headers(token)).is_success
