import base64
import hashlib
import io
import json
import logging
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from zipfile import ZipFile

import facturx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    EncodedStreamObject,
    NameObject,
    StreamObject,
    TextStringObject,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices import document_check
from invoices.api import create_app
from invoices.cli import main
from invoices.contracts import (
    InvoiceRequest,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    OriginalReference,
)
from invoices.database import ApiKey, engine_for, key_digest
from invoices.document_check import _check_pdf, _check_xml, _check_xmp, check_document
from invoices.documents import render_invoice
from invoices.documents.cii import build_xml
from invoices.documents.validation import assemble
from invoices.issuers import IssuerView
from invoices.service import prepare_preview


@pytest.fixture(autouse=True)
def cli_file_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(tmp_path))


def test_operator_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    examples: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = f"sqlite:///{tmp_path}/nested/invoices.db"
    monkeypatch.setenv("DATABASE_URL", url)

    def run(*args: str) -> str:
        monkeypatch.setattr(sys, "argv", ["invoices", *args])
        main()
        return capsys.readouterr().out

    run("migrate")
    run("migrate")
    run("check-db")
    profile = tmp_path / "issuer.json"
    profile.write_bytes((examples / "issuer.json").read_bytes())
    issuer = json.loads(run("create-issuer", str(profile)))
    settings = json.loads(run("get-archive", issuer["issuer_id"]))
    assert settings == {"mode": "local", "version": 1, "locked": False, "s3_available": False}
    assert (
        json.loads(run("set-archive", issuer["issuer_id"], "disabled", "--version", "1"))["mode"]
        == "disabled"
    )
    with pytest.raises(SystemExit):
        run("set-archive", issuer["issuer_id"], "local", "--version", "1")
    assert "geändert" in capsys.readouterr().err
    credentials = json.loads(run("create-key", issuer["issuer_id"], "--scope", "issuer:read"))
    key = credentials["key"]
    digest = credentials["digest"]
    assert key_digest(key) == digest and digest != key
    db = engine_for(url)
    with Session(db) as session:
        assert session.scalars(select(ApiKey.digest)).all() == [digest]
    db.dispose()
    with TestClient(create_app()) as client:
        headers = {"X-API-Key": key}
        assert client.get("/v1/issuer", headers=headers).status_code == 200
        assert json.loads(run("revoke-key", digest)) == {"revoked": digest}
        assert client.get("/v1/issuer", headers=headers).status_code == 401
    for args in [
        ("create-issuer", str(tmp_path / "missing.json")),
        ("create-key", str(uuid4()), "--scope", "issuer:read"),
        ("revoke-key", digest),
    ]:
        with pytest.raises(SystemExit) as exc:
            run(*args)
        assert exc.value.code == 2
        assert key not in capsys.readouterr().err


def test_archive_cli_requires_explicit_plaintext_confirmation(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setattr("invoices.cli.update_settings", lambda db, issuer_id, changes: changes)
    base = ["invoices", "set-archive", str(uuid4()), "s3", "--version", "2"]
    for flags, expected in (
        ([], None),
        (["--require-encryption"], True),
        (["--confirm-unencrypted"], False),
    ):
        monkeypatch.setattr(sys, "argv", base + flags)
        main()
        assert json.loads(capsys.readouterr().out)["s3_encrypted"] is expected
    for flags in (["--confirm"], ["--require-encryption", "--confirm-unencrypted"]):
        monkeypatch.setattr(sys, "argv", base + flags)
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 2


def test_argument_errors_hide_secrets(monkeypatch, capsys):
    secret = "isg_SENSITIVE"
    monkeypatch.setattr(sys, "argv", ["invoices", "create-key", secret, "--scope", "issuer:read"])
    with pytest.raises(SystemExit):
        main()
    assert secret not in capsys.readouterr().err


KEY = "isg_SYNTHETIC_SECRET"
DIGEST = "a" * 64
INVOICE_ID = "00000000-0000-4000-8000-000000000001"
CII_NAMESPACE = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
XML = (Path(__file__).resolve().parents[1] / "examples" / "reference.xml").read_bytes()


def synthetic_pdf(*, pages: int = 1, attachments: tuple[tuple[str, bytes], ...] = ()) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    for name, content in attachments:
        writer.add_attachment(name, content)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def document_digest(body: bytes) -> str:
    checksum = base64.b64encode(hashlib.sha256(body).digest()).decode("ascii")
    return f"sha-256=:{checksum}:"


PREVIEW_PDF = synthetic_pdf()
PDF = facturx.generate_from_binary(PREVIEW_PDF, XML, afrelationship="alternative")
ISSUER = {
    "version": 1,
    "profile": {
        "name": "Beispielstudio GmbH",
        "invoice_prefix": "RE",
        "street": "Musterweg 1",
        "postal_code": "20095",
        "city": "Hamburg",
        "country": "DE",
        "tax_number": "22/123/45678",
        "tax_category": "standard",
        "payment_terms_days": 14,
        "iban": None,
    },
    "has_logo": False,
    "invoice_prefix_locked": False,
}
INVOICE = {
    "id": INVOICE_ID,
    "number": "2026-001",
    "status": "issued",
    "issue_date": "2026-12-18",
    "reference": "synthetic-1",
    "original_id": None,
    "cancellation_id": None,
    "replaces_invoice_id": None,
    "net_cents": 320000,
    "tax_cents": 60800,
    "gross_cents": 380800,
    "sha256": "b" * 64,
    "error": None,
    "rules": "de-1",
}
DELIVERY = {
    "id": "00000000-0000-4000-8000-000000000002",
    "recipient": "test@example.org",
    "status": "queued",
    "attempts": 0,
    "error": None,
    "created_at": 1760000000,
    "next_attempt_at": None,
    "history": [],
}


@dataclass
class ResponseStub:
    status: int = 200
    body: bytes = field(default_factory=lambda: json.dumps(ISSUER).encode())
    headers: dict[str, str] = field(default_factory=lambda: {"content-type": "application/json"})

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name.lower(), default)

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            return self.body
        data, self.body = self.body[:size], self.body[size:]
        return data


