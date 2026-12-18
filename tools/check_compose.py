"""Exercise both Compose entry points using isolated, disposable data."""

import http.client
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import time
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

HOST = "invoices.isg.localhost"
PROVIDER = "https://id.isg.localhost"
PROJECT = "isg-check-" + secrets.token_hex(8)
PAYLOAD = Path("examples/invoice.json").read_bytes()


def port() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def compose(env: dict[str, str], *args: str) -> bytes:
    files = ["-f", "compose.yaml"]
    if "UI_ACCESS" in env:
        files += ["-f", "compose.ui.yaml", "-f", "tools/compose.auth-test.yaml"]
    return subprocess.run(
        ["docker", "compose", "--env-file", "/dev/null", "-p", PROJECT, *files, *args],
        env=env,
        check=True,
        stdout=subprocess.PIPE,
    ).stdout


class LocalTLS(http.client.HTTPConnection):
    def __init__(self, port: int, ca: Path):
        super().__init__(HOST, port, timeout=60)
        self.context = ssl.create_default_context(cafile=str(ca))

    def connect(self) -> None:
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=30)
        self.sock = self.context.wrap_socket(sock, server_hostname=HOST)


def request(
    connection: http.client.HTTPConnection,
    path: str,
    expected: tuple[int, ...] = (200,),
    headers: dict[str, str] | None = None,
    payload: bytes | None = None,
) -> tuple[http.client.HTTPResponse, bytes]:
    outgoing = dict(headers or {})
    if payload is not None:
        outgoing["Content-Type"] = "application/json"
    try:
        connection.request("POST" if payload is not None else "GET", path, payload, outgoing)
        response = connection.getresponse()
        data = response.read()
        if response.status not in expected:
            raise RuntimeError(f"Unexpected status for {path}: {response.status}")
        return response, data
    finally:
        connection.close()


def wait_for_service(
    connection: http.client.HTTPConnection, path: str, expected: tuple[int, ...]
) -> None:
    for _ in range(60):
        try:
            request(connection, path, expected)
            return
        except OSError, http.client.HTTPException, RuntimeError:
            time.sleep(0.5)
    raise RuntimeError("Service did not become ready")


def issuer(env: dict[str, str]) -> str:
    result = compose(env, "exec", "-T", "api", "invoices", "create-issuer", "examples/issuer.json")
    return json.loads(result)["issuer_id"]


