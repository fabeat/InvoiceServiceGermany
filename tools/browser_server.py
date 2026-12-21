"""Run an isolated HTTPS invoice service for the browser checks."""

import base64
import http.client
import json
import os
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

import pillow_heif
from cryptography.fernet import Fernet
from PIL import Image
from pypdf import PdfReader, PdfWriter
from sqlalchemy.orm import Session

from invoices import smtp
from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import engine_for, issue_key, migrate
from invoices.mail_contracts import SMTPChange
from invoices.mail_settings import update_settings
from invoices.persistence import create_issuer
from invoices.persistence.platforms import create_platform


def stop_server(server: subprocess.Popen[bytes]) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


def interrupted(_signum: int, _frame: object) -> None:
    raise SystemExit(1)


def browser_app():
    smtp.send = Mock(return_value="sent")
    return create_app()


def check_workflow(origin: str, folder: Path, cert: Path, token: str) -> None:
    assets = Path(".agents/skills/invoice-service-germany/assets").resolve()
    env = dict(os.environ, INVOICE_URL=origin, INVOICE_KEY=token, SSL_CERT_FILE=str(cert))
    env["INVOICE_FILE_ROOT"] = str(folder)
    for name in ("send.json", "cancellation.json"):
        (folder / name).write_bytes((assets / name).read_bytes())

    def run(*args: str | Path) -> Any:
        process = subprocess.run(
            [Path(sys.executable).with_name("invoices"), *args],
            env=env,
            cwd=folder,
            capture_output=True,
            timeout=150,
        )
        if token.encode() in process.stdout + process.stderr or process.returncode:
            raise RuntimeError(f"CLI check failed for {args[0]}")
        return json.loads(process.stdout)

    assert (
        run("issuer")["profile"]["name"]
        == json.loads(Path("examples/issuer.json").read_text())["name"]
    )
    data = folder / "invoice.json"
    payload = json.loads((assets / "invoice.json").read_bytes())
    payload["attachments"] = []
    options = []
    originals = []
    for identifier, name in (("trip", "Zug.pdf"), ("stay", "Übernachtung.pdf")):
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=300 + len(options))
        target = folder / name
        writer.write(target)
        originals.append(target.read_bytes())
        payload["attachments"].append(
            {"id": identifier, "filename": name, "description": target.stem}
        )
        options.extend(["--attachment", f"{identifier}={target}"])
    photo = folder / "Fahrkarte.HEIC"
    pillow_heif.from_pillow(Image.new("RGB", (192, 96), "teal")).save(str(photo))
    payload["attachments"].append({"id": "ticket", "filename": photo.name})
    options.extend(["--attachment", f"ticket={photo}"])
    data.write_text(json.dumps(payload))
    checked = run("check-input", "--", data)
    assert checked == {"sha256": sha256(data.read_bytes()).hexdigest()}
    options.extend(["--input-sha256", checked["sha256"]])
    assert run("check-input", "--checksum-only", "--", photo) == {
        "sha256": sha256(photo.read_bytes()).hexdigest()
    }
    preview = run("preview", data, *options, "--output", "preview.pdf")
    assert not run("list-invoices")["items"]
    issue = (
        "issue",
        data,
        *options,
        "--fingerprint",
        preview["fingerprint"],
        "--idempotency-key",
        "issue-1",
        "--confirm",
    )
    run(*issue)
    invoice = run(*issue)
    identifier = invoice["id"]
    assert run("status", identifier)["gross_cents"] == 380800
    assert len(run("list-invoices")["items"]) == 1
    for extension in ("pdf", "xml"):
        target = folder / f"invoice.{extension}"
        result = run("download", identifier, "--format", extension, "--output", target)
        assert result["sha256"] == sha256(target.read_bytes()).hexdigest()
    pdf = folder / "invoice.pdf"
    assert sha256(pdf.read_bytes()).hexdigest() == invoice["sha256"]
    xml = (folder / "invoice.xml").read_bytes()
    reader = PdfReader(pdf)
    assert dict(reader.attachments) == {"factur-x.xml": [xml]}
    assert len(reader.pages) == 4
    binaries = ET.fromstring(xml).findall(".//{*}AttachmentBinaryObject")
    assert [base64.b64decode(node.text or "", validate=True) for node in binaries[:-1]] == originals
    assert binaries[-1].attrib == {"mimeCode": "image/jpeg", "filename": "Fahrkarte.jpg"}
    with Image.open(BytesIO(base64.b64decode(binaries[-1].text or "", validate=True))) as image:
        assert image.format == "JPEG" and image.size == (192, 96)
        assert not image.getexif()
    send = ("send", identifier, folder / "send.json", "--idempotency-key", "send-1", "--confirm")
    job = run(*send)
    assert run(*send)["id"] == job["id"]
    [delivery] = run("deliveries", identifier)
    assert delivery["id"] == job["id"]
    cancel = (
        "cancel",
        identifier,
        folder / "cancellation.json",
        "--idempotency-key",
        "cancel-1",
        "--confirm",
    )
    credit = run(*cancel)
    assert run(*cancel)["id"] == credit["id"]
    assert credit["original_id"] == identifier and credit["gross_cents"] == -380800
    assert run("status", identifier)["cancellation_id"] == credit["id"]
    period = invoice["issue_date"][:4]
    summary = run("export", "summary", "--period", period)
    assert summary["invoice_count"] == 1
    target = folder / "accounting.zip"
    result = run("export", "accounting", "--period", period, "--include-xml", "--output", target)
    assert result["sha256"] == sha256(target.read_bytes()).hexdigest()
    assert run("export", "history")["items"][0]["sha256"] == result["sha256"]
    mixed = folder / "invoice-mixed.json"
    mixed.write_bytes(Path("examples/invoice-mixed.json").read_bytes())
    approval = run("preview", mixed, "--output", "mixed-preview.pdf")
    issued = run(
        "issue",
        mixed,
        "--fingerprint",
        approval["fingerprint"],
        "--idempotency-key",
        "issue-mixed",
        "--confirm",
    )
    assert issued["tax_cents"] == 24000 and issued["gross_cents"] == 194000
    print("CLI and skill workflow passed")