@dataclass
class TransportStub:
    response: ResponseStub = field(default_factory=ResponseStub)
    connections: list[tuple[str, str, int | None]] = field(default_factory=list)
    requests: list[tuple[str, str, bytes | None, dict[str, str]]] = field(default_factory=list)
    closed: int = 0
    failure: Exception | None = None

    def factory(self, scheme: str) -> Any:
        def connect(host: str, port: int | None = None, **_: Any) -> Any:
            self.connections.append((scheme, host, port))
            return self

        return connect

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.requests.append((method, path, body, headers or {}))

    def getresponse(self) -> ResponseStub:
        if self.failure:
            raise self.failure
        return self.response

    def close(self) -> None:
        self.closed += 1

    def reply(
        self,
        body: bytes,
        content_type: str,
        status: int = 200,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.response = ResponseStub(
            status, body, {"content-type": content_type, **(headers or {})}
        )

    def reply_json(self, value: object, status: int = 200) -> None:
        self.reply(json.dumps(value).encode(), "application/json", status)

    def last_request(self) -> tuple[str, str, bytes | None, dict[str, str]]:
        method, path, body, headers = self.requests[-1]
        return method, path, body, {key.lower(): value for key, value in headers.items()}


@dataclass
class CliRunner:
    monkeypatch: pytest.MonkeyPatch
    capsys: pytest.CaptureFixture[str]
    transport: TransportStub

    def run(self, *args: str, stdin: str = "") -> tuple[int, str, str]:
        self.monkeypatch.setattr(sys, "argv", ["invoices", *args])
        self.monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        try:
            main()
            code = 0
        except SystemExit as exc:
            assert isinstance(exc.code, int)
            code = exc.code
        captured = self.capsys.readouterr()
        assert KEY not in captured.out + captured.err
        return code, captured.out, captured.err


@pytest.fixture
def workflow_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> CliRunner:
    transport = TransportStub()
    monkeypatch.setattr("http.client.HTTPConnection", transport.factory("http"))
    monkeypatch.setattr("http.client.HTTPSConnection", transport.factory("https"))
    monkeypatch.setenv("INVOICE_KEY", KEY)
    monkeypatch.delenv("INVOICE_URL", raising=False)
    return CliRunner(monkeypatch, capsys, transport)


def test_issuer_und_status_verwenden_geschuetzte_api(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    code, out, err = cli.run("issuer")
    assert (code, json.loads(out), err) == (0, ISSUER, "")
    method, path, body, headers = cli.transport.last_request()
    assert (method, path, body) == ("GET", "/v1/issuer", None)
    assert headers["x-api-key"] == KEY
    assert cli.transport.connections == [("http", "127.0.0.1", 8080)]
    assert cli.transport.closed == 1
    cli.transport.reply_json(INVOICE)
    code, out, err = cli.run("status", INVOICE_ID)
    assert (code, json.loads(out), err) == (0, INVOICE, "")
    assert cli.transport.last_request()[:3] == ("GET", f"/v1/invoices/{INVOICE_ID}", None)


def test_liste_und_versandverlauf(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    page = {"items": [INVOICE], "next_cursor": None}
    cli.transport.reply_json(page)
    code, out, err = cli.run("list-invoices", "--limit", "12", "--cursor", "45")
    assert (code, json.loads(out), err) == (0, page, "")
    method, path, body, _ = cli.transport.last_request()
    from urllib.parse import parse_qs, urlsplit

    url = urlsplit(path)
    assert (method, url.path, body) == ("GET", "/v1/invoices", None)
    assert parse_qs(url.query) == {"limit": ["12"], "cursor": ["45"]}
    cli.transport.reply_json([DELIVERY])
    code, out, err = cli.run("deliveries", INVOICE_ID)
    assert (code, json.loads(out), err) == (0, [DELIVERY], "")
    assert cli.transport.last_request()[:3] == (
        "GET",
        f"/v1/invoices/{INVOICE_ID}/deliveries",
        None,
    )


@pytest.mark.parametrize("action", ["preview", "issue"])
def test_gepruefte_eingabe_bleibt_bis_zum_senden_gebunden(
    workflow_cli: CliRunner, tmp_path: Path, action: str
) -> None:
    source = tmp_path / "auftrag.json"
    source.write_bytes(b"{}")
    code, out, _ = workflow_cli.run("check-input", "--", str(source))
    assert code == 0
    approved = json.loads(out)["sha256"]
    options = (
        ("--output", str(tmp_path / "entwurf.pdf"))
        if action == "preview"
        else ("--fingerprint", DIGEST, "--idempotency-key", "synthetic", "--confirm")
    )
    for data in (b"{ }", b'{"replaces_invoice_id":null}', b'{"email_to":null}'):
        source.write_bytes(data)
        digests = [approved]
        if data != b"{ }":
            digests.append(hashlib.sha256(data).hexdigest())
        for digest in digests:
            code, out, err = workflow_cli.run(
                action, str(source), *options, "--input-sha256", digest
            )
            assert code == 2 and err and not out
    assert not workflow_cli.transport.connections
    assert not (tmp_path / "entwurf.pdf").exists()


@pytest.mark.parametrize("geprueft", [False, True])
def test_vorschau_und_bestaetigte_ausstellung(
    workflow_cli: CliRunner, tmp_path: Path, geprueft: bool
) -> None:
    cli = workflow_cli
    source = tmp_path / "auftrag.json"
    payload = {"external_reference": "synthetisch-1", "lines": [{"description": "Prüfung"}]}
    source.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "entwurf.pdf"
    cli.transport.reply(
        PREVIEW_PDF,
        "application/pdf",
        headers={"content-digest": document_digest(PREVIEW_PDF), "x-preview-fingerprint": DIGEST},
    )
    check = ("--input-sha256", hashlib.sha256(source.read_bytes()).hexdigest()) if geprueft else ()
    code, out, err = cli.run("preview", str(source), "--output", str(output), *check)
    assert (code, err) == (0, "")
    result = json.loads(out)
    assert result["fingerprint"] == DIGEST
    assert result["sha256"] == hashlib.sha256(PREVIEW_PDF).hexdigest()
    assert output.read_bytes() == PREVIEW_PDF
    method, path, body, headers = cli.transport.last_request()
    assert (method, path) == ("POST", "/v1/invoices/preview")
    assert body is not None and json.loads(body) == payload
    assert headers["content-type"] == "application/json"
    assert headers["x-api-key"] == KEY
    pending = INVOICE | {"status": "archive_pending", "sha256": None}
    cli.transport.reply_json(pending, 202)
    code, out, err = cli.run(
        "issue",
        "-",
        "--fingerprint",
        DIGEST,
        "--idempotency-key",
        "synthetic-1",
        "--confirm",
        *check,
        stdin=json.dumps(payload, ensure_ascii=False),
    )
    assert (code, json.loads(out), err) == (0, pending, "")
    method, path, body, headers = cli.transport.last_request()
    assert (method, path) == ("POST", "/v1/invoices")
    assert body is not None and json.loads(body) == payload
    assert headers["x-preview-fingerprint"] == DIGEST
    assert headers["idempotency-key"] == "synthetic-1"


def test_storno_und_versand_verwenden_eigene_schluessel(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    for action, suffix, payload in (
        ("cancel", "cancellations", {"reason": "Auftrag aufgehoben"}),
        ("send", "deliveries", {"recipient": "test@example.org"}),
    ):
        response = INVOICE if action == "cancel" else DELIVERY
        cli.transport.reply_json(response, 202)
        code, out, err = cli.run(
            action,
            INVOICE_ID,
            "-",
            "--idempotency-key",
            f"synthetic-{action}",
            "--confirm",
            stdin=json.dumps(payload),
        )
        assert (code, json.loads(out), err) == (0, response, "")
        method, path, body, headers = cli.transport.last_request()
        assert (method, path) == ("POST", f"/v1/invoices/{INVOICE_ID}/{suffix}")
        assert body is not None and json.loads(body) == payload
        assert headers["idempotency-key"] == f"synthetic-{action}"


@pytest.mark.parametrize(
    "extension,content,media", [("pdf", PDF, "application/pdf"), ("xml", XML, "application/xml")]
)
def test_download_sichert_bytes_und_pruefsumme(
    workflow_cli: CliRunner, tmp_path: Path, extension: str, content: bytes, media: str
) -> None:
    cli = workflow_cli
    cli.transport.reply(content, media, headers={"content-digest": document_digest(content)})
    target = tmp_path / f"beleg.{extension}"
    code, out, err = cli.run("download", INVOICE_ID, "--format", extension, "--output", str(target))
    assert (code, err) == (0, "")
    assert json.loads(out)["sha256"] == hashlib.sha256(content).hexdigest()
    assert target.read_bytes() == content
    assert cli.transport.last_request()[:3] == (
        "GET",
        f"/v1/invoices/{INVOICE_ID}/{extension}",
        None,
    )


def test_vorhandene_dateien_bleiben_unveraendert(workflow_cli: CliRunner, tmp_path: Path) -> None:
    cli = workflow_cli
    target = tmp_path / "original.pdf"
    target.write_bytes(b"existing")
    cli.transport.reply(
        PREVIEW_PDF,
        "application/pdf",
        headers={"content-digest": document_digest(PREVIEW_PDF), "x-preview-fingerprint": DIGEST},
    )
    assert cli.run("preview", "-", "--output", str(target), stdin="{}")[0] == 2
    assert target.read_bytes() == b"existing"
    assert cli.run("download", INVOICE_ID, "--format", "pdf", "--output", str(target))[0] == 2
    assert target.read_bytes() == b"existing"


def test_eingaben_ausserhalb_des_verzeichnisses_werden_nicht_versendet(
    workflow_cli: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed = tmp_path / "erlaubt"
    allowed.mkdir()
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(allowed))
    outside = tmp_path / "privat.json"
    outside.write_bytes(b'{"private":"SYNTHETIC_PRIVATE"}')
    (allowed / "link.json").symlink_to(outside)
    for source in (str(outside), "../privat.json", "link.json"):
        code, out, err = workflow_cli.run("preview", source, "--output", "entwurf.pdf")
        assert (code, out) == (2, "")
        assert "SYNTHETIC_PRIVATE" not in err
    code, out, err = workflow_cli.run(
        "preview", "-", "--attachment", f"a1={outside}", "--output", "entwurf.pdf", stdin="{}"
    )
    assert (code, out) == (2, "")
    assert "SYNTHETIC_PRIVATE" not in err
    assert not workflow_cli.transport.connections


@pytest.mark.parametrize("action", ["preview", "download", "export"])
def test_ausgaben_ausserhalb_des_verzeichnisses_werden_verworfen(
    workflow_cli: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    allowed = tmp_path / "erlaubt"
    allowed.mkdir()
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(allowed))
    outside = tmp_path / "privat.pdf"
    if action == "preview":
        args = ("preview", "-")
        content, media = PREVIEW_PDF, "application/pdf"
    elif action == "download":
        args = ("download", INVOICE_ID, "--format", "pdf")
        content, media = PDF, "application/pdf"
    else:
        args = ("export", "accounting", "--period", "2024")
        content, media = b"synthetic", "application/zip"
    workflow_cli.transport.reply(
        content,
        media,
        headers={"content-digest": document_digest(content), "x-preview-fingerprint": DIGEST},
    )
    code, out, err = workflow_cli.run(*args, "--output", str(outside), stdin="{}")
    assert (code, out) == (2, "")
    assert err and not outside.exists() and not list(allowed.iterdir())


@pytest.mark.parametrize(
    "args",
    [
        ("issue", "-", "--fingerprint", DIGEST, "--idempotency-key", "key"),
        ("cancel", INVOICE_ID, "-", "--idempotency-key", "key"),
        ("send", INVOICE_ID, "-", "--idempotency-key", "key"),
        ("issue", "-", "--fingerprint", DIGEST, "--idempotency-key", "key", "--conf"),
        ("download", INVOICE_ID, "--format", "pdf", "--out", "unused"),
    ],
)
def test_freigabe_und_vollstaendige_optionen_sind_pflicht(
    workflow_cli: CliRunner, args: tuple[str, ...]
) -> None:
    assert workflow_cli.run(*args, stdin="{}")[0] == 2
    assert not workflow_cli.transport.requests


def test_api_fehler_und_wiederholungsfrist(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    error = {
        "code": "invalid_lines",
        "message": "Bitte prüfen Sie die Position.",
        "field": "body.lines.0.tax_category",
        "request_id": "synthetic-request-id",
    }
    cli.transport.reply(
        json.dumps(error).encode(), "application/json", 503, headers={"retry-after": "5"}
    )
    code, out, err = cli.run("status", INVOICE_ID)
    assert (code, out) == (2, "")
    result = json.loads(err)
    assert result == error | {"status": 503, "retry_after": 5}
    assert cli.transport.closed == 1


def test_redirect_wird_nie_verfolgt(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    cli.transport.reply(
        b"redirect", "text/plain", 302, headers={"location": "https://example.org/steal"}
    )
    code, out, err = cli.run("issuer")
    assert (code, out) == (2, "")
    assert err and "redirect" not in err
    assert len(cli.transport.connections) == len(cli.transport.requests) == 1
    assert cli.transport.closed == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "http://localhost:8080",
        "http://127.0.0.2:8080",
        "https://example.org/v1",
        "https://user:password@example.org",
        "https://example.org?token=secret",
        "https://example.org#fragment",
        "not-a-url",
    ],
)
def test_unsichere_oder_ungueltige_origin_wird_abgewiesen(
    workflow_cli: CliRunner, url: str
) -> None:
    cli = workflow_cli
    cli.monkeypatch.setenv("INVOICE_URL", url)
    code, out, err = cli.run("issuer")
    assert (code, out) == (2, "")
    assert err and url not in err
    assert not cli.transport.connections


@pytest.mark.parametrize(
    "url,scheme,host,port",
    [
        ("https://billing.example.org:8443", "https", "billing.example.org", 8443),
        ("http://[::1]:8080", "http", "::1", 8080),
    ],
)
def test_erlaubte_origins(
    workflow_cli: CliRunner, url: str, scheme: str, host: str, port: int
) -> None:
    cli = workflow_cli
    cli.monkeypatch.setenv("INVOICE_URL", url)
    assert cli.run("issuer")[0] == 0
    assert cli.transport.connections == [(scheme, host, port)]


def test_ohne_schluessel_und_mit_headerumbruch_keine_anfrage(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    for key in (None, "synthetic\r\nInjected: yes"):
        if key is None:
            cli.monkeypatch.delenv("INVOICE_KEY", raising=False)
        else:
            cli.monkeypatch.setenv("INVOICE_KEY", key)
        assert cli.run("issuer")[0] == 2
        assert not cli.transport.connections


def test_zeitueberschreitung_ist_vertraulich(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    cli.transport.failure = TimeoutError(f"private diagnostic {KEY}")
    code, out, err = cli.run("issuer")
    assert (code, out) == (2, "")
    assert err and "private diagnostic" not in err
    assert cli.transport.closed == 1


@pytest.mark.parametrize(
    "body", [b"private response", b"{", b"[]", b'{"message":"private response"}']
)
def test_fehlerhafte_api_fehler_lecken_keine_rohdaten(workflow_cli: CliRunner, body: bytes) -> None:
    cli = workflow_cli
    cli.transport.reply(body, "application/json", 500)
    code, out, err = cli.run("issuer")
    assert (code, out) == (2, "")
    assert err and "private response" not in err


@pytest.mark.parametrize(
    "body,media", [(b"{", "application/json"), (b"private response", "text/plain")]
)
def test_fehlerhafte_erfolgsantworten_sind_fehler(
    workflow_cli: CliRunner, body: bytes, media: str
) -> None:
    cli = workflow_cli
    cli.transport.reply(body, media)
    code, out, err = cli.run("issuer")
    assert (code, out) == (2, "")
    assert err and "private response" not in err


@pytest.mark.parametrize(
    "body,media,headers",
    [
        (PDF, "application/pdf", {}),
        (PDF, "application/pdf", {"x-preview-fingerprint": "invalid"}),
        (b"not a PDF", "application/pdf", {"x-preview-fingerprint": DIGEST}),
        (PDF, "text/plain", {"x-preview-fingerprint": DIGEST}),
    ],
)
def test_ungueltige_vorschau_wird_nicht_gespeichert(
    workflow_cli: CliRunner, tmp_path: Path, body: bytes, media: str, headers: dict[str, str]
) -> None:
    cli = workflow_cli
    cli.transport.reply(body, media, headers={"content-digest": document_digest(body), **headers})
    target = tmp_path / "entwurf.pdf"
    code, out, err = cli.run("preview", "-", "--output", str(target), stdin="{}")
    assert (code, out) == (2, "")
    assert err and not target.exists()


@pytest.mark.parametrize(
    "extension,body,media",
    [
        ("pdf", b"bad", "application/pdf"),
        ("xml", b"bad", "application/xml"),
        ("pdf", PDF, "text/plain"),
    ],
)
def test_ungueltiger_download_wird_nicht_gespeichert(
    workflow_cli: CliRunner, tmp_path: Path, extension: str, body: bytes, media: str
) -> None:
    cli = workflow_cli
    cli.transport.reply(body, media, headers={"content-digest": document_digest(body)})
    target = tmp_path / f"beleg.{extension}"
    code, out, err = cli.run("download", INVOICE_ID, "--format", extension, "--output", str(target))
    assert (code, out) == (2, "")
    assert err and not target.exists()


@pytest.mark.parametrize(
    "action,extension,body",
    [("preview", "pdf", PDF), ("download", "pdf", PDF), ("download", "xml", XML)],
)
@pytest.mark.parametrize("digest_kind", ["missing", "malformed", "mismatch"])
def test_fehlende_oder_falsche_pruefsumme_verhindert_speicherung(
    workflow_cli: CliRunner,
    tmp_path: Path,
    action: str,
    extension: str,
    body: bytes,
    digest_kind: str,
) -> None:
    headers = {"x-preview-fingerprint": DIGEST}
    if digest_kind == "malformed":
        headers["content-digest"] = "sha-256=:invalid:"
    elif digest_kind == "mismatch":
        headers["content-digest"] = document_digest(body + b"changed")
    workflow_cli.transport.reply(body, f"application/{extension}", headers=headers)
    target = tmp_path / f"beleg.{extension}"
    args = (
        ("preview", "-") if action == "preview" else ("download", INVOICE_ID, "--format", extension)
    )
    code, out, err = workflow_cli.run(*args, "--output", str(target), stdin="{}")
    assert (code, out) == (2, "")
    assert err and not target.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "action,extension,body",
    [
        ("preview", "pdf", PDF[:-8]),
        ("download", "pdf", PDF[:-8]),
        ("download", "pdf", synthetic_pdf(pages=0)),
        ("download", "xml", XML[:-2]),
        ("download", "xml", b"<invoice/>"),
        ("download", "xml", b"<CrossIndustryInvoice/>"),
        ("download", "xml", b"<!DOCTYPE invoice [<!ENTITY x 'private'>]><invoice>&x;</invoice>"),
    ],
)
def test_ungueltige_struktur_trotz_korrekter_pruefsumme(
    workflow_cli: CliRunner, tmp_path: Path, action: str, extension: str, body: bytes
) -> None:
    headers = {"content-digest": document_digest(body), "x-preview-fingerprint": DIGEST}
    workflow_cli.transport.reply(body, f"application/{extension}", headers=headers)
    target = tmp_path / f"beleg.{extension}"
    args = (
        ("preview", "-") if action == "preview" else ("download", INVOICE_ID, "--format", extension)
    )
    code, out, err = workflow_cli.run(*args, "--output", str(target), stdin="{}")
    assert (code, out) == (2, "")
    assert err and "private" not in err and not target.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "body,extension",
    [
        (b"%PDF-1.7\nprivate\n%%EOF", "pdf"),
        (synthetic_pdf(pages=0), "pdf"),
        (b"<private/>", "xml"),
        (XML + b"<private/>", "xml"),
        (
            f"<!DOCTYPE rsm:CrossIndustryInvoice [<!ENTITY x 'private'>]>"
            f"<rsm:CrossIndustryInvoice xmlns:rsm='{CII_NAMESPACE}'>&x;</rsm:CrossIndustryInvoice>".encode(),
            "xml",
        ),
        (
            f"<?xml version='1.0' encoding='UTF-16'?><!DOCTYPE rsm:CrossIndustryInvoice "
            f"SYSTEM 'file:///private'><rsm:CrossIndustryInvoice xmlns:rsm='{CII_NAMESPACE}'/>".encode(
                "utf-16"
            ),
            "xml",
        ),
        (XML, "unknown"),
    ],
)
def test_dokumentpruefung_verraet_keine_inhalte(body: bytes, extension: str) -> None:
    with pytest.raises(ValueError) as error:
        check_document(body, extension, document_digest(body))
    assert str(error.value) == "Invalid document"


def test_echte_lokale_referenz_und_vorschau_werden_geprueft() -> None:
    hybrid = facturx.generate_from_binary(PREVIEW_PDF, XML, afrelationship="alternative")
    _check_xml(XML)
    _check_pdf(hybrid, preview=False)
    _check_pdf(PREVIEW_PDF, preview=True)
    for body, extension, preview in (
        (XML, "xml", False),
        (hybrid, "pdf", False),
        (PREVIEW_PDF, "pdf", True),
    ):
        check_document(body, extension, document_digest(body), preview=preview)


@pytest.mark.parametrize("storno", [False, True])
def test_ausgestellte_zugferd_originale_werden_akzeptiert(examples: Path, storno: bool) -> None:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    issuer = IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=profile)
    preview = prepare_preview(request, issuer, date(2026, 12, 17))
    snapshot = IssuanceSnapshot(
        **dict(preview),
        number="ST-2026-002" if storno else "RE-2026-001",
        original=OriginalReference(
            number="RE-2026-001", issue_date=date(2026, 12, 17), reason="Auftrag aufgehoben"
        )
        if storno
        else None,
    )
    xml = build_xml(snapshot)
    pdf = assemble(render_invoice(snapshot), xml)
    check_document(xml, "xml", document_digest(xml))
    check_document(pdf, "pdf", document_digest(pdf))


def rewrite_hybrid(kind: str) -> bytes:
    writer = PdfWriter(clone_from=io.BytesIO(PDF))
    root = writer.root_object
    associated = root["/AF"]
    assert isinstance(associated, ArrayObject)
    spec = associated[0].get_object()
    assert isinstance(spec, DictionaryObject)
    if kind == "missing_af":
        del root["/AF"]
    elif kind == "duplicate_af":
        associated.append(associated[0])
    elif kind == "detached_af":
        associated[0] = writer._add_object(DictionaryObject(dict(spec)))
    elif kind == "wrong_filename":
        spec[NameObject("/UF")] = TextStringObject("other.xml")
    elif kind == "wrong_relationship":
        spec[NameObject("/AFRelationship")] = NameObject("/Data")
    elif kind == "missing_metadata":
        del root["/Metadata"]
    else:
        metadata = PdfReader(io.BytesIO(PDF)).root_object["/Metadata"].get_object()
        assert isinstance(metadata, StreamObject)
        original = metadata.get_data()
        replacements = {
            "metadata_type": (b"<x:xmpmeta", b"<x:xmpmeta"),
            "type": (b"<fx:DocumentType>INVOICE", b"<fx:DocumentType>ORDER"),
            "name": (b"<fx:DocumentFileName>factur-x.xml", b"<fx:DocumentFileName>other.xml"),
            "version": (b"<fx:Version>1.0", b"<fx:Version>2.0"),
            "level": (b"<fx:ConformanceLevel>EN 16931", b"<fx:ConformanceLevel>BASIC"),
            "namespace": (b"invoice:1p0#", b"invoice:2p0#"),
            "duplicate": (
                b"<fx:DocumentType>INVOICE</fx:DocumentType>",
                b"<fx:DocumentType>INVOICE</fx:DocumentType>" * 2,
            ),
            "attribute": (
                b"<rdf:Description>\n      <fx:DocumentType>",
                b'<rdf:Description fx:DocumentType="ORDER">\n      <fx:DocumentType>',
            ),
            "doctype": (
                b"<x:xmpmeta",
                b'<!DOCTYPE x:xmpmeta [<!ENTITY x "INVOICE">]><x:xmpmeta',
            ),
        }
        before, after = replacements[kind]
        assert before in original
        stream = DecodedStreamObject()
        stream.set_data(original.replace(before, after))
        stream[NameObject("/Type")] = NameObject(
            "/Other" if kind == "metadata_type" else "/Metadata"
        )
        stream[NameObject("/Subtype")] = NameObject("/XML")
        root[NameObject("/Metadata")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize(
    "kind",
    [
        "missing_af",
        "duplicate_af",
        "detached_af",
        "wrong_filename",
        "wrong_relationship",
        "missing_metadata",
        "metadata_type",
        "type",
        "name",
        "version",
        "level",
        "namespace",
        "duplicate",
        "attribute",
        "doctype",
    ],
)
def test_falsche_zuordnung_oder_xmp_verhindert_download(
    workflow_cli: CliRunner, tmp_path: Path, kind: str
) -> None:
    body = rewrite_hybrid(kind)
    with pytest.raises(ValueError):
        _check_pdf(body, preview=False)
    workflow_cli.transport.reply(
        body, "application/pdf", headers={"content-digest": document_digest(body)}
    )
    target = tmp_path / "beleg.pdf"
    code, out, err = workflow_cli.run(
        "download", INVOICE_ID, "--format", "pdf", "--output", str(target)
    )
    assert (code, out) == (2, "")
    assert err and not list(tmp_path.iterdir())


def test_xmp_prueft_namespace_und_rdf_struktur() -> None:
    metadata = PdfReader(io.BytesIO(PDF)).root_object["/Metadata"].get_object()
    assert isinstance(metadata, StreamObject)
    xmp = metadata.get_data()
    _check_xmp(xmp.replace(b"xmlns:fx=", b"xmlns:invoice=").replace(b"fx:", b"invoice:"))
    for invalid in (
        b"<other/>",
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"/>',
    ):
        with pytest.raises(ValueError):
            _check_xmp(invalid)


@pytest.mark.parametrize(
    "body,preview",
    [
        (PREVIEW_PDF, False),
        (PDF, True),
        (synthetic_pdf(attachments=(("wrong.xml", XML),)), False),
        (synthetic_pdf(attachments=(("factur-x.xml", b"<invoice/>"),)), False),
        (
            synthetic_pdf(attachments=(("factur-x.xml", XML), ("other.xml", XML))),
            False,
        ),
        (
            synthetic_pdf(attachments=(("factur-x.xml", XML), ("factur-x.xml", XML))),
            False,
        ),
    ],
)
def test_pdf_braucht_genau_die_passende_anlage(
    workflow_cli: CliRunner, tmp_path: Path, body: bytes, preview: bool
) -> None:
    workflow_cli.transport.reply(
        body,
        "application/pdf",
        headers={"content-digest": document_digest(body), "x-preview-fingerprint": DIGEST},
    )
    target = tmp_path / "beleg.pdf"
    args = ("preview", "-") if preview else ("download", INVOICE_ID, "--format", "pdf")
    code, out, err = workflow_cli.run(*args, "--output", str(target), stdin="{}")
    assert (code, out) == (2, "")
    assert err and not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "body",
    [
        f'<rsm:CrossIndustryInvoice xmlns:rsm="{CII_NAMESPACE}"/>'.encode(),
        XML.replace(b"urn:cen.eu:en16931:2017", b"urn:factur-x.eu:1p0:basic"),
        XML.replace(b"<ram:TypeCode>380</ram:TypeCode>", b"<ram:TypeCode>999</ram:TypeCode>"),
        XML.replace(b"<ram:GrandTotalAmount>3808.00", b"<ram:GrandTotalAmount>3800.00"),
        XML.replace(b"<ram:Name>Musterfirma GmbH</ram:Name>", b""),
        XML.replace(b"<ram:ID>TEST-2026-001</ram:ID>", b"<ram:ID> </ram:ID>"),
        XML.replace(b"<ram:Name>Softwareentwicklung</ram:Name>", b"<ram:Name/>"),
        XML.replace(
            b"<ram:ChargeAmount>100.00</ram:ChargeAmount>",
            b"<ram:ChargeAmount>SYNTHETIC_PRIVATE_MARKER</ram:ChargeAmount>",
        ),
        XML.replace(b"<ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>", b""),
    ],
)
def test_unvollstaendiges_oder_schemawidriges_xml_wird_nicht_gespeichert(
    workflow_cli: CliRunner, tmp_path: Path, body: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    workflow_cli.transport.reply(
        body, "application/xml", headers={"content-digest": document_digest(body)}
    )
    target = tmp_path / "beleg.xml"
    code, out, err = workflow_cli.run(
        "download", INVOICE_ID, "--format", "xml", "--output", str(target)
    )
    assert (code, out) == (2, "")
    assert err and "SYNTHETIC_PRIVATE_MARKER" not in err + caplog.text
    assert not list(tmp_path.iterdir())


def pdf_with_invalid_decode_parameters() -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    stream = EncodedStreamObject()
    stream._data = b"4142>"
    stream[NameObject("/Filter")] = NameObject("/ASCIIHexDecode")
    stream[NameObject("/DecodeParms")] = TextStringObject("SYNTHETIC_PRIVATE_MARKER")
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_parserwarnung_leakt_nichts_und_veraendert_logging_nicht(
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    logger = logging.getLogger("pypdf")
    original = (logger.level, list(logger.handlers), logger.propagate)
    body = pdf_with_invalid_decode_parameters()
    with pytest.raises(ValueError, match="Invalid document") as error:
        check_document(body, "pdf", document_digest(body), preview=True)
    assert (logger.level, list(logger.handlers), logger.propagate) == original
    captured = capfd.readouterr()
    assert (
        "SYNTHETIC_PRIVATE_MARKER"
        not in str(error.value) + caplog.text + captured.out + captured.err
    )


def test_parserwarnung_legt_keine_vorschau_datei_an(
    workflow_cli: CliRunner, tmp_path: Path
) -> None:
    body = pdf_with_invalid_decode_parameters()
    workflow_cli.transport.reply(
        body,
        "application/pdf",
        headers={"content-digest": document_digest(body), "x-preview-fingerprint": DIGEST},
    )
    target = tmp_path / "entwurf.pdf"
    code, out, err = workflow_cli.run("preview", "-", "--output", str(target), stdin="{}")
    assert (code, out) == (2, "")
    assert err and "SYNTHETIC_PRIVATE_MARKER" not in err and not list(tmp_path.iterdir())


@pytest.mark.parametrize("kind", ["header", "pages", "annotation", "af_type", "af_mismatch"])
def test_pdf_strukturfehler_werden_abgewiesen(kind: str) -> None:
    writer = PdfWriter()
    if kind != "pages":
        page = writer.add_blank_page(width=595, height=842)
        stream = DecodedStreamObject()
        stream.set_data(b"q Q")
        page[NameObject("/Contents")] = writer._add_object(stream)
        if kind == "annotation":
            annotation = DictionaryObject({NameObject("/Subtype"): NameObject("/FileAttachment")})
            page[NameObject("/Annots")] = ArrayObject([writer._add_object(annotation)])
        if kind == "af_type":
            writer.root_object[NameObject("/AF")] = TextStringObject("invalid")
        if kind == "af_mismatch":
            writer.add_attachment("factur-x.xml", XML)
            writer.root_object[NameObject("/AF")] = ArrayObject(
                [writer._add_object(DictionaryObject())]
            )
    output = io.BytesIO()
    writer.write(output)
    body = b"invalid" if kind == "header" else output.getvalue()
    with pytest.raises(ValueError):
        _check_pdf(body, preview=True)


@pytest.mark.parametrize(
    "body",
    [
        b"<!DOCTYPE invoice [<!ENTITY x 'private'>]><invoice>&x;</invoice>",
        b"<invoice/>",
        XML.replace(b"<ram:Name>Musterfirma GmbH</ram:Name>", b""),
        XML.replace(b"<ram:Name>Softwareentwicklung</ram:Name>", b"<ram:Name/>"),
        XML.replace(b"<ram:GrandTotalAmount>3808.00", b"<ram:GrandTotalAmount>3800.00"),
    ],
)
def test_xml_ausserhalb_des_vertrags_wird_abgewiesen(body: bytes) -> None:
    with pytest.raises(ValueError):
        _check_xml(body)


def test_parser_warnungen_werden_ohne_formatierung_verworfen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Use a detached logger to exercise the parser process without altering pytest's logging.
    logger = logging.Logger("isolated-pdf-parser")
    get_logger = logging.getLogger
    monkeypatch.setattr(
        logging, "getLogger", lambda name=None: logger if name == "pypdf" else get_logger(name)
    )

    def warn(_: bytes, *, preview: bool) -> None:
        logger.warning("Parser diagnostic: %s", "SYNTHETIC_PRIVATE_MARKER")

    monkeypatch.setattr(document_check, "_check_pdf", warn)
    with pytest.raises(ValueError):
        document_check._parse_document(b"synthetic", "pdf", preview=True)
    with pytest.raises(ValueError):
        document_check._parse_document(XML, "xml", preview=True)
    document_check._parse_document(XML, "xml", preview=False)


@pytest.mark.parametrize("outcome", ["exit", "stdout", "stderr", "timeout"])
def test_parserprozess_fehler_bleiben_vertraulich(
    monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    def run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert kwargs["env"] == {}
        assert kwargs["timeout"] == 30
        assert KEY not in str(args)
        if outcome == "timeout":
            raise subprocess.TimeoutExpired("parser", 30, stderr=b"SYNTHETIC_PRIVATE_MARKER")
        return subprocess.CompletedProcess(
            args[0],
            int(outcome == "exit"),
            stdout=b"SYNTHETIC_PRIVATE_MARKER" if outcome == "stdout" else b"",
            stderr=b"SYNTHETIC_PRIVATE_MARKER" if outcome == "stderr" else b"",
        )

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="Invalid document") as error:
        check_document(XML, "xml", document_digest(XML))
    assert "SYNTHETIC_PRIVATE_MARKER" not in str(error.value)


@pytest.mark.parametrize("stdin", ["{", "[]", "null", '"private input"'])
def test_json_eingabe_muss_objekt_sein(workflow_cli: CliRunner, tmp_path: Path, stdin: str) -> None:
    cli = workflow_cli
    code, out, err = cli.run("preview", "-", "--output", str(tmp_path / "entwurf.pdf"), stdin=stdin)
    assert (code, out) == (2, "")
    assert err and "private input" not in err
    assert not cli.transport.connections


def test_versteckter_versand_benoetigt_zusaetzliche_freigabe(workflow_cli: CliRunner) -> None:
    cli = workflow_cli
    args = ("issue", "-", "--fingerprint", DIGEST, "--idempotency-key", "synthetic", "--confirm")
    payload = '{"email_to":"test@example.org"}'
    assert cli.run(*args, stdin=payload)[0] == 2
    assert not cli.transport.requests
    cli.transport.reply_json(INVOICE)
    assert cli.run(*args, "--confirm-send", stdin=payload)[0] == 0
    assert len(cli.transport.requests) == 1


def test_vertragswidrige_antworten_und_ausgegebene_schluessel_werden_abgewiesen(
    workflow_cli: CliRunner,
) -> None:
    cli = workflow_cli
    for payload in ({"status": "issued"}, ISSUER | {"has_logo": KEY}):
        cli.transport.reply_json(payload)
        code, out, err = cli.run("issuer")
        assert (code, out) == (2, "")
        assert err
    error = {"code": "forbidden", "message": KEY, "field": None, "request_id": "synthetic-id"}
    cli.transport.reply_json(error, 403)
    code, out, err = cli.run("issuer")
    assert (code, out) == (2, "")
    assert err


def test_workflow_benoetigt_keine_datenbank(workflow_cli: CliRunner) -> None:
    def fail_database(*_: object) -> None:
        pytest.fail("Workflow darf keine Datenbank öffnen")

    workflow_cli.monkeypatch.setattr("invoices.cli.engine_for", fail_database)
    assert workflow_cli.run("issuer")[0] == 0


@pytest.mark.parametrize("fingerprint,key", [("invalid", "safe"), (DIGEST, "bad\nheader")])
def test_ungueltige_header_werden_lokal_abgewiesen(
    workflow_cli: CliRunner, fingerprint: str, key: str
) -> None:
    code, out, err = workflow_cli.run(
        "issue",
        "-",
        "--fingerprint",
        fingerprint,
        "--idempotency-key",
        key,
        "--confirm",
        stdin="{}",
    )
    assert (code, out) == (2, "")
    assert err and not workflow_cli.transport.connections


@pytest.mark.parametrize("source", ["stdin", "file"])
def test_zu_grosse_utf8_eingabe_oeffnet_keine_verbindung(
    workflow_cli: CliRunner, tmp_path: Path, source: str
) -> None:
    payload = json.dumps({"text": "ü" * (128 * 1024)}, ensure_ascii=False)
    assert len(payload) < 256 * 1024 < len(payload.encode("utf-8"))
    path = tmp_path / "auftrag.json"
    path.write_text(payload, encoding="utf-8")
    code, out, err = workflow_cli.run(
        "preview",
        "-" if source == "stdin" else str(path),
        "--output",
        str(tmp_path / "entwurf.pdf"),
        stdin=payload,
    )
    assert (code, out) == (2, "")
    assert err and not workflow_cli.transport.connections


def test_schluessel_im_gueltigen_ausstellerprofil_wird_nicht_ausgegeben(
    workflow_cli: CliRunner,
) -> None:
    payload = json.loads(json.dumps(ISSUER))
    payload["profile"]["name"] = f"Beispiel {KEY} GmbH"
    IssuerView.model_validate_json(json.dumps(payload))
    workflow_cli.transport.reply_json(payload)
    code, out, err = workflow_cli.run("issuer")
    assert (code, out) == (2, "")
    assert err


def _accounting_zip(*, include_xml: bool = True, fault: str = "", prefix: str = "RE") -> bytes:
    files = {"Rechnungsuebersicht.csv": b"csv", f"Rechnungen/{prefix}-2024-000001.pdf": b"pdf"}
    if include_xml:
        files[f"XML/{prefix}-2024-000001.xml"] = b"xml"
    metadata = {
        "schema_version": "1",
        "issuer_id": INVOICE_ID,
        "include_xml": include_xml,
        "summary": {
            "period": "2024",
            "created_at": "2025-01-03T11:00:00+01:00",
            "interim": False,
            "invoice_count": 1 if fault != "count" else 2,
            "cancellation_count": 0,
            "net_cents": 100,
            "tax_cents": 19,
            "gross_cents": 119,
        },
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    out = io.BytesIO()
    with ZipFile(out, "w") as archive:
        archive.writestr("manifest.json", json.dumps(metadata))
        if fault == "extra":
            archive.writestr("other", b"unexpected")
        for name, data in files.items():
            archive.writestr(name, b"changed" if fault == "member" else data)
    return out.getvalue()


@pytest.mark.parametrize("prefix", ["RE", "FG-RE"])
def test_export_cli_checks_download_and_preserves_existing_file(workflow_cli, tmp_path, prefix):
    cli = workflow_cli
    output = tmp_path / "period.zip"
    payload = _accounting_zip(prefix=prefix)
    args = ("export", "accounting", "--period", "2024", "--include-xml", "--output", str(output))
    for expected in [0, 2]:
        cli.transport.reply(
            payload, "application/zip", headers={"content-digest": document_digest(payload)}
        )
        code, result, _ = cli.run(*args)
        assert code == expected
        if not code:
            assert json.loads(result)["sha256"] == hashlib.sha256(payload).hexdigest()
        assert output.read_bytes() == payload
        assert (
            cli.transport.last_request()[1] == "/v1/exports/accounting?period=2024&include_xml=true"
        )
    assert not output.stat().st_mode & 0o077
    cli.transport.reply_json({"items": [], "next_cursor": None})
    assert cli.run("export", "history", "--limit", "1", "--cursor", "99")[0] == 0
    assert cli.transport.last_request()[1] == "/v1/exports/accounting/history?limit=1&cursor=99"
    with ZipFile(io.BytesIO(payload)) as archive:
        cli.transport.reply_json(json.loads(archive.read("manifest.json"))["summary"])
    assert cli.run("export", "summary", "--period", "2024")[0] == 0
    assert cli.transport.last_request()[1] == "/v1/exports/accounting/summary?period=2024"


@pytest.mark.parametrize(
    "fault",
    [
        "mime",
        "truncated",
        "digest",
        "member",
        "count",
        "extra",
        "option",
        "timeout",
        "blocked",
        "key",
    ],
)
def test_failed_accounting_download_never_creates_target(workflow_cli, tmp_path, fault):
    cli = workflow_cli
    output = tmp_path / (KEY if fault == "key" else "period.zip")
    data = _accounting_zip(include_xml=fault != "option", fault=fault)
    if fault == "truncated":
        data = data[:-15]
    cli.transport.reply(
        data,
        "application/json" if fault == "mime" else "application/zip",
        headers={"content-digest": document_digest(data) if fault != "digest" else ""},
    )
    if fault == "timeout":
        cli.transport.failure = TimeoutError()
    if fault == "blocked":
        cli.transport.reply_json(
            {
                "code": "export_blocked",
                "message": "Unvollständig",
                "request_id": "r",
                "field": None,
                "issues": [{"number": "RE-2024-000001", "reason": "Fehlt"}],
            },
            409,
        )
    code, _, err = cli.run(
        "export", "accounting", "--period", "2024", "--include-xml", "--output", str(output)
    )
    assert code == 2 and not list(tmp_path.iterdir())
    if fault == "blocked":
        assert json.loads(err)["issues"][0]["number"] == "RE-2024-000001"