def verify(env: dict[str, str], folder: Path) -> None:
    compose(env, "up", "--build", "-d", "--wait", "--wait-timeout", "120")
    api = http.client.HTTPConnection("127.0.0.1", int(env["API_PORT"]), timeout=120)
    request(api, "/ui/", (404,))
    request(api, "/ui/app.js", (404,))
    request(api, "/v1/issuer", (401,))
    owner = issuer(env)
    other = issuer(env)
    key = json.loads(
        compose(
            env,
            "exec",
            "-T",
            "api",
            "invoices",
            "create-key",
            owner,
            "--scope",
            "invoice:preview",
            "--scope",
            "invoice:issue",
            "--scope",
            "invoice:read",
        )
    )["key"]
    compose(
        env,
        "exec",
        "-T",
        "api",
        "python",
        "-I",
        "-c",
        "from io import BytesIO; from PIL import Image; import pillow_heif; "
        "from invoices.documents.photos import prepare_image; "
        "buf = BytesIO(); pillow_heif.from_pillow(Image.new('RGB', (96, 64))).save(buf); "
        "jpg, page = prepare_image(buf.getvalue(), 'image/heic', False); "
        "assert Image.open(BytesIO(jpg)).format == 'JPEG' and Image.open(BytesIO(page)).size == (96, 64)",
    )
    auth = {"X-API-Key": key}
    preview, _ = request(api, "/v1/invoices/preview", headers=auth, payload=PAYLOAD)
    fingerprint = preview.headers["X-Preview-Fingerprint"]
    _, body = request(
        api,
        "/v1/invoices",
        headers=auth | {"Idempotency-Key": "compose-check", "X-Preview-Fingerprint": fingerprint},
        payload=PAYLOAD,
    )
    invoice = json.loads(body)
    assert invoice["status"] == "issued" and invoice["gross_cents"] == 380800
    suffix = f"/invoices/{invoice['id']}/pdf"
    _, pdf = request(api, "/v1" + suffix, headers=auth)
    assert sha256(pdf).hexdigest() == invoice["sha256"]
    compose(env, "down")
    print("API-only issuance and validation passed", flush=True)
    env["UI_ACCESS"] = json.dumps(
        [
            dict(provider=PROVIDER, sub="synthetic-editor-sub", issuer_id=owner, role="editor"),
            dict(provider=PROVIDER, sub="synthetic-foreign-sub", issuer_id=other, role="viewer"),
        ]
    )
    compose(env, "up", "-d", "--wait", "--wait-timeout", "120")
    compose(env, "exec", "-T", "api", "invoices", "check-db")
    publishers = json.loads(compose(env, "ps", "--format", "json", "api")).get("Publishers")
    assert not any(item["PublishedPort"] for item in publishers or [])
    wait_for_service(api, "/v1/issuer", (401,))
    assert request(api, "/v1" + suffix, headers=auth)[1] == pdf
    forged = {
        "Remote-Sub": "synthetic-editor-sub",
        "X-UI-Proxy-Secret": "forged",
        "X-API-Key": "forged",
    }
    request(api, "/ui/", (404,), forged)
    ca = folder / "root.crt"
    for _ in range(60):
        try:
            compose(env, "cp", "proxy:/data/caddy/pki/authorities/local/root.crt", str(ca))
            if ca.stat().st_size:
                break
        except subprocess.CalledProcessError, FileNotFoundError:
            pass
        time.sleep(0.5)
    else:
        raise RuntimeError("Caddy test CA did not become available")
    ui = LocalTLS(int(env["UI_PORT"]), ca)
    wait_for_service(ui, "/ui/", (302, 303, 307, 401, 403))
    response, _ = request(ui, "/ui/", (302, 303, 307, 401, 403), forged)
    if response.status < 400:
        assert response.headers["Location"].startswith("https://login.isg.localhost/")
    request(ui, "/v1/issuer", (404,))
    print("Real Tinyauth rejected a forged identity", flush=True)

    def login(account: str, expected_sub: str) -> dict[str, str]:
        result = json.loads(
            compose(
                env, "exec", "-T", "oidc", "python", "/app/oidc_test.py", account, env["UI_PORT"]
            )
        )
        assert result["sub"] == expected_sub and result["cookie"]
        return {"Cookie": result["cookie"]}

    editor = login("editor", "synthetic-editor-sub")
    foreign = login("foreign", "synthetic-foreign-sub")
    request(ui, "/ui/new", (403,), foreign)
    _, html = request(ui, "/ui/new", headers=editor | forged)
    assert key.encode() not in html and env["UI_PROXY_SECRET"].encode() not in html
    csrf = re.search(rb'name="csrf-token" content="([^"]+)"', html)
    assert csrf is not None
    headers = editor | {"Origin": f"https://{HOST}:{env['UI_PORT']}"}
    request(ui, "/ui/preview", (403,), headers, PAYLOAD)
    headers["X-CSRF-Token"] = csrf[1].decode()
    request(ui, "/ui/preview", (403,), headers | {"Origin": "https://foreign.invalid"}, PAYLOAD)
    request(ui, "/ui/preview", (403,), headers | foreign, PAYLOAD)
    ui_preview, _ = request(ui, "/ui/preview", headers=headers, payload=PAYLOAD)
    assert ui_preview.headers["X-Preview-Fingerprint"] == fingerprint
    assert request(ui, "/ui" + suffix, headers=editor)[1] == pdf
    request(ui, "/ui" + suffix, (404,), foreign)
    request(ui, "/ui" + suffix, (404,), foreign | {"Remote-Sub": "synthetic-editor-sub"})
    print("Persistent originals, OAuth login, CSRF and account isolation passed")


def main() -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        in {"HOME", "PATH", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "XDG_RUNTIME_DIR"}
    }
    env.update(
        API_PORT=port(),
        UI_PORT=port(),
        UI_HOST=HOST,
        AUTH_NETWORK=PROJECT + "-auth",
        UI_PROVIDER=PROVIDER,
        OIDC_CLIENT_SECRET=secrets.token_hex(32),
        UI_PROXY_SECRET=secrets.token_hex(32),
    )
    with TemporaryDirectory() as folder:
        try:
            verify(env, Path(folder))
        finally:
            compose(env, "down", "--volumes", "--rmi", "local")


if __name__ == "__main__":
    main()
