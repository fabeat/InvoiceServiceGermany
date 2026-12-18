"""Local OAuth authorization server for the isolated Compose test only."""

import base64
import hmac
import http.client
import json
import os
import secrets
import sys
import time
from email.utils import parsedate_to_datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

CLIENT_ID = "synthetic-client"
REDIRECT_URI = "https://login.isg.localhost/api/oauth/callback/synthetic"
USERS = {"editor": "synthetic-editor-sub", "foreign": "synthetic-foreign-sub"}
CODES: dict[str, str] = {}
TOKENS: dict[str, str] = {}


def value(params: dict[str, list[str]], name: str) -> str:
    values = params.get(name, [])
    return values[0] if len(values) == 1 else ""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def reply(self, status: int, data: bytes = b"", **headers: str) -> None:
        self.send_response(status)
        for name, val in headers.items():
            self.send_header(name.replace("_", "-"), val)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/authorize":
            params = parse_qs(url.query)
            if (
                value(params, "client_id") != CLIENT_ID
                or value(params, "redirect_uri") != REDIRECT_URI
                or value(params, "response_type") != "code"
                or not value(params, "state")
            ):
                self.reply(400)
                return
            self.reply(200, b"Synthetic account selection", Content_Type="text/plain")
        elif url.path == "/userinfo":
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            sub = TOKENS.get(token)
            if not sub:
                self.reply(401)
                return
            body = json.dumps(
                {
                    "sub": sub,
                    "id": "different-id",
                    "preferred_username": "different-username",
                    "name": "Different Name",
                    "email": sub + "@example.invalid",
                    "email_verified": True,
                }
            ).encode()
            self.reply(200, body, Content_Type="application/json")
        else:
            self.reply(404)

    def do_POST(self) -> None:
        url = urlsplit(self.path)
        params = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
        if url.path == "/authorize":
            user = USERS.get(value(params, "username"))
            if (
                not user
                or value(params, "password") != "synthetic-password"
                or value(params, "client_id") != CLIENT_ID
                or value(params, "redirect_uri") != REDIRECT_URI
                or value(params, "response_type") != "code"
                or not value(params, "state")
            ):
                self.reply(403)
                return
            code = secrets.token_urlsafe(32)
            CODES[code] = user
            location = (
                REDIRECT_URI + "?" + urlencode({"code": code, "state": value(params, "state")})
            )
            self.reply(302, Location=location)
        elif url.path == "/token":
            auth = self.headers.get("Authorization", "")
            expected = (
                "Basic "
                + base64.b64encode(
                    (CLIENT_ID + ":" + os.environ["OIDC_CLIENT_SECRET"]).encode()
                ).decode()
            )
            valid_client = hmac.compare_digest(auth, expected) or (
                value(params, "client_id") == CLIENT_ID
                and hmac.compare_digest(
                    value(params, "client_secret"), os.environ["OIDC_CLIENT_SECRET"]
                )
            )
            if (
                not valid_client
                or value(params, "grant_type") != "authorization_code"
                or value(params, "redirect_uri") != REDIRECT_URI
            ):
                self.reply(400)
                return
            sub = CODES.pop(value(params, "code"), None)
            if not sub:
                self.reply(400)
                return
            token = secrets.token_urlsafe(32)
            TOKENS[token] = sub
            body = json.dumps(
                {"access_token": token, "token_type": "Bearer", "expires_in": 300}
            ).encode()
            self.reply(200, body, Content_Type="application/json")
        else:
            self.reply(404)


def login(account: str, ui_port: str) -> dict[str, str]:
    """Follow the OAuth flow inside the private network without exposing cookies to logs."""
    cookies: dict[str, str] = {}
    protected_cookies: dict[str, str] = {}

    def exchange(
        host: str,
        port: int,
        path: str,
        method: str = "GET",
        body: str | None = None,
        headers: dict[str, str] | None = None,
        protected_only: bool = False,
    ) -> tuple[int, dict[str, str], bytes]:
        outgoing = dict(headers or {})
        if host == "tinyauth":
            outgoing.update({"Host": "login.isg.localhost", "X-Forwarded-Proto": "https"})
            selected = protected_cookies if protected_only else cookies
            if selected:
                outgoing["Cookie"] = "; ".join(f"{key}={val}" for key, val in selected.items())
        if body is not None:
            outgoing["Content-Type"] = "application/x-www-form-urlencoded"
        connection = http.client.HTTPConnection(host, port, timeout=15)
        try:
            connection.request(method, path, body, outgoing)
            response = connection.getresponse()
            data = response.read()
            if host == "tinyauth":
                for name, val in response.getheaders():
                    if name.lower() == "set-cookie":
                        parsed = SimpleCookie()
                        parsed.load(val)
                        for key, morsel in parsed.items():
                            cookies.pop(key, None)
                            protected_cookies.pop(key, None)
                            expired = (
                                not morsel.value
                                or (morsel["max-age"] and int(morsel["max-age"]) <= 0)
                                or (
                                    morsel["expires"]
                                    and parsedate_to_datetime(morsel["expires"]).timestamp()
                                    <= time.time()
                                )
                            )
                            if expired:
                                continue
                            cookies[key] = morsel.value
                            if (
                                morsel["secure"]
                                and morsel["httponly"]
                                and morsel["samesite"].lower() in {"lax", "strict"}
                            ):
                                protected_cookies[key] = morsel.value
            return response.status, {key.lower(): val for key, val in response.getheaders()}, data
        finally:
            connection.close()

    status, _, data = exchange("tinyauth", 3000, "/api/oauth/url/synthetic")
    if status != 200:
        raise RuntimeError(f"OAuth start failed: {status}")
    authorization = urlsplit(json.loads(data)["url"])
    if (
        authorization.scheme != "http"
        or authorization.netloc != "oidc:8000"
        or authorization.path != "/authorize"
    ):
        raise RuntimeError("Unexpected authorization endpoint")
    params = parse_qs(authorization.query)
    params.update({"username": [account], "password": ["synthetic-password"]})
    body = urlencode(params, doseq=True)
    status, headers, _ = exchange("oidc", 8000, "/authorize", "POST", body)
    if status != 302:
        raise RuntimeError(f"Authorization failed: {status}")
    callback = urlsplit(headers["location"])
    if f"{callback.scheme}://{callback.netloc}{callback.path}" != REDIRECT_URI:
        raise RuntimeError("Unexpected callback endpoint")
    status, _, _ = exchange("tinyauth", 3000, callback.path + "?" + callback.query)
    if status not in (200, 302, 303, 307) or not protected_cookies:
        raise RuntimeError(f"OAuth callback or protected cookie failed: {status}")
    status, headers, _ = exchange(
        "tinyauth",
        3000,
        "/api/auth/caddy",
        headers={
            "X-Forwarded-Host": f"invoices.isg.localhost:{ui_port}",
            "X-Forwarded-Uri": "/ui/",
            "X-Forwarded-Method": "GET",
        },
        protected_only=True,
    )
    if status != 200 or headers.get("remote-sub") != USERS[account] or not protected_cookies:
        raise RuntimeError(f"Unexpected authenticated subject or status: {status}")
    return {
        "cookie": "; ".join(f"{key}={val}" for key, val in protected_cookies.items()),
        "sub": headers["remote-sub"],
    }


if __name__ == "__main__" and len(sys.argv) > 1:
    print(json.dumps(login(sys.argv[1], sys.argv[2])))
elif __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
