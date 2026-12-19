from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from invoices.api import create_app
from invoices.database import engine_for


@pytest.mark.parametrize("setting", [None, "false", "true"])
def test_dokumentationsseiten_sind_optional_und_lokal(setting, monkeypatch, tmp_path: Path):
    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    monkeypatch.setenv("UI_ENABLED", "false")
    if setting:
        monkeypatch.setenv("API_DOCS_ENABLED", setting)
    engine = engine_for("sqlite://")
    app = create_app(engine, archive_root=tmp_path)
    client = TestClient(app)
    try:
        assert client.get("/openapi.json").json() == app.openapi()
        assert all(path.startswith("/v1/") for path in app.openapi()["paths"])
        assert client.get("/v1/issuer").status_code == 401
        assert client.get("/ui/").status_code == 404
        assert client.get("/docs/locale.js").status_code == (200 if setting == "true" else 404)
        for path in ("/docs", "/redoc"):
            response = client.get(path)
            if setting != "true":
                assert response.status_code == 404
                continue
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert "connect-src 'self'" in response.headers["content-security-policy"]
            assert "https://" not in response.text
            assert '<script src="./docs/locale.js" defer>' in response.text
            assert '<html lang="de">' in response.text
            assert "./openapi.json" in response.text
            if path == "/docs":
                assert '"validatorUrl": null' in response.text
                assert '"persistAuthorization": false' in response.text
                nonce = response.text.split('<script nonce="')[1].split('"')[0]
                assert f"'nonce-{nonce}'" in response.headers["content-security-policy"]
                assert nonce not in client.get(path).text
        for asset in (
            "swagger-ui.css",
            "swagger-ui-bundle.js",
            "redoc.standalone.js",
            "favicon.png",
        ):
            response = client.get(f"/docs/assets/{asset}")
            assert response.status_code == (200 if setting == "true" else 404)
    finally:
        client.close()
        engine.dispose()


def test_ungueltiger_dokumentationsschalter_scheitert(monkeypatch, tmp_path):
    monkeypatch.setenv("API_DOCS_ENABLED", "yes")
    with pytest.raises(ValueError, match="API_DOCS_ENABLED"):
        create_app(engine_for("sqlite://"), archive_root=tmp_path)
