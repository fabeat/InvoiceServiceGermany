"""Prüft die Anlagengrenze mit statischen, lokal erzeugten PDFs."""

import base64
import json
import os
import subprocess
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from random import Random
from uuid import UUID
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.archive import LocalArchive
from invoices.audit import audit_local
from invoices.contracts import Issuer
from invoices.database import SCOPES, engine_for, issue_key, migrate
from invoices.persistence import create_issuer

from .test_accounting import accounting_api as accounting_api
from .test_accounting import auth

MIB = 1024 * 1024


def _static_pdf(size: int) -> bytes:
    # A PDF comment adds bytes without adding pages or active content.
    padding = size - 1024
    for _ in range(5):
        writer = PdfWriter()
        page = writer.add_blank_page(width=595, height=842)
        stream = DecodedStreamObject()
        stream.set_data(b"%" + b"0" * padding + b"\nq Q\n")
        page[NameObject("/Contents")] = writer._add_object(stream)
        output = BytesIO()
        writer.write(output)
        data = output.getvalue()
        if len(data) == size:
            return data
        padding += size - len(data)
    raise AssertionError("Die gewünschte PDF-Größe wurde nicht erreicht.")


def _upload(
    client: TestClient,
    path: str,
    payload: dict,
    files: dict[str, tuple[str, bytes, str]],
    headers: dict,
):
    return client.post(path, headers=headers, data={"invoice": json.dumps(payload)}, files=files)


def test_zehn_mib_werden_ausgestellt_archiviert_und_aus_xml_gelesen(
    accounting_api, invoice, engine
) -> None:
    client, keys, root = accounting_api
    token = keys["first"]
    source = _static_pdf(10 * MIB)
    assert len(source) == 10 * MIB
    payload = invoice | {"attachments": [{"id": "a1", "filename": "Beleg.pdf"}]}
    files = {"a1": ("Beleg.pdf", source, "application/pdf")}
    headers = auth(token)
    preview = _upload(client, "/v1/invoices/preview?persist=true", payload, files, headers)
    assert preview.status_code == 200, preview.text[:200]
    assert len(PdfReader(BytesIO(preview.content)).pages) == 2
    assert client.get("/v1/invoices", headers=headers).json()["items"] == []
    draft_id = preview.headers["x-draft-id"]
    draft_path = "/v1/drafts/" + draft_id
    draft = client.get(draft_path, headers=headers)
    assert draft.status_code == 200
    assert draft.json()["invoice"] == payload
    assert base64.b64decode(draft.json()["files"]["a1"], validate=True) == source
    assert client.get(draft_path, headers=auth(keys["second"])).status_code == 404
    assert client.get(draft_path, headers=auth(keys["reader"])).status_code == 403

    issued = _upload(
        client,
        "/v1/invoices",
        payload,
        files,
        headers
        | {
            "Idempotency-Key": "zehn-mib",
            "X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"],
            "X-Draft-Id": draft_id,
            "X-Draft-Version": preview.headers["x-draft-version"],
        },
    )
    assert issued.status_code == 200, issued.text[:200]
    record = issued.json()
    assert record["status"] == "issued"
    assert client.get(draft_path, headers=headers).status_code == 404
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=headers)
    xml = client.get(path + "/xml", headers=headers)
    attachment = client.get(path + "/attachments/a1", headers=headers)
    assert pdf.status_code == xml.status_code == attachment.status_code == 200
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert PdfReader(BytesIO(pdf.content)).attachments == {"factur-x.xml": [xml.content]}
    node = ET.fromstring(xml.content).find(
        ".//{*}AdditionalReferencedDocument/{*}AttachmentBinaryObject"
    )
    assert node is not None and node.attrib == {
        "mimeCode": "application/pdf",
        "filename": "Beleg.pdf",
    }
    assert base64.b64decode(node.text or "", validate=True) == source == attachment.content
    assert client.get(path + "/attachments/a1", headers=auth(keys["reader"])).content == source
    assert client.get(path + "/attachments/a1", headers=auth(keys["second"])).status_code == 404
    assert client.get(path + "/attachments/a1", headers=auth(keys["forbidden"])).status_code == 403
    archived = root / UUID(keys["issuer_id"]).hex / f"{UUID(record['id']).hex}.pdf"
    assert archived.read_bytes() == pdf.content
    report = audit_local(engine, LocalArchive(root), UUID(keys["issuer_id"]))
    assert report.checked == 1 and not report.findings and not report.unexpected_files
    assert report.evidence[UUID(record["id"])].sha256 == record["sha256"]


