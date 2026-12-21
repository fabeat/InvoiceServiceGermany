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

import pillow_heif
import png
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


def _photo(fmt: str, marker: str) -> bytes:
    buf = BytesIO()
    image = Image.new("RGB", (192, 96), "orange")
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = marker
    if fmt == "HEIC":
        image.info["exif"] = exif.tobytes()
        pillow_heif.from_pillow(image).save(buf)
    else:
        image.save(buf, format=fmt, exif=exif)
    return buf.getvalue()


def test_mixed_attachments_end_to_end(
    api: tuple[TestClient, dict[str, str]],
    invoice: dict[str, Any],
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, keys = api
    headers = {"X-API-Key": keys["first"]}
    files = {
        "scan": ("Fahrkarte.PNG", _photo("PNG", "public"), "image/png"),
        "hotel": ("Hotel.HEIC", _photo("HEIC", "private-heic"), "image/heic"),
        "pdf": ("Bahn.pdf", _pdf("blue"), "application/pdf"),
        "photo": ("Bild.JPEG", _photo("JPEG", "public"), "image/jpeg"),
        "clean": ("Beleg.jpg", _photo("JPEG", "private-jpeg"), "image/jpeg"),
    }
    metadata: list[dict[str, Any]] = [
        {"id": key, "filename": value[0]} for key, value in files.items()
    ]
    metadata[-1]["strip_metadata"] = True
    payload = {"invoice": json.dumps(invoice | {"attachments": metadata})}
    before = _counts(engine)
    preview = client.post("/v1/invoices/preview", headers=headers, data=payload, files=files)
    assert preview.status_code == 200, preview.text
    reader = PdfReader(BytesIO(preview.content))
    assert not reader.attachments and len(reader.pages) == 7
    assert "Hotel.jpg" in reader.pages[0].extract_text()
    assert _counts(engine) == before
    approved = headers | {
        "Idempotency-Key": "mixed",
        "X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"],
    }
    changed = files | {"clean": ("Beleg.jpg", _photo("JPEG", "other-private"), "image/jpeg")}
    assert (
        client.post("/v1/invoices", headers=approved, data=payload, files=changed).status_code
        == 409
    )
    assert _counts(engine) == before
    response = client.post(
        "/v1/invoices", headers=approved, data=payload, files=dict(reversed(files.items()))
    )
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["attachments"][1]["filename"] == "Hotel.jpg"
    assert record["attachments"][1]["strip_metadata"]
    path = f"/v1/invoices/{record['id']}"
    reader = PdfReader(BytesIO(client.get(path + "/pdf", headers=headers).content))
    associated = reader.root_object["/AF"]
    assert len(reader.pages) == 7 and isinstance(associated, list) and len(associated) == 1
    xml = client.get(path + "/xml", headers=headers).content
    assert dict(reader.attachments) == {"factur-x.xml": [xml]}
    assert check_xml(xml) == []
    refs = ET.fromstring(xml).findall(".//{*}AdditionalReferencedDocument")
    for node, key in zip(refs, files, strict=True):
        assert node.findtext("{*}IssuerAssignedID") == key
        binary = node.find("{*}AttachmentBinaryObject")
        assert binary is not None
        name, source, mime = files[key]
        if key == "hotel":
            name, mime = "Hotel.jpg", "image/jpeg"
        assert binary.attrib == {"filename": name, "mimeCode": mime}
        embedded = base64.b64decode(binary.text or "", validate=True)
        download = client.get(path + "/attachments/" + key, headers=headers)
        assert download.status_code == 200 and download.content == embedded
        assert download.headers["content-type"] == mime
        assert download.headers["content-disposition"].endswith(name)
        if key in {"clean", "hotel"}:
            assert embedded != source and b"private-" not in embedded
            with Image.open(BytesIO(embedded)) as image:
                assert image.format == "JPEG" and not image.getexif()
                if key == "clean":
                    assert image.size == (96, 192)
        else:
            assert embedded == source
    assert (
        client.get(path + "/attachments/hotel", headers={"X-API-Key": keys["second"]}).status_code
        == 404
    )
    monkeypatch.setattr(
        "invoices.documents.photos.prepare_image",
        lambda *_: pytest.fail("Unexpected reconversion on replay"),
    )
    assert client.post("/v1/invoices", headers=approved, data=payload, files=files).json() == record
    assert (
        client.post("/v1/invoices", headers=approved, data=payload, files=changed).status_code
        == 409
    )


