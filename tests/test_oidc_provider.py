"""Exercise the local synthetic OIDC provider over HTTP."""

import base64
import http.client
import json
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from tools import oidc_test


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setattr(oidc_test, "CODES", {})
    monkeypatch.setattr(oidc_test, "TOKENS", {})
    with ThreadingHTTPServer(("127.0.0.1", 0), oidc_test.Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def request(
    port: int,
    method: str,
    path: str,
    params: dict[str, str] | None = None,
    authorization: str = "",
) -> tuple[int, str, bytes]:
    headers = {}
    if authorization:
        headers["Authorization"] = authorization
    body = None
    if params is not None:
        encoded = urlencode(params)
        if method == "GET":
            path += "?" + encoded
        else:
            body = encoded
            headers["Content-Type"] = "application/x-www-form-urlencoded"
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.getheader("Location", ""), response.read()
    finally:
        connection.close()


def authorization_params() -> dict[str, str]:
    return {
        "client_id": oidc_test.CLIENT_ID,
        "redirect_uri": oidc_test.REDIRECT_URI,
        "response_type": "code",
        "state": "synthetic-state",
        "username": "editor",
        "password": "synthetic-password",
    }


def authorization_code(port: int, username: str = "editor") -> str:
    params = authorization_params()
    params["username"] = username
    status, location, _ = request(port, "POST", "/authorize", params)
    assert status == 302
    callback = urlsplit(location)
    assert f"{callback.scheme}://{callback.netloc}{callback.path}" == oidc_test.REDIRECT_URI
    query = parse_qs(callback.query)
    assert query["state"] == ["synthetic-state"]
    return query["code"][0]


def token_params(code: str) -> dict[str, str]:
    return {
        "client_id": oidc_test.CLIENT_ID,
        "client_secret": "synthetic-client-secret",
        "grant_type": "authorization_code",
        "redirect_uri": oidc_test.REDIRECT_URI,
        "code": code,
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("client_id", "other-client"),
        ("redirect_uri", "https://other.example.invalid/callback"),
        ("response_type", "token"),
        ("state", ""),
    ],
)
def test_authorize_get_rejects_invalid_parameters(port: int, field: str, value: str) -> None:
    params = authorization_params()
    status, _, _ = request(port, "GET", "/authorize", params)
    assert status == 200
    params[field] = value
    status, _, _ = request(port, "GET", "/authorize", params)
    assert status == 400


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("client_id", "other-client"),
        ("redirect_uri", "https://other.example.invalid/callback"),
        ("response_type", "token"),
        ("state", ""),
        ("username", "unknown"),
        ("password", "incorrect"),
    ],
)
def test_authorize_post_rejects_invalid_parameters(port: int, field: str, value: str) -> None:
    params = authorization_params()
    params[field] = value
    status, _, _ = request(port, "POST", "/authorize", params)
    assert status == 403


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("client_id", "other-client"),
        ("client_secret", "incorrect"),
        ("redirect_uri", "https://other.example.invalid/callback"),
        ("grant_type", "refresh_token"),
        ("code", "unknown-code"),
    ],
)
def test_token_rejects_invalid_parameters(port: int, field: str, value: str) -> None:
    code = authorization_code(port)
    params = token_params(code)
    params[field] = value
    status, _, _ = request(port, "POST", "/token", params)
    assert status == 400
    status, _, _ = request(port, "POST", "/token", token_params(code))
    assert status == 200
    status, _, _ = request(port, "POST", "/token", token_params(code))
    assert status == 400


@pytest.mark.parametrize(("username", "subject"), list(oidc_test.USERS.items()))
def test_userinfo_uses_subject_for_authenticated_user(
    port: int, username: str, subject: str
) -> None:
    code = authorization_code(port, username)
    basic = base64.b64encode(f"{oidc_test.CLIENT_ID}:synthetic-client-secret".encode()).decode()
    params = token_params(code)
    del params["client_id"], params["client_secret"]
    status, _, data = request(port, "POST", "/token", params, "Basic " + basic)
    assert status == 200
    token = json.loads(data)["access_token"]
    status, _, data = request(port, "GET", "/userinfo", authorization="Bearer " + token)
    assert status == 200
    claims = json.loads(data)
    assert claims["sub"] == subject
    assert claims["sub"] != claims["preferred_username"]
    assert claims["sub"] != claims["id"]


@pytest.mark.parametrize("authorization", ["", "Bearer unknown-token"])
def test_userinfo_rejects_missing_or_unknown_token(port: int, authorization: str) -> None:
    status, _, _ = request(port, "GET", "/userinfo", authorization=authorization)
    assert status == 401


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_unknown_paths_are_rejected(port: int, method: str) -> None:
    status, _, _ = request(port, method, "/unknown")
    assert status == 404
