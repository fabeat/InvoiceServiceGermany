import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from invoices.api import create_app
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
        ("UI_ORIGIN", "https://office.example.org/"),
        ("UI_ORIGIN", "https://user@office.example.org"),
        ("UI_ORIGIN", "https://office.example.org?x=3"),
        ("UI_ORIGIN", "https://office.example.org:70000"),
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
