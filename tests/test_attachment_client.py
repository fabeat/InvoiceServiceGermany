import hashlib
import json
import sys
from argparse import Namespace
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
from starlette.datastructures import UploadFile

from invoices import client
from invoices.cli import main
from invoices.contracts import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS, InvoiceRequest
from invoices.uploads import bind, unpack

ROOT = Path(__file__).resolve().parents[1]
DIGEST = "a" * 64


@pytest.fixture(autouse=True)
def cli_file_root(monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(tmp_path))


def synthetic_pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def invoice_body():
    return (ROOT / "examples/invoice.json").read_bytes()


@pytest.mark.parametrize("action", ["preview", "issue"])
@pytest.mark.parametrize("declared", [False, True])
def test_cli_multipart_wird_vom_echten_parser_gebunden(
    monkeypatch, tmp_path, capsys, action, declared
):
    app = FastAPI()

    @app.post("/v1/invoices")
    @app.post("/v1/invoices/preview")
    async def receive(request: Request):
        raw = await unpack(request.scope, bytearray(await request.body()))
        payload = bind(request, InvoiceRequest.model_validate_json(raw))
        return {
            "files": [
                {
                    "id": item.id,
                    "filename": item.filename,
                    "description": item.description,
                    "sha256": hashlib.sha256(item.content).hexdigest(),
                }
                for item in payload.attachments
            ],
            "reference": payload.external_reference,
        }

    first = tmp_path / "Reise für Zürich.pdf"
    second = tmp_path / "Beleg=2.PDF"
    first.write_bytes(synthetic_pdf())
    second.write_bytes(synthetic_pdf() + b"\n")
    source = tmp_path / "invoice.json"
    source.write_bytes(invoice_body())
    if declared:
        payload = json.loads(invoice_body())
        payload["attachments"] = [
            {"id": "a2", "filename": second.name, "description": "Reisekosten"},
            {"id": "a1", "filename": first.name},
        ]
        source = tmp_path / "invoice.json"
        source.write_text(json.dumps(payload), encoding="utf-8")
    requests = []
    with TestClient(app) as service:

        class Connection:
            def request(self, method, path, body, headers):
                requests.append((method, path, headers))
                self.response = service.request(method, path, content=body, headers=headers)

            def getresponse(self):
                return self.response

            def close(self):
                pass

        monkeypatch.setattr(client, "_connection", Connection)
        monkeypatch.setattr(client, "_result", lambda args, response, key: response.text)
        monkeypatch.setenv("INVOICE_KEY", "synthetic-key")
        args = [
            "invoices",
            action,
            str(source),
            "--attachment",
            f"a1={first}",
            "--attachment",
            f"a2={second}",
        ]
        if action == "preview":
            args += ["--output", str(tmp_path / "preview.pdf")]
        else:
            args += ["--fingerprint", DIGEST, "--idempotency-key", "synthetic", "--confirm"]
        monkeypatch.setattr(sys, "argv", args)
        main()
    response = json.loads(capsys.readouterr().out)
    assert response["reference"] == "example-2026-11"
    assert response["files"] == [
        {
            "id": identifier,
            "filename": path.name,
            "description": "Reisekosten" if declared and identifier == "a2" else None,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for identifier, path in (
            (("a2", second), ("a1", first)) if declared else (("a1", first), ("a2", second))
        )
    ]
    method, path, headers = requests[0]
    assert method == "POST"
    assert path == ("/v1/invoices/preview" if action == "preview" else "/v1/invoices")
    assert headers["Content-Type"].startswith("multipart/form-data;")
    assert headers["X-API-Key"] == "synthetic-key"


def test_ohne_anlage_bleibt_json_unveraendert():
    body = invoice_body()
    assert client._attachment_body(Namespace(attachment=[]), body) == (body, "application/json")


def test_ungueltige_angaben_werden_vor_versand_abgelehnt(tmp_path):
    valid = tmp_path / "Reise.pdf"
    valid.write_bytes(synthetic_pdf())
    same_name = tmp_path / "REISE.PDF"
    same_name.write_bytes(synthetic_pdf())
    invalid = tmp_path / "Text.pdf"
    invalid.write_bytes(b"synthetic text")
    wrong_extension = tmp_path / "Text.txt"
    wrong_extension.write_bytes(synthetic_pdf())
    empty = tmp_path / "Leer.pdf"
    empty.touch()
    directory = tmp_path / "Ordner.pdf"
    directory.mkdir()
    specs = [
        ["missing-separator"],
        ["a1="],
        [f"bad id={valid}"],
        [f"invoice={valid}"],
        [f"a1={valid}", f"a1={same_name}"],
        [f"a1={valid}", f"a2={same_name}"],
        [f"a1={invalid}"],
        [f"a1={empty}"],
        [f"a1={wrong_extension}"],
        [f"a1={directory}"],
        [f"a1={tmp_path / 'missing.pdf'}"],
        [f"a{i}={valid}" for i in range(MAX_ATTACHMENTS + 1)],
    ]
    for spec in specs:
        with pytest.raises(client.ClientError) as error:
            client._attachment_body(Namespace(attachment=spec), invoice_body())
        assert str(tmp_path) not in str(error.value)
    with pytest.raises(client.ClientError):
        client._attachment_body(
            Namespace(attachment=[f"a1={valid}"]), b'{"attachments":[{"id":"a1"}]}'
        )


def test_gesamtgroesse_wird_beim_lesen_begrenzt(tmp_path):
    first = tmp_path / "A.pdf"
    second = tmp_path / "B.pdf"
    first.write_bytes(b"%PDF-" + b"x" * (MAX_ATTACHMENT_BYTES - 6))
    second.write_bytes(b"%PDF-")
    with pytest.raises(client.ClientError, match="zu groß"):
        client._attachment_body(
            Namespace(attachment=[f"a1={first}", f"a2={second}"]), invoice_body()
        )


def test_json_grenze_nach_ergaenzung(monkeypatch, tmp_path):
    path = tmp_path / "Reise.pdf"
    path.write_bytes(synthetic_pdf())
    monkeypatch.setattr(client, "MAX_BODY_BYTES", 10)
    with pytest.raises(client.ClientError, match="JSON"):
        client._attachment_body(Namespace(attachment=[f"a1={path}"]), b"{}")


def test_grenze_wird_bei_kollision_erneuert(monkeypatch, tmp_path):
    path = tmp_path / "Reise.pdf"
    path.write_bytes(b"%PDF-\n--invoice-collision")
    tokens = iter(["collision", "safe"])
    monkeypatch.setattr(client.secrets, "token_hex", lambda size: next(tokens))
    body, mime = client._attachment_body(Namespace(attachment=[f"a1={path}"]), b"{}")
    assert "boundary=invoice-safe" in mime
    assert b"--invoice-collision" in body


def test_deklarierte_anlagen_muessen_exakt_zu_den_dateien_passen(tmp_path):
    path = tmp_path / "Reise.pdf"
    path.write_bytes(synthetic_pdf())
    valid = {"id": "a1", "filename": path.name}
    for declarations, specifications in (
        (None, [f"a1={path}"]),
        ({}, [f"a1={path}"]),
        ([{"id": "a1"}], [f"a1={path}"]),
        ([valid | {"extra": "no"}], [f"a1={path}"]),
        ([valid | {"id": " a1"}], [f"a1={path}"]),
        ([valid | {"filename": "Andere.pdf"}], [f"a1={path}"]),
        ([valid | {"id": "a2"}], [f"a1={path}"]),
        ([valid, valid], [f"a1={path}"]),
        ([valid], []),
    ):
        body = json.dumps({"attachments": declarations}).encode()
        with pytest.raises(client.ClientError):
            client._attachment_body(Namespace(attachment=specifications), body)


@pytest.mark.parametrize("action", ["preview", "issue"])
def test_gemischte_anlagen_und_metadaten_erreichen_den_parser(
    monkeypatch, tmp_path, capsys, action
):
    files = [
        ("a1", "Beleg.PDF", "application/pdf", synthetic_pdf()),
    ]
    for identifier, filename, format_name, mime_type in (
        ("a2", "Foto.JPEG", "JPEG", "image/jpeg"),
        ("a3", "Bild.png", "PNG", "image/png"),
        ("a4", "Aufnahme.HEIC", None, "image/heic"),
        ("a5", "Weitere.heif", None, "image/heif"),
    ):
        if format_name:
            output = BytesIO()
            Image.new("RGB", (16, 16), "blue").save(output, format=format_name)
            content = output.getvalue()
        else:
            # The transport preserves these bytes; image decoding belongs to the service.
            content = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic"
        files.append((identifier, filename, mime_type, content))
    for _, filename, _, content in files:
        (tmp_path / filename).write_bytes(content)
    payload = json.loads(invoice_body())
    payload["attachments"] = [
        {
            "id": identifier,
            "filename": filename,
            **(
                {"strip_metadata": True, "description": "Reisekosten"}
                if identifier in {"a2", "a3"}
                else {}
            ),
        }
        for identifier, filename, _, _ in reversed(files)
    ]
    source = tmp_path / "invoice.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    app = FastAPI()

    @app.post("/upload")
    async def receive(request: Request):
        raw_body = await request.body()
        form = await request.form()
        types = {
            key: part.content_type
            for key, part in form.multi_items()
            if key != "invoice" and isinstance(part, UploadFile)
        }
        await form.close()
        raw = await unpack(request.scope, bytearray(raw_body))
        invoice = bind(request, InvoiceRequest.model_validate_json(raw))
        return {
            "types": types,
            "attachments": [
                (item.id, item.filename, item.strip_metadata, item.content.hex())
                for item in invoice.attachments
            ],
        }

    with TestClient(app) as service:

        class Connection:
            def request(self, method, path, body, headers):
                self.response = service.post("/upload", content=body, headers=headers)

            def getresponse(self):
                return self.response

            def close(self):
                pass

        monkeypatch.setattr(client, "_connection", Connection)
        monkeypatch.setattr(client, "_result", lambda args, response, key: response.text)
        monkeypatch.setenv("INVOICE_KEY", "synthetic-key")
        args = ["invoices", action, str(source)]
        for identifier, filename, _, _ in files:
            args += ["--attachment", f"{identifier}={tmp_path / filename}"]
        if action == "preview":
            args += ["--output", str(tmp_path / "preview.pdf")]
        else:
            args += ["--fingerprint", DIGEST, "--idempotency-key", "synthetic", "--confirm"]
        monkeypatch.setattr(sys, "argv", args)
        main()
    result = json.loads(capsys.readouterr().out)
    assert result["types"] == {identifier: mime for identifier, _, mime, _ in files}
    assert result["attachments"] == [
        [identifier, filename, identifier in {"a2", "a3"}, content.hex()]
        for identifier, filename, _, content in reversed(files)
    ]


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("Foto.jpg", b"\x89PNG\r\n\x1a\n"),
        ("Bild.png", b"\xff\xd8\xff"),
        ("Foto.heic", b"not an image"),
        ("Foto.heif", b""),
        ("Beleg.pdf", b"\xff\xd8\xff"),
    ],
)
def test_dateiendung_und_signatur_muessen_zusammenpassen(tmp_path, filename, content):
    path = tmp_path / filename
    path.write_bytes(content)
    with pytest.raises(client.ClientError, match="Dateiformat"):
        client._attachment_body(Namespace(attachment=[f"a1={path}"]), invoice_body())


def test_abgeleitete_dateinamen_duerfen_nicht_kollidieren(tmp_path):
    heic = tmp_path / "Reise.heic"
    jpeg = tmp_path / "REISE.jpg"
    heic.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic")
    jpeg.write_bytes(b"\xff\xd8\xff")
    with pytest.raises(client.ClientError, match="eindeutig"):
        client._attachment_body(Namespace(attachment=[f"a1={heic}", f"a2={jpeg}"]), invoice_body())
