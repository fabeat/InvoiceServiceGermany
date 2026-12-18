"""Exercise PDF attachments through the public invoice API."""

import base64
import json
from collections.abc import Iterator
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.documents.validation import check_xml
from invoices.persistence import Base, Invoice, create_issuer


@pytest.fixture
def api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    # veraPDF is checked separately in the full validation environment.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile)
        keys = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
        }
    with TestClient(create_app(engine, archive_root=tmp_path / "archive")) as client:
        yield client, keys


def _pdf(farbe: str) -> bytes:
    buffer = BytesIO()
    first = Image.new("RGB", (140, 200), farbe)
    second = Image.new("RGB", (160, 120), "blue")
    first.save(buffer, format="PDF", save_all=True, append_images=[second])
    return buffer.getvalue()


def _post(
    client: TestClient,
    path: str,
    payload: dict[str, Any],
    pdf: bytes,
    headers: dict[str, str],
):
    return client.post(
        path,
        data={"invoice": json.dumps(payload)},
        files={"a1": ("Reisekosten.pdf", pdf, "application/pdf")},
        headers=headers,
    )


def _problem(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert response.headers["cache-control"] == "no-store"


def _counts(engine: Engine) -> dict[str, int | None]:
    with engine.connect() as connection:
        return {
            table.name: connection.scalar(select(func.count()).select_from(table))
            for table in Base.metadata.sorted_tables
        }


def test_anlagen_vorschau_ausstellung_abruf_wiederholung_und_storno(
    api: tuple[TestClient, dict[str, str]], examples: Path, engine: Engine
) -> None:
    client, keys = api
    invoice = json.loads((examples / "invoice.json").read_text())
    payload = invoice | {
        "attachments": [{"id": "a1", "filename": "Reisekosten.pdf", "description": "Reise"}]
    }
    original = _pdf("red")
    changed = _pdf("green")
    auth = {"X-API-Key": keys["first"]}
    other = {"X-API-Key": keys["second"]}
    before = _counts(engine)
    preview = _post(client, "/v1/invoices/preview", payload, original, auth)
    assert preview.status_code == 200, preview.text
    assert _counts(engine) == before
    fingerprint = preview.headers["x-preview-fingerprint"]
    other_preview = _post(client, "/v1/invoices/preview", payload, changed, auth)
    assert other_preview.status_code == 200, other_preview.text
    assert other_preview.headers["x-preview-fingerprint"] != fingerprint
    pages = PdfReader(BytesIO(preview.content)).pages
    assert len(pages) == 3
    assert "Anlagenverzeichnis" in pages[0].extract_text()
    assert "Reisekosten.pdf" in pages[0].extract_text()
    for index, page in enumerate(pages[1:], start=2):
        text = " ".join(page.extract_text().split())
        assert "Anlage 1" in text and "Reise" in text
        assert text.endswith(f"Seite {index} von 3")
        assert len(page.images) == 1

    issue_headers = auth | {"Idempotency-Key": "anlage-1", "X-Preview-Fingerprint": fingerprint}
    issued = _post(client, "/v1/invoices", payload, original, issue_headers)
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert record["status"] == "issued"
    assert record["attachments"] == [
        {"id": "a1", "filename": "Reisekosten.pdf", "description": "Reise"}
    ]
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=auth)
    xml = client.get(path + "/xml", headers=auth)
    assert pdf.status_code == xml.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    reader = PdfReader(BytesIO(pdf.content))
    assert dict(reader.attachments) == {"factur-x.xml": [xml.content]}
    assert len(reader.pages) == 3
    assert check_xml(xml.content) == []
    document = ET.fromstring(xml.content).find(".//{*}AdditionalReferencedDocument")
    assert document is not None
    assert document.findtext("{*}IssuerAssignedID") == "a1"
    assert document.findtext("{*}TypeCode") == "916"
    assert document.findtext("{*}Name") == "Reise"
    binary = document.find("{*}AttachmentBinaryObject")
    assert binary is not None
    assert binary.attrib == {"mimeCode": "application/pdf", "filename": "Reisekosten.pdf"}
    assert base64.b64decode(binary.text or "", validate=True) == original

    download = client.get(path + "/attachments/a1", headers=auth)
    assert download.status_code == 200, download.text
    assert download.content == original
    assert download.headers["content-type"] == "application/pdf"
    assert download.headers["cache-control"] == "no-store"
    _problem(client.get(path + "/attachments/unbekannt", headers=auth), 404, "invoice_missing")
    _problem(client.get(path + "/attachments/a1", headers=other), 404, "invoice_missing")

    with Session(engine) as session:
        row = session.scalar(select(Invoice).where(Invoice.id == UUID(record["id"])))
        assert row is not None
        assert original not in row.snapshot
        assert base64.b64encode(original) not in row.snapshot
        assert json.loads(row.snapshot)["request"]["attachments"] == record["attachments"]

    replay = _post(client, "/v1/invoices", payload, original, issue_headers)
    assert replay.status_code == 200 and replay.json() == record
    _problem(
        _post(client, "/v1/invoices", payload, changed, issue_headers), 409, "invoice_conflict"
    )
    assert client.get(path + "/attachments/a1", headers=auth).content == original

    cancellation = client.post(
        path + "/cancellations",
        json={"reason": "Falsche Zuordnung"},
        headers=auth | {"Idempotency-Key": "anlage-storno"},
    )
    assert cancellation.status_code == 200, cancellation.text
    credit = cancellation.json()
    assert credit.get("attachments", []) == []
    credit_path = f"/v1/invoices/{credit['id']}"
    credit_xml = client.get(credit_path + "/xml", headers=auth)
    assert credit_xml.status_code == 200
    assert check_xml(credit_xml.content) == []
    assert ET.fromstring(credit_xml.content).find(".//{*}AdditionalReferencedDocument") is None
    _problem(client.get(credit_path + "/attachments/a1", headers=auth), 404, "invoice_missing")
    assert client.get(path + "/pdf", headers=auth).content == pdf.content