def test_reject_invalid_images_and_collisions(
    api: tuple[TestClient, dict[str, str]],
    invoice: dict[str, Any],
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, keys = api
    headers = {"X-API-Key": keys["first"], "Idempotency-Key": "invalid"}
    before = _counts(engine)
    jpeg = _photo("JPEG", "test")
    item = {"id": "a", "filename": "Beleg.jpg"}
    for mime, content in [
        ("image/png", jpeg),
        ("image/jpeg", _photo("PNG", "unexpected")),
        ("image/jpeg", b"bad image"),
    ]:
        result = client.post(
            "/v1/invoices",
            headers=headers,
            data={"invoice": json.dumps(invoice | {"attachments": [item]})},
            files={"a": ("Beleg.jpg", content, mime)},
        )
        assert result.status_code == 422
    body = invoice | {"attachments": [item, {"id": "b", "filename": "BELEG.heif"}]}
    assert (
        client.post(
            "/v1/invoices/preview",
            headers=headers,
            data={"invoice": json.dumps(body)},
            files={
                "a": ("Beleg.jpg", jpeg, "image/jpeg"),
                "b": ("BELEG.heif", _photo("HEIC", "test"), "image/heif"),
            },
        ).json()["code"]
        == "invalid_input"
    )
    monkeypatch.setattr("invoices.service.MAX_ATTACHMENT_BYTES", len(jpeg) - 1)
    result = client.post(
        "/v1/invoices",
        headers=headers,
        data={"invoice": json.dumps(invoice | {"attachments": [item]})},
        files={"a": ("Beleg.jpg", jpeg, "image/jpeg")},
    )
    assert result.status_code == 422
    assert _counts(engine) == before


def test_16_bit_png_transparency_in_preview_and_original(
    api: tuple[TestClient, dict[str, str]], invoice: dict[str, Any]
) -> None:
    client, keys = api
    source = BytesIO()
    png.Writer(4, 1, bitdepth=16, transparent=32768).write(source, [[0, 16384, 32768, 65535]])
    auth = {"X-API-Key": keys["first"]}
    payload = invoice | {"attachments": [{"id": "scan", "filename": "Scan.png"}]}
    data = {"invoice": json.dumps(payload)}
    files = {"scan": ("Scan.png", source.getvalue(), "image/png")}
    preview = client.post("/v1/invoices/preview", headers=auth, data=data, files=files)
    assert preview.status_code == 200
    approved = auth | {
        "Idempotency-Key": "png16",
        "X-Preview-Fingerprint": preview.headers["X-Preview-Fingerprint"],
    }
    result = client.post("/v1/invoices", headers=approved, data=data, files=files)
    assert result.status_code == 200
    path = "/v1/invoices/" + result.json()["id"]
    original = client.get(path + "/pdf", headers=auth)
    for response in (preview, original):
        reader = PdfReader(BytesIO(response.content))
        image = reader.pages[-1].images[0].image
        assert image is not None
        rgb = image.convert("RGB")
        assert [rgb.getpixel((x, 0)) for x in range(4)] == [
            (0, 0, 0),
            (64, 64, 64),
            (255, 255, 255),
            (255, 255, 255),
        ]
    assert client.get(path + "/attachments/scan", headers=auth).content == source.getvalue()


@pytest.mark.parametrize(
    ("kind", "hint"),
    [
        ("locked", "verschlüsselt"),
        ("annots", "Links"),
        ("form", "Formular"),
        ("pages", "20 Seiten"),
        ("action", "aktive"),
        ("invalid", "gelesen"),
    ],
)
def test_grund_der_pdf_ablehnung_bleibt_ohne_dateiinhalte(api, invoice, kind, hint):
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject

    client, keys = api
    writer = PdfWriter()
    for _ in range(21 if kind == "pages" else 1):
        writer.add_blank_page(width=100, height=100)
    if kind == "locked":
        writer.encrypt("synthetic")
    if kind == "form":
        writer.root_object[NameObject("/AcroForm")] = DictionaryObject()
    if kind == "annots":
        writer.pages[0][NameObject("/Annots")] = ArrayObject([DictionaryObject()])
    if kind == "action":
        writer.root_object[NameObject("/OpenAction")] = DictionaryObject()
    buf = BytesIO()
    writer.write(buf)
    payload = invoice | {"attachments": [{"id": "a1", "filename": "Reisekosten.pdf"}]}
    response = _post(
        client,
        "/v1/invoices/preview",
        payload,
        b"private" if kind == "invalid" else buf.getvalue(),
        {"X-API-Key": keys["first"]},
    )
    _problem(response, 422, "invalid_attachment")
    message = response.json()["message"]
    assert hint in message and "Anlage 1" in message
    assert "private" not in message and "Reisekosten" not in message
    assert response.json()["field"] == "body.attachments.0"
