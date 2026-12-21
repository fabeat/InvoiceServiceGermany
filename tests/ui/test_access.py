import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from starlette.requests import Request

from invoices.api import create_app
from invoices.errors import Problem
from invoices.ui.access import ui_access


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    provider = "https://id.example.org"
    env = {
        "UI_ENABLED": "true",
        "UI_PROXY_SECRET": "a" * 64,
        "UI_ORIGIN": "https://office.example.org",
        "UI_PROVIDER": provider,
        "UI_ACCESS": json.dumps(
            [{"provider": provider, "sub": "x", "issuer_id": str(uuid4()), "role": "viewer"}]
        ),
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("UI_ENABLED", "yes"),
        ("UI_ORIGIN", "http://office.example.org"),
        ("UI_ORIGIN", "httpſ://office.example.org"),
        ("UI_ORIGIN", "https://office.example.org/"),
        ("UI_ORIGIN", "https://user@office.example.org"),
        ("UI_ORIGIN", "https://office.example.org?x=3"),
        ("UI_ORIGIN", "https://office.example.org:70000"),
        ("UI_ORIGIN", "https://office.example.org:0"),
        ("UI_ORIGIN", "https://office.example.org#"),
        ("UI_ORIGIN", "https://office..example.org"),
        ("UI_ORIGIN", "https://-office.example.org"),
        ("UI_ORIGIN", "https://office.example.org\\@evil.example"),
        ("UI_PROXY_SECRET", "short"),
        ("UI_PROVIDER", ""),
        ("UI_ACCESS", "malformed"),
    ],
)
def test_unsichere_konfiguration_scheitert(settings, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError) as error:
        ui_access()
    assert settings["UI_PROXY_SECRET"] not in str(error.value)


def test_unbekannter_aussteller_wird_nicht_angelegt(engine: Engine, settings):
    with TestClient(create_app(engine), base_url=settings["UI_ORIGIN"]) as client:
        headers = {"Remote-Sub": "x", "X-UI-Proxy-Secret": settings["UI_PROXY_SECRET"]}
        response = client.get("/ui/", headers=headers)
        assert response.status_code == 403
        assert response.json()["code"] == "ui_forbidden"
        assert not any(
            path.startswith("/ui") for path in client.get("/openapi.json").json()["paths"]
        )


@pytest.mark.parametrize(
    ("configured", "canonical", "host"),
    [
        ("https://Office.Example.ORG", "https://office.example.org", "office.example.org"),
        ("https://Office.Example.ORG:443", "https://office.example.org", "office.example.org"),
        ("https://Office.Example.ORG:443", "https://office.example.org", "office.example.org:443"),
        (
            "https://Office.Example.ORG:8443",
            "https://office.example.org:8443",
            "office.example.org:8443",
        ),
        (
            "https://Office.Example.ORG:08443",
            "https://office.example.org:8443",
            "office.example.org:8443",
        ),
        (
            "https://Office.Example.ORG:08443",
            "https://office.example.org:8443",
            "office.example.org:08443",
        ),
    ],
)
def test_ursprung_wird_kanonisiert_und_host_bleibt_gebunden(
    settings, monkeypatch, configured, canonical, host
):
    monkeypatch.setenv("UI_ORIGIN", configured)
    grants = json.loads(settings["UI_ACCESS"])
    grants[0]["role"] = "editor"
    monkeypatch.setenv("UI_ACCESS", json.dumps(grants))
    access = ui_access()
    assert access is not None and access.origin == canonical

    def request(host_header: str, origin: str | None = None, csrf: str | None = None) -> Request:
        headers = [
            (b"host", host_header.encode()),
            (b"remote-sub", b"x"),
            (b"x-ui-proxy-secret", settings["UI_PROXY_SECRET"].encode()),
        ]
        if origin is not None and csrf is not None:
            headers.extend(
                [
                    (b"origin", origin.encode()),
                    (b"x-csrf-token", csrf.encode()),
                    (b"content-type", b"application/json"),
                ]
            )
        return Request(
            {
                "type": "http",
                "method": "POST" if origin is not None else "GET",
                "headers": headers,
            }
        )

    grant = access.authorize(request(host))
    assert grant.sub == "x"
    assert access.authorize(request(host.upper())).sub == "x"
    token = access.token(grant)
    assert access.authorize(request(host, canonical, token)) == grant
    for bad_origin in (
        "https://attacker.example.org",
        canonical + ":1234",
        canonical.upper(),
        canonical + "/",
        "null",
    ):
        with pytest.raises(Problem):
            access.authorize(request(host, bad_origin, token))
    for bad_host in (
        host + ":1234",
        "attacker.example.org",
        host + ".attacker.example.org",
        "office.example.org:444",
        "office.example.org:",
        "office.example.org:0",
        "office.example.org:65536",
        "office.example.org:000443",
        "office.example.org ",
        "office.example.org@attacker.example.org",
        "office.example.org/path",
        "office.example.org?query",
        "office.example.org,attacker.example.org",
        "office.example.org\\attacker.example.org",
        "office..example.org",
        "öffice.example.org",
    ):
        with pytest.raises(Problem):
            access.authorize(request(bad_host, canonical, token))
    for header in (b"host", b"origin"):
        duplicate = request(host, canonical, token)
        duplicate.scope["headers"].append((header, b"untrusted.example.org"))
        with pytest.raises(Problem):
            access.authorize(duplicate)
    with pytest.raises(Problem) as error:
        access.authorize(request("attacker.example.org"))
    assert error.value.status == 403


@pytest.mark.parametrize(
    ("role", "permission"),
    [
        ("viewer", True),
        ("editor", "true"),
        ("editor", "false"),
        ("editor", 0),
        ("editor", 1),
        ("editor", None),
    ],
)
def test_profilrecht_nur_explizit_fuer_editoren(settings, monkeypatch, role, permission):
    grants = json.loads(settings["UI_ACCESS"])
    grants[0].update(role=role, manage_issuer=permission)
    monkeypatch.setenv("UI_ACCESS", json.dumps(grants))
    with pytest.raises(ValueError):
        ui_access()


def test_profilrecht_invalidiert_fruehere_csrf_nachweise(settings, monkeypatch):
    grants = json.loads(settings["UI_ACCESS"])
    grants[0]["role"] = "editor"
    monkeypatch.setenv("UI_ACCESS", json.dumps(grants))
    original = ui_access()
    assert original is not None
    grant = original.grants["x"]
    assert grant.role == "editor"
    assert grant.manage_issuer is False
    token = original.token(grant)
    grants[0]["manage_issuer"] = True
    monkeypatch.setenv("UI_ACCESS", json.dumps(grants))
    updated = ui_access()
    assert updated is not None
    assert updated.token(updated.grants["x"], token.rsplit(".", 1)[0]) != token
