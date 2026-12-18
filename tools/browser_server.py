"""Run an isolated HTTPS invoice service for the browser checks."""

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
from pathlib import Path
from unittest.mock import Mock

from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from invoices import smtp
from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import engine_for, migrate
from invoices.persistence import create_issuer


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
            UI_PROXY_SECRET=secrets.token_hex(32),
        )
        database = engine_for(env["DATABASE_URL"])
        try:
            migrate(database)
            with Session(database) as session, session.begin():
                profile = Issuer.model_validate_json(Path("examples/issuer.json").read_text())
                issuer = create_issuer(session, profile)
                issuer_id = str(issuer.issuer_id)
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
                }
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
            print(json.dumps({"origin": origin, "secret": env["UI_PROXY_SECRET"]}), flush=True)
            # The parent closes stdin when the browser checks finish or the process exits.
            sys.stdin.buffer.read()
        finally:
            stop_server(server)


if __name__ == "__main__":
    main()
