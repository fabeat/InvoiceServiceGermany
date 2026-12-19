"""Verify the documented binary, retry and multipart contracts against the API."""

import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.checksum import content_digest
from invoices.contracts import InvoiceRequest, Issuer, IssueRequest
from invoices.database import SCOPES, engine_for, issue_key
from invoices.persistence import Base, create_issuer


@pytest.fixture
def documented_api(
    tmp_path: Path, examples: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FastAPI, TestClient, str]]:
    monkeypatch.setenv("UI_ENABLED", "false")
    monkeypatch.setenv("API_DOCS_ENABLED", "false")
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    engine = engine_for(f"sqlite:///{tmp_path / 'documentation.db'}")
    try:
        Base.metadata.create_all(engine)
        profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        with Session(engine) as session, session.begin():
            issuer = create_issuer(session, profile)
            token = issue_key(session, issuer.issuer_id, SCOPES)
        app = create_app(engine, archive_root=tmp_path)
        # No background workers or external services are needed for these requests.
        client = TestClient(app)
        try:
            yield app, client, token
        finally:
            client.close()
    finally:
        engine.dispose()


def test_bin_und_fehlerantworten_sind_vollstaendig_beschrieben(documented_api) -> None:
    app, _, _ = documented_api
    paths = app.openapi()["paths"]
    for methods in paths.values():
        for operation in methods.values():
            retry = operation["responses"]["503"]["headers"]["Retry-After"]
            assert retry["required"] is False
            assert retry["schema"] == {"type": "integer", "minimum": 1}

    for path, method in (
        ("/v1/invoices/preview", "post"),
        ("/v1/invoices/{invoice_id}/pdf", "get"),
        ("/v1/invoices/{invoice_id}/xml", "get"),
        ("/v1/invoices/{invoice_id}/attachments/{attachment_id}", "get"),
    ):
        headers = paths[path][method]["responses"]["200"]["headers"]
        assert headers["Content-Digest"]["schema"]["type"] == "string"
        assert headers["Content-Disposition"]["schema"]["type"] == "string"
        assert headers["Content-Disposition"]["example"]
        assert headers["Cache-Control"]["schema"]["const"] == "no-store"


