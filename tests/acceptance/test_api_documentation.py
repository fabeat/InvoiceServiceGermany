"""Check the generated public REST contract against the running application."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from pydantic import BaseModel
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, engine_for, issue_key
from invoices.persistence import Base, create_issuer


@pytest.fixture
def public_api(
    tmp_path: Path, examples: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FastAPI, TestClient, dict[str, str]]]:
    monkeypatch.setenv("UI_ENABLED", "false")
    engine = engine_for(f"sqlite:///{tmp_path / 'documentation.db'}")
    try:
        Base.metadata.create_all(engine)
        profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        with Session(engine) as session, session.begin():
            issuer = create_issuer(session, profile)
            tokens = {scope: issue_key(session, issuer.issuer_id, (scope,)) for scope in SCOPES}
        app = create_app(engine, archive_root=tmp_path)
        # Without a context manager TestClient does not start background workers.
        with_client = TestClient(app)
        try:
            yield app, with_client, tokens
        finally:
            with_client.close()
    finally:
        engine.dispose()


def operations(schema: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            yield path, method, operation


def public_models(base: type[BaseModel] = BaseModel) -> Iterator[type[BaseModel]]:
    for model in base.__subclasses__():
        if model.__module__.startswith("invoices."):
            yield model
            yield from public_models(model)


def test_rest_dokumentation_beschreibt_alle_oeffentlichen_operationen(public_api) -> None:
    app, _, _ = public_api
    schema = app.openapi()
    scheme = schema["components"]["securitySchemes"]["APIKeyHeader"]
    assert (scheme["type"], scheme["in"], scheme["name"]) == ("apiKey", "header", "X-API-Key")
    for path, method, operation in operations(schema):
        assert path.startswith("/v1/"), path
        summary = operation.get("summary", "").strip()
        suffix = re.sub(r"\W", "_", path) + "_" + method
        operation_id = operation.get("operationId", "")
        default_title = operation_id.removesuffix(suffix).replace("_", " ").title()
        assert summary and summary != default_title, (method, path)
        assert operation.get("description", "").strip(), (method, path)
        assert operation.get("tags") and all(tag.strip() for tag in operation["tags"])
        assert operation.get("x-required-scope") in SCOPES, (method, path)
        assert operation.get("security") == [{"APIKeyHeader": []}], (method, path)
        for parameter in operation.get("parameters", []):
            assert parameter.get("description", "").strip(), (method, path, parameter["name"])


def test_rest_schemata_beschreiben_alle_felder(public_api) -> None:
    app, _, _ = public_api
    schemas = app.openapi()["components"]["schemas"]
    for name, schema in schemas.items():
        for field, definition in schema.get("properties", {}).items():
            assert definition.get("description", "").strip(), (name, field)


def test_json_beispiele_entsprechen_schema_und_anforderungsmodell(public_api) -> None:
    app, _, _ = public_api
    schema = app.openapi()
    for path, method, operation in operations(schema):
        content = operation.get("requestBody", {}).get("content", {})
        if "application/json" not in content:
            continue
        media = content["application/json"]
        assert "example" in media, (method, path)
        example = media["example"]
        # Resolve the OpenAPI references locally, without any network retrieval.
        local_schema = {**media["schema"], "components": schema["components"]}
        Draft202012Validator(local_schema).validate(example)
        name = media["schema"]["$ref"].rsplit("/", 1)[-1]
        models = [model for model in public_models() if model.__name__ == name]
        assert len(models) == 1, (method, path)
        models[0].model_validate_json(json.dumps(example))


def test_dokumentierte_rechte_entsprechen_http_zugriff(public_api) -> None:
    app, client, tokens = public_api
    for path, method, operation in operations(app.openapi()):
        url = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000001", path)
        if any(param["name"] == "period" for param in operation.get("parameters", [])):
            url += "?period=2024-Q1"
        # Missing mandatory headers and incomplete bodies prevent any mutation.
        body = {"json": {}} if method in {"post", "put", "patch"} else {}
        assert client.request(method, url, **body).status_code == 401, (method, path)
        for scope, token in tokens.items():
            if scope == operation["x-required-scope"] and method != "get":
                continue
            response = client.request(method, url, headers={"X-API-Key": token}, **body)
            if scope == operation["x-required-scope"]:
                assert response.status_code in (200, 404), (method, path, scope)
            else:
                assert response.status_code == 403, (method, path, scope, response.status_code)
