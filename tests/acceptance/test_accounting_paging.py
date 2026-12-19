from datetime import date
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import facturx
from pypdf import PdfWriter
from sqlalchemy import insert
from sqlalchemy.orm import Session

from invoices.contracts import InvoiceRequest, IssuanceSnapshot
from invoices.database import ApiKey, key_digest
from invoices.documents.cii import build_xml
from invoices.persistence import ArchiveSetting, Invoice, get_issuer
from invoices.service import prepare_preview

from .ui_client import proxy


def test_seiten_begrenzen_nur_die_anzeige(ui, engine, invoice):
    client, keys = ui
    headers = {"X-API-Key": keys["first"]}
    with Session(engine) as session, session.begin():
        issuer_id = session.get_one(ApiKey, key_digest(keys["first"])).issuer_id
        issuer = get_issuer(session, issuer_id)
        session.add(
            ArchiveSetting(issuer_id=issuer_id, mode="disabled", target="disabled", version=2)
        )
        preview = prepare_preview(InvoiceRequest.model_validate(invoice), issuer, date(2024, 2, 29))
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=300)
        source = BytesIO()
        writer.write(source)
        rows = []
        for n in range(1, 103):
            number = f"RE-2024-{n:06d}"
            saved = IssuanceSnapshot(**dict(preview), number=number)
            pdf = facturx.generate_from_binary(
                source.getvalue(), build_xml(saved), afrelationship="alternative"
            )
            rows.append(
                dict(
                    issuer_id=issuer_id,
                    id=uuid4(),
                    number=number,
                    issue_date=saved.issue_date,
                    reference=saved.request.external_reference,
                    operation_key=number,
                    request_hash="a" * 64,
                    status="issued",
                    rules="test",
                    snapshot=saved.model_dump_json().encode(),
                    pdf=pdf,
                    digest=sha256(pdf).hexdigest(),
                    link_active=1,
                )
            )
        session.execute(insert(Invoice), rows)

    page = client.get("/ui/", headers=proxy("viewer-123")).text
    assert page.count('class="number-link"') == 25
    assert "Weitere Belege" in page and "RE-2024-000077" not in page
    assert len(client.get("/v1/invoices", headers=headers).json()["items"]) == 50
    assert client.get("/v1/invoices?limit=101", headers=headers).status_code == 422
    first = client.get("/v1/invoices?limit=100", headers=headers).json()
    assert len(first["items"]) == 100
    following = client.get(
        "/v1/invoices", params={"cursor": first["next_cursor"]}, headers=headers
    ).json()
    assert [doc["number"] for doc in following["items"]] == ["RE-2024-000002", "RE-2024-000001"]
    assert following["next_cursor"] is None
    response = client.get("/v1/exports/accounting?period=2024-02", headers=headers)
    assert response.status_code == 200
    with ZipFile(BytesIO(response.content)) as archive:
        assert len(archive.namelist()) == 104
        assert len(archive.read("Rechnungsuebersicht.csv").splitlines()) == 103
        assert all(archive.read(f"Rechnungen/{row['number']}.pdf") == row["pdf"] for row in rows)


def test_no_storage(ui, monkeypatch):
    client, keys = ui
    headers = {"X-API-Key": keys["first"]}

    def fail(**_kwargs):
        raise OSError("no space")

    monkeypatch.setattr("invoices.accounting.TemporaryFile", fail)
    response = client.get("/v1/exports/accounting?period=2024", headers=headers)
    assert response.status_code == 503
    assert response.json()["code"] == "export_unavailable"
    assert (
        client.get("/v1/exports/accounting/history", headers=headers).json()["items"][0]["result"]
        == "failed"
    )


def test_ui_export_blocks_foreign_navigation(ui):
    client, keys = ui
    for site in ("same-site", "cross-site"):
        response = client.get(
            "/ui/accounting/download?period=2024",
            headers=proxy("viewer-123") | {"Sec-Fetch-Site": site},
        )
        assert response.status_code == 403
    assert not client.get(
        "/v1/exports/accounting/history", headers={"X-API-Key": keys["first"]}
    ).json()["items"]