def test_datenbankfehler_liefert_optionalen_wartehinweis(
    documented_api, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, token = documented_api

    def unavailable(*_: object) -> None:
        raise OperationalError("private query", {}, Exception("private data"))

    monkeypatch.setattr("invoices.api.get_issuer", unavailable)
    for path, methods in app.openapi()["paths"].items():
        url = re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000001", path)
        for method in methods:
            body: dict[str, Any] = {"json": {}} if method in {"post", "put", "patch"} else {}
            response = client.request(method, url, headers={"X-API-Key": token}, **body)
            assert response.status_code == 503, (method, path, response.text)
            assert response.headers["Retry-After"] == "5"
            assert response.headers["Cache-Control"] == "no-store"
            assert response.json()["code"] == "database_unavailable"
            assert "private" not in response.text


def shell(block: str, directory: Path, env: dict[str, str], *, answer: str = "") -> None:
    subprocess.run(
        ["sh", "-eu", "-c", block], cwd=directory, env=env, input=answer, text=True, check=True
    )


def multipart_request(client: TestClient, args_file: Path, directory: Path, token: str):
    """Translate the captured curl form arguments into an in-process request."""
    args = args_file.read_text().splitlines()
    auth_file = Path(args[args.index("--config") + 1])
    assert auth_file.read_text() == f'header = "X-API-Key: {token}"\n'
    assert token not in args
    headers = {"X-API-Key": token}
    files = {}
    data = {}
    for index, arg in enumerate(args):
        if arg == "-H":
            name, value = args[index + 1].split(": ", 1)
            headers[name] = value
        elif arg == "-F":
            part, media = args[index + 1].split(";type=")
            name, source = part.split("=", 1)
            if source.startswith("<"):
                assert media == "application/json"
                data[name] = (directory / source[1:]).read_text()
            else:
                assert source.startswith("@")
                file = directory / source[1:]
                files[name] = (file.name, file.read_bytes(), media)
    url = urlsplit(args[-1])
    assert url.netloc == "example.invalid"
    return client.post(url.path, headers=headers, data=data, files=files)


@pytest.mark.parametrize(
    ("path", "model"),
    [("/v1/invoices/preview", InvoiceRequest), ("/v1/invoices", IssueRequest)],
)
def test_multipart_beispiele_sind_lokal_ausfuehrbar(
    documented_api, tmp_path: Path, path: str, model: type[InvoiceRequest]
) -> None:
    app, client, token = documented_api
    schema = app.openapi()
    operation = schema["paths"][path]["post"]
    media = operation["requestBody"]["content"]["multipart/form-data"]
    assert media["encoding"]["invoice"]["contentType"] == "application/json"
    multipart = media["schema"]
    field = multipart["properties"]["invoice"]
    assert field["type"] == "string" and field["contentMediaType"] == "application/json"
    assert field["contentSchema"]["$ref"] == f"#/components/schemas/{model.__name__}"
    assert multipart["additionalProperties"]["format"] == "binary"
    example = json.loads(field["examples"][0])
    Draft202012Validator({**field["contentSchema"], "components": schema["components"]}).validate(
        example
    )
    model.model_validate_json(field["examples"][0])

    fence = chr(96) * 3
    blocks = re.findall(f"{fence}sh\n(.*?)\n{fence}", operation["description"], re.DOTALL)
    assert len(blocks) == (3 if model is IssueRequest else 2)
    curl = tmp_path / "curl"
    curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CURL_ARGS"\n')
    curl.chmod(0o755)
    args_file = tmp_path / "curl.args"
    auth_file = tmp_path / "auth.conf"
    auth_file.write_text(f'header = "X-API-Key: {token}"\n')
    auth_file.chmod(0o600)
    workdir_file = tmp_path / "workdir"
    env = {
        "TMPDIR": str(tmp_path),
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "INVOICE_URL": "http://example.invalid",
        "AUTH": str(auth_file),
        "KEY": "beispiel-auftrag-1",
        "CURL_ARGS": str(args_file),
        "WORKDIR_OUT": str(workdir_file),
    }
    shell(blocks[0] + '\nprintf "%s" "$PWD" > "$WORKDIR_OUT"', tmp_path, env)
    directory = Path(workdir_file.read_text())
    assert directory != tmp_path
    assert json.loads((directory / "invoice.json").read_text()) == example
    assert (directory / "Beleg.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    shell(blocks[1], directory, env)
    preview = multipart_request(client, args_file, directory, token)
    assert preview.status_code == 200, preview.text
    assert preview.headers["Content-Disposition"] == 'inline; filename="entwurf.pdf"'
    assert preview.headers["Cache-Control"] == "no-store"
    assert preview.headers["Content-Digest"] == content_digest(preview.content)

    if model is IssueRequest:
        (directory / "preview.headers").write_text(
            f"X-Preview-Fingerprint: {preview.headers['X-Preview-Fingerprint']}\r\n"
        )
        previous = args_file.read_text()
        with pytest.raises(subprocess.CalledProcessError):
            shell(blocks[2], directory, env, answer="NEIN\n")
        assert args_file.read_text() == previous
        shell(blocks[2], directory, env, answer="AUSSTELLEN\n")
        issued = multipart_request(client, args_file, directory, token)
        assert issued.status_code == 200, issued.text
        record = issued.json()
        base = f"/v1/invoices/{record['id']}"
        headers = {"X-API-Key": token}
        for extension in ("pdf", "xml"):
            result = client.get(f"{base}/{extension}", headers=headers)
            assert result.status_code == 200
            assert result.headers["Content-Disposition"] == (
                f'attachment; filename="{record["number"]}.{extension}"'
            )
            assert result.headers["Cache-Control"] == "no-store"
            assert result.headers["Content-Digest"] == content_digest(result.content)
        attachment = client.get(f"{base}/attachments/beleg", headers=headers)
        assert attachment.status_code == 200
        assert attachment.headers["Content-Type"] == "image/png"
        assert attachment.headers["Content-Disposition"] == "attachment; filename*=UTF-8''Beleg.png"
        assert attachment.headers["Cache-Control"] == "no-store"
        assert attachment.headers["Content-Digest"] == content_digest(attachment.content)