def main() -> None:
    signal.signal(signal.SIGTERM, interrupted)
    with tempfile.TemporaryDirectory() as work, socket.socket() as listener:
        folder = Path(work).resolve()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        origin = f"https://127.0.0.1:{port}"
        env = os.environ.copy()
        env.pop("ARCHIVE_S3_CONFIG", None)
        env.update(
            DATABASE_URL=f"sqlite:///{folder / 'invoices.sqlite'}",
            ARCHIVE_ROOT=str(folder / "archive"),
            UI_ORIGIN=origin,
            UI_PROVIDER="https://identity.example.test",
            SMTP_ENCRYPTION_KEY=Fernet.generate_key().decode(),
            SMTP_GLOBAL_CONFIG=json.dumps(
                {
                    "host": "global.example.invalid",
                    "port": 465,
                    "security": "tls",
                    "username": "test",
                    "sender": "sender@example.invalid",
                    "sender_name": "Global",
                }
            ),
            SMTP_GLOBAL_PASSWORD=secrets.token_urlsafe(24),
            UI_ENABLED="true",
            API_DOCS_ENABLED="true",
            UI_PROXY_SECRET=secrets.token_hex(32),
        )
        database = engine_for(env["DATABASE_URL"])
        try:
            migrate(database)
            with Session(database) as session, session.begin():
                profile = Issuer.model_validate_json(Path("examples/issuer.json").read_text())
                issuer = create_issuer(session, profile)
                issuer_id = str(issuer.issuer_id)
                platform_id = str(create_platform(session, "Testplattform"))
                token = None
                if sys.argv[1:] == ["--workflow"]:
                    token = issue_key(
                        session,
                        issuer.issuer_id,
                        (
                            "issuer:read",
                            "invoice:preview",
                            "invoice:issue",
                            "invoice:read",
                            "invoice:send",
                            "invoice:cancel",
                        ),
                    )
            if token:
                with patch.dict(os.environ, env):
                    update_settings(
                        database, issuer.issuer_id, SMTPChange(mode="global", version=1)
                    )
        finally:
            database.dispose()
        env["UI_ACCESS"] = json.dumps(
            [
                {
                    "provider": env["UI_PROVIDER"],
                    "sub": "browser",
                    "issuer_id": issuer_id,
                    "role": "editor",
                    "manage_issuer": True,
                    "manage_archive": True,
                    "manage_smtp": True,
                    "send_invoice": True,
                },
                {
                    "provider": env["UI_PROVIDER"],
                    "sub": "admin",
                    "platform_id": platform_id,
                    "role": "admin",
                },
            ]
        )
        key = folder / "local.key"
        cert = folder / "local.crt"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-days",
                "1",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "tools.browser_server:browser_app",
                "--factory",
                "--no-access-log",
                "--fd",
                str(listener.fileno()),
                "--ssl-keyfile",
                str(key),
                "--ssl-certfile",
                str(cert),
            ],
            env=env,
            pass_fds=(listener.fileno(),),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            context = ssl.create_default_context(cafile=str(cert))
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and server.poll() is None:
                connection = http.client.HTTPSConnection(
                    "127.0.0.1", port, context=context, timeout=1
                )
                try:
                    connection.request(
                        "GET",
                        "/ui/",
                        headers={
                            "Remote-Sub": "browser",
                            "X-UI-Proxy-Secret": env["UI_PROXY_SECRET"],
                        },
                    )
                    if connection.getresponse().status == 200:
                        break
                except OSError, http.client.HTTPException:
                    pass
                finally:
                    connection.close()
                time.sleep(0.1)
            else:
                raise RuntimeError("The local browser test server did not start")
            if token:
                check_workflow(origin, folder, cert, token)
                return
            print(json.dumps({"origin": origin, "secret": env["UI_PROXY_SECRET"]}), flush=True)
            # The parent closes stdin when the browser checks finish or the process exits.
            sys.stdin.buffer.read()
        finally:
            stop_server(server)


if __name__ == "__main__":
    main()