def test_ein_byte_ueber_zehn_mib_wird_auch_gesamt_abgelehnt(accounting_api, invoice) -> None:
    client, keys, _ = accounting_api
    headers = auth(keys["first"], "zu-gross")
    source = _static_pdf(10 * MIB + 1)
    single = invoice | {"attachments": [{"id": "a1", "filename": "Beleg.pdf"}]}
    files = {"a1": ("Beleg.pdf", source, "application/pdf")}
    for path in ("/v1/invoices/preview", "/v1/invoices"):
        response = _upload(client, path, single, files, headers)
        assert response.status_code == 413, response.text[:200]
        assert response.json()["code"] == "too_large"

    split = invoice | {
        "attachments": [{"id": "a1", "filename": "Eins.pdf"}, {"id": "a2", "filename": "Zwei.pdf"}]
    }
    files = {
        "a1": ("Eins.pdf", _static_pdf(5 * MIB), "application/pdf"),
        "a2": ("Zwei.pdf", _static_pdf(5 * MIB + 1), "application/pdf"),
    }
    for path in ("/v1/invoices/preview", "/v1/invoices"):
        response = _upload(client, path, split, files, headers)
        assert response.status_code == 413, response.text[:200]
        assert response.json()["code"] == "too_large"
    assert client.get("/v1/invoices", headers=headers).json()["items"] == []


def test_konvertierte_bildanlagen_zaehlen_zusammen(accounting_api, invoice) -> None:
    client, keys, _ = accounting_api
    random = Random(31)
    image = Image.frombytes("P", (1536, 1536), random.randbytes(1536 * 1536))
    image.putpalette(random.randbytes(256 * 3))
    source = BytesIO()
    image.save(source, format="PNG")
    expanded = BytesIO()
    image.convert("RGB").save(expanded, format="PNG")
    assert 2 * len(source.getvalue()) < 10 * MIB < 2 * len(expanded.getvalue())
    payload = invoice | {
        "attachments": [
            {"id": "a1", "filename": "Eins.png", "strip_metadata": True},
            {"id": "a2", "filename": "Zwei.png", "strip_metadata": True},
        ]
    }
    files = {
        "a1": ("Eins.png", source.getvalue(), "image/png"),
        "a2": ("Zwei.png", source.getvalue(), "image/png"),
    }
    headers = auth(keys["first"], "konvertiert")
    single = payload | {"attachments": payload["attachments"][:1]}
    preview = _upload(client, "/v1/invoices/preview", single, {"a1": files["a1"]}, headers)
    assert preview.status_code == 200, preview.text[:200]
    response = _upload(client, "/v1/invoices/preview", payload, files, headers)
    assert response.status_code == 422, response.text[:200]
    assert response.json()["code"] == "invalid_attachment"
    assert client.get("/v1/invoices", headers=headers).json()["items"] == []


def _check_configured_limit(root: Path, examples: Path, limit: int) -> None:
    # A fresh process reads the limit at startup, just as the API does.
    engine = engine_for(f"sqlite:///{root / 'test.db'}")
    try:
        migrate(engine)
        profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        with Session(engine) as session, session.begin():
            issuer = create_issuer(session, profile)
            token = issue_key(session, issuer.issuer_id, SCOPES)
        invoice = json.loads((examples / "invoice.json").read_bytes())
        payload = invoice | {"attachments": [{"id": "a1", "filename": "Beleg.pdf"}]}
        with TestClient(create_app(engine, archive_root=root / "archive")) as client:
            for size, expected in ((limit * MIB, 200), (limit * MIB + 1, 413)):
                files = {"a1": ("Beleg.pdf", _static_pdf(size), "application/pdf")}
                response = _upload(client, "/v1/invoices/preview", payload, files, auth(token))
                assert response.status_code == expected, response.text[:200]
            assert client.get("/v1/invoices", headers=auth(token)).json()["items"] == []
    finally:
        engine.dispose()


@pytest.mark.parametrize("limit", [5, 20])
def test_prozessstart_setzt_die_konfigurierte_grenze(tmp_path: Path, examples: Path, limit: int):
    command = (
        "import sys; from pathlib import Path; "
        "from tests.acceptance.test_large_attachments import _check_configured_limit; "
        "_check_configured_limit(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))"
    )
    result = subprocess.run(
        [sys.executable, "-c", command, str(tmp_path), str(examples), str(limit)],
        cwd=Path(__file__).resolve().parents[2],
        env=os.environ | {"MAX_ATTACHMENT_MIB": str(limit)},
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_prozessstart_ueber_zwanzig_mib_ist_ungueltig() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import invoices.contracts"],
        env=os.environ | {"MAX_ATTACHMENT_MIB": "21"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0 and "MAX_ATTACHMENT_MIB" in result.stderr
