"""Exercise platform isolation and company operations through the public API."""

import json
from collections.abc import Iterator
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import PLATFORM_SCOPES, SCOPES, issue_key, issue_platform_key
from invoices.persistence import create_issuer
from invoices.persistence.platforms import create_platform
from invoices.platform_contracts import REGISTRATION_EXAMPLE


@pytest.fixture
def platform_api(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, examples: Path
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    monkeypatch.setenv("UI_ENABLED", "false")
    # Keep local document checks while excluding the optional veraPDF executable.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    with Session(engine) as session, session.begin():
        first = create_platform(session, "Erste Plattform")
        second = create_platform(session, "Zweite Plattform")
        issuer = create_issuer(
            session, Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        )
        keys = {
            "first": issue_platform_key(session, first, PLATFORM_SCOPES),
            "second": issue_platform_key(session, second, PLATFORM_SCOPES),
            "issuer": issue_key(session, issuer.issuer_id, SCOPES),
            **{scope: issue_platform_key(session, first, (scope,)) for scope in PLATFORM_SCOPES},
        }
    with TestClient(create_app(engine, archive_root=tmp_path / "archive")) as client:
        yield client, keys


@pytest.fixture
def platform_invoice(examples: Path) -> dict[str, Any]:
    return json.loads((examples / "invoice.json").read_text())


def auth(token: str, **headers: str) -> dict[str, str]:
    return {"X-API-Key": token, **headers}


def problem(response, status: int, code: str | None = None) -> None:
    assert response.status_code == status, response.text
    data = response.json()
    assert data["code"] and data["message"] and len(data["request_id"]) == 32
    if code is not None:
        assert data["code"] == code
    assert response.headers["cache-control"] == "no-store"


def register(client: TestClient, token: str, **changes: str) -> dict[str, Any]:
    response = client.post("/v1/issuers", headers=auth(token), json=REGISTRATION_EXAMPLE | changes)
    assert response.status_code == 201, response.text
    company = response.json()
    assert company["external_id"] == changes.get("external_id", REGISTRATION_EXAMPLE["external_id"])
    assert company["name"] == changes.get("name", REGISTRATION_EXAMPLE["name"])
    UUID(company["issuer_id"])
    assert response.headers["location"] == f"/v1/issuers/{company['external_id']}"
    assert response.headers["cache-control"] == "no-store"
    return company


def issue(
    client: TestClient, token: str, company: str, payload: dict[str, Any], key: str, **headers: str
):
    return client.post(
        f"/v1/issuers/{company}/invoices",
        json=payload,
        headers=auth(token, **{"Idempotency-Key": key, **headers}),
    )


def test_registrierung_rechte_und_plattformgebundene_kennungen(platform_api) -> None:
    client, keys = platform_api
    path = "/v1/issuers"
    problem(client.post(path, json=REGISTRATION_EXAMPLE), 401, "unauthorized")
    problem(client.get(path, headers=auth("ungueltig")), 401, "unauthorized")
    problem(
        client.post(path, headers=auth(keys["issuer"]), json=REGISTRATION_EXAMPLE), 403, "forbidden"
    )
    problem(
        client.post(path, headers=auth(keys["issuer:read"]), json=REGISTRATION_EXAMPLE),
        403,
        "forbidden",
    )
    problem(client.get(path, headers=auth(keys["issuer:create"])), 403, "forbidden")
    problem(client.get(path, headers=auth(keys["issuer"])), 403, "forbidden")
    assert client.get(path, headers=auth(keys["first"])).json() == []
    first = register(client, keys["issuer:create"])
    problem(
        client.post(
            path,
            headers=auth(keys["first"]),
            json=REGISTRATION_EXAMPLE | {"name": "Andere Kanzlei"},
        ),
        409,
    )
    second = register(client, keys["second"], name="Andere Plattformkanzlei")
    third = register(client, keys["first"], external_id="firm_456", name="Weitere Kanzlei")
    assert first["issuer_id"] != second["issuer_id"]
    assert third["issuer_id"] not in (first["issuer_id"], second["issuer_id"])
    assert {
        item["issuer_id"] for item in client.get(path, headers=auth(keys["issuer:read"])).json()
    } == {first["issuer_id"], third["issuer_id"]}
    assert client.get(path, headers=auth(keys["second"])).json() == [second]
    for token, company in ((keys["first"], first), (keys["second"], second)):
        response = client.get(f"{path}/{company['external_id']}", headers=auth(token))
        assert response.status_code == 200
        assert response.json()["profile"]["name"] == company["name"]
    # Internal IDs never serve as a platform's external company identifiers.
    for identifier in (first["issuer_id"], second["issuer_id"], "unbekannt"):
        problem(client.get(f"{path}/{identifier}", headers=auth(keys["first"])), 404)
    problem(client.get(f"{path}/firm_456", headers=auth(keys["second"])), 404)
    for invalid_id in ("", "Firma", "-firma", "a" * 65, "firma/andere", " firma"):
        problem(
            client.post(
                path,
                headers=auth(keys["first"]),
                json=REGISTRATION_EXAMPLE | {"external_id": invalid_id},
            ),
            422,
        )
    problem(
        client.post(
            path,
            headers=auth(keys["first"]),
            json=REGISTRATION_EXAMPLE | {"issuer_id": first["issuer_id"]},
        ),
        422,
    )
    assert len(client.get(path, headers=auth(keys["first"])).json()) == 2


def test_profil_logo_archiv_und_smtp_bleiben_im_unternehmenskonto(platform_api) -> None:
    client, keys = platform_api
    first = register(client, keys["first"])
    second = register(client, keys["second"], name="Andere Plattformkanzlei")
    assert first["external_id"] == second["external_id"]
    path = f"/v1/issuers/{first['external_id']}"
    other = client.get(path, headers=auth(keys["second"])).json()
    problem(
        client.patch(
            path,
            headers=auth(keys["issuer:read"], **{"X-Issuer-Version": "1"}),
            json={"name": "Verboten"},
        ),
        403,
        "forbidden",
    )
    changed = client.patch(
        path,
        headers=auth(keys["first"], **{"X-Issuer-Version": "1"}),
        json={"name": "Neue Kanzlei"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["profile"]["name"] == "Neue Kanzlei"
    problem(
        client.patch(
            path,
            headers=auth(keys["first"], **{"X-Issuer-Version": "1"}),
            json={"name": "Veraltet"},
        ),
        409,
        "issuer_changed",
    )
    assert client.get(path, headers=auth(keys["second"])).json() == other
    image = BytesIO()
    Image.new("RGB", (20, 10), "green").save(image, format="PNG")
    logo = client.put(
        path + "/logo",
        content=image.getvalue(),
        headers=auth(keys["first"], **{"X-Issuer-Version": "2", "Content-Type": "image/png"}),
    )
    assert logo.status_code == 200, logo.text
    assert logo.json()["has_logo"] is True
    assert client.get(path, headers=auth(keys["second"])).json() == other
    for suffix in ("/archive", "/smtp"):
        before = client.get(path + suffix, headers=auth(keys["second"]))
        assert before.status_code == 200
        current = client.get(path + suffix, headers=auth(keys["first"]))
        assert current.status_code == 200
        update = client.put(
            path + suffix,
            headers=auth(keys["first"]),
            json={"mode": "disabled", "version": current.json()["version"]},
        )
        assert update.status_code == 200, update.text
        assert client.get(path + suffix, headers=auth(keys["second"])).json() == before.json()
        problem(client.get(path + suffix, headers=auth(keys["issuer:create"])), 403, "forbidden")
    problem(client.get("/v1/issuers/unbekannt/archive", headers=auth(keys["first"])), 404)
    problem(client.get("/v1/issuer", headers=auth(keys["first"])), 403, "forbidden")
    problem(client.get(path, headers=auth(keys["issuer"])), 403, "forbidden")


def test_rechnungen_nummern_wiederholung_storno_und_dateien_sind_getrennt(
    platform_api, platform_invoice
) -> None:
    client, keys = platform_api
    first = register(client, keys["first"])
    second = register(client, keys["second"], name="Andere Plattformkanzlei")
    third = register(client, keys["first"], external_id="firm_456", name="Weitere Kanzlei")
    company = first["external_id"]
    base = f"/v1/issuers/{company}/invoices"
    assert client.get(base, headers=auth(keys["first"])).json()["items"] == []
    problem(client.get(base, headers=auth(keys["issuer"])), 403, "forbidden")
    problem(client.get("/v1/invoices", headers=auth(keys["first"])), 403, "forbidden")
    problem(
        client.post(base + "/preview", headers=auth(keys["invoice:read"]), json=platform_invoice),
        403,
    )
    preview = client.post(base + "/preview", headers=auth(keys["first"]), json=platform_invoice)
    assert preview.status_code == 200 and preview.headers["content-type"] == "application/pdf"
    assert "ENTWURF" in PdfReader(BytesIO(preview.content)).pages[0].extract_text()
    fingerprint = preview.headers["x-preview-fingerprint"]
    assert client.get(base, headers=auth(keys["first"])).json()["items"] == []
    issued = issue(
        client,
        keys["first"],
        company,
        platform_invoice,
        "auftrag",
        **{"X-Preview-Fingerprint": fingerprint},
    )
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert record["status"] == "issued"
    assert (record["net_cents"], record["tax_cents"], record["gross_cents"]) == (
        320000,
        60800,
        380800,
    )
    assert record["number"] == f"KM-{record['issue_date'][:4]}-000001"
    location = f"{base}/{record['id']}"
    assert issued.headers["location"] == location
    replay = issue(
        client,
        keys["first"],
        company,
        platform_invoice,
        "auftrag",
        **{"X-Preview-Fingerprint": fingerprint},
    )
    assert replay.status_code == 200 and replay.json() == record
    assert replay.headers["location"] == location
    changed = platform_invoice | {"external_reference": "andere-referenz"}
    problem(issue(client, keys["first"], company, changed, "auftrag"), 409)
    other_response = issue(
        client, keys["second"], second["external_id"], platform_invoice, "auftrag"
    )
    assert other_response.status_code == 200, other_response.text
    other = other_response.json()
    assert other["id"] != record["id"] and other["number"] == record["number"]
    third_response = issue(client, keys["first"], third["external_id"], platform_invoice, "auftrag")
    assert third_response.status_code == 200, third_response.text
    third_record = third_response.json()
    assert third_record["id"] != record["id"] and third_record["number"] == record["number"]
    third_base = f"/v1/issuers/{third['external_id']}/invoices"
    problem(client.get(f"{third_base}/{record['id']}", headers=auth(keys["first"])), 404)
    problem(client.get(f"{base}/{third_record['id']}", headers=auth(keys["first"])), 404)
    assert [
        item["id"] for item in client.get(third_base, headers=auth(keys["first"])).json()["items"]
    ] == [third_record["id"]]
    other_location = f"{base}/{other['id']}"
    for suffix in ("", "/pdf", "/xml", "/attachments/unbekannt", "/deliveries"):
        problem(client.get(location + suffix, headers=auth(keys["second"])), 404)
        problem(client.get(other_location + suffix, headers=auth(keys["first"])), 404)
    pdf = client.get(location + "/pdf", headers=auth(keys["first"]))
    xml = client.get(location + "/xml", headers=auth(keys["first"]))
    assert pdf.status_code == xml.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert PdfReader(BytesIO(pdf.content)).attachments["factur-x.xml"] == [xml.content]
    cancel_path = location + "/cancellations"
    cancel_headers = auth(keys["first"], **{"Idempotency-Key": "storno"})
    problem(
        client.post(
            cancel_path,
            headers=auth(keys["second"], **{"Idempotency-Key": "storno"}),
            json={"reason": "Auftrag aufgehoben"},
        ),
        404,
    )
    cancelled = client.post(
        cancel_path, headers=cancel_headers, json={"reason": "Auftrag aufgehoben"}
    )
    assert cancelled.status_code == 200, cancelled.text
    credit = cancelled.json()
    assert credit["original_id"] == record["id"] and credit["gross_cents"] == -380800
    assert credit["number"] == f"KM-{record['issue_date'][:4]}-000002"
    assert cancelled.headers["location"] == f"{base}/{credit['id']}"
    replacement = platform_invoice | {"replaces_invoice_id": record["id"]}
    problem(issue(client, keys["first"], third["external_id"], replacement, "fremder-ersatz"), 404)
    problem(
        issue(client, keys["second"], second["external_id"], replacement, "fremder-ersatz"), 404
    )
    replay = client.post(cancel_path, headers=cancel_headers, json={"reason": "Auftrag aufgehoben"})
    assert replay.status_code == 200 and replay.json() == credit
    problem(
        client.post(
            cancel_path,
            headers=auth(keys["first"], **{"Idempotency-Key": "doppelt"}),
            json={"reason": "Auftrag aufgehoben"},
        ),
        409,
    )
    assert client.get(location + "/pdf", headers=auth(keys["first"])).content == pdf.content
    assert {
        item["id"] for item in client.get(base, headers=auth(keys["first"])).json()["items"]
    } == {record["id"], credit["id"]}
    assert [
        item["id"] for item in client.get(base, headers=auth(keys["second"])).json()["items"]
    ] == [other["id"]]
    next_other = issue(client, keys["second"], company, platform_invoice, "weiter")
    assert next_other.status_code == 200
    assert next_other.json()["number"] == f"KM-{record['issue_date'][:4]}-000002"


def test_multipart_export_und_versand_verwenden_das_gewaehlte_unternehmen(
    platform_api, platform_invoice
) -> None:
    client, keys = platform_api
    company = register(client, keys["first"])["external_id"]
    register(client, keys["second"], name="Andere Plattformkanzlei")
    base = f"/v1/issuers/{company}"
    image = BytesIO()
    Image.new("RGB", (20, 10), "red").save(image, format="PNG")
    data = image.getvalue()
    payload = platform_invoice | {
        "attachments": [{"id": "a1", "filename": "Beleg.png", "description": "Reise"}]
    }

    def multipart(path: str, token: str, **headers: str):
        return client.post(
            path,
            headers=auth(token, **headers),
            data={"invoice": json.dumps(payload)},
            files={"a1": ("Beleg.png", data, "image/png")},
        )

    preview = multipart(base + "/invoices/preview", keys["first"])
    assert preview.status_code == 200, preview.text
    assert len(PdfReader(BytesIO(preview.content)).pages) == 2
    headers = {
        "Idempotency-Key": "anlage",
        "X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"],
    }
    response = multipart(base + "/invoices", keys["first"], **headers)
    assert response.status_code == 200, response.text
    record = response.json()
    path = f"{base}/invoices/{record['id']}"
    problem(
        issue(
            client,
            keys["invoice:issue"],
            company,
            platform_invoice | {"email_to": "ziel@example.org"},
            "ohne-versandrecht",
        ),
        403,
        "forbidden",
    )
    problem(
        client.post(
            path + "/cancellations",
            headers=auth(keys["invoice:cancel"], **{"Idempotency-Key": "ohne-versandrecht"}),
            json={"reason": "Auftrag aufgehoben", "email_to": "ziel@example.org"},
        ),
        403,
        "forbidden",
    )
    attachment = client.get(path + "/attachments/a1", headers=auth(keys["first"]))
    assert attachment.status_code == 200 and attachment.content == data
    problem(client.get(path + "/attachments/a1", headers=auth(keys["second"])), 404)
    problem(
        client.post(
            path + "/deliveries",
            headers=auth(keys["second"], **{"Idempotency-Key": "versand"}),
            json={"recipient": "ziel@example.org"},
        ),
        404,
    )
    problem(client.get(path + "/deliveries", headers=auth(keys["second"])), 404)
    problem(
        client.post(
            path + "/deliveries",
            headers=auth(keys["invoice:read"], **{"Idempotency-Key": "versand"}),
            json={"recipient": "ziel@example.org"},
        ),
        403,
    )
    problem(
        client.post(
            path + "/deliveries",
            headers=auth(keys["first"], **{"Idempotency-Key": "versand"}),
            json={"recipient": "ziel@example.org"},
        ),
        409,
        "smtp_disabled",
    )
    period = record["issue_date"][:4]
    export = base + "/exports/accounting"
    summary = client.get(
        export + "/summary", params={"period": period}, headers=auth(keys["first"])
    )
    assert summary.status_code == 200
    assert summary.json()["invoice_count"] == 1 and summary.json()["gross_cents"] == 380800
    other = client.get(export + "/summary", params={"period": period}, headers=auth(keys["second"]))
    assert other.status_code == 200 and other.json()["invoice_count"] == 0
    download = client.get(
        export, params={"period": period, "include_xml": "true"}, headers=auth(keys["first"])
    )
    assert download.status_code == 200 and download.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(download.content)) as archive:
        assert f"Rechnungen/{record['number']}.pdf" in archive.namelist()
    assert len(client.get(export + "/history", headers=auth(keys["first"])).json()["items"]) == 1
    assert client.get(export + "/history", headers=auth(keys["second"])).json()["items"] == []
    problem(
        client.get(
            export + "/summary", params={"period": period}, headers=auth(keys["issuer:create"])
        ),
        403,
    )
