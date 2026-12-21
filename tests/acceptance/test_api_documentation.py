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
from invoices.database import PLATFORM_SCOPES, SCOPES, engine_for, issue_key, issue_platform_key
from invoices.persistence import Base, create_issuer
from invoices.persistence.platforms import create_platform


@pytest.fixture
def public_api(
    tmp_path: Path, examples: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FastAPI, TestClient, dict[str, dict[str, str]]]]:
    monkeypatch.setenv("UI_ENABLED", "false")
    engine = engine_for(f"sqlite:///{tmp_path / 'documentation.db'}")
    try:
        Base.metadata.create_all(engine)
        profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        with Session(engine) as session, session.begin():
            issuer = create_issuer(session, profile)
            platform = create_platform(session, "Dokumentationsplattform")
            tokens = {
                "issuer": {
                    scope: issue_key(session, issuer.issuer_id, (scope,)) for scope in SCOPES
                },
                "platform": {
                    scope: issue_platform_key(session, platform, (scope,))
                    for scope in PLATFORM_SCOPES
                },
            }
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
        scopes = PLATFORM_SCOPES if path.startswith("/v1/issuers") else SCOPES
        assert operation.get("x-required-scope") in scopes, (method, path)
        assert operation.get("security") == [{"APIKeyHeader": []}], (method, path)
        for parameter in operation.get("parameters", []):
            assert parameter.get("description", "").strip(), (method, path, parameter["name"])


def test_plattformoperationen_beschreiben_dieselben_rechte_wie_ausstelleroperationen(
    public_api,
) -> None:
    app, _, _ = public_api
    schema = app.openapi()
    paths = schema["paths"]
    assert paths["/v1/issuers"]["get"]["x-required-scope"] == "issuer:read"
    assert paths["/v1/issuers"]["post"]["x-required-scope"] == "issuer:create"
    for path, methods in paths.items():
        if path == "/v1/issuer" or path.startswith("/v1/issuer/"):
            platform_path = "/v1/issuers/{external_id}" + path.removeprefix("/v1/issuer")
        elif path.startswith(("/v1/invoices", "/v1/drafts")) or path.startswith(
            "/v1/exports/accounting"
        ):
            platform_path = "/v1/issuers/{external_id}" + path.removeprefix("/v1")
        else:
            continue
        assert platform_path in paths, (path, platform_path)
        for method, operation in methods.items():
            assert (
                paths[platform_path][method]["x-required-scope"] == operation["x-required-scope"]
            ), (
                method,
                path,
            )


def test_profil_und_logo_nennen_die_passende_versionsquelle(public_api) -> None:
    app, _, _ = public_api
    paths = app.openapi()["paths"]
    for path, method, source in (
        ("/v1/issuer", "patch", "/v1/issuer"),
        ("/v1/issuer/logo", "put", "/v1/issuer"),
        ("/v1/issuers/{external_id}", "patch", "/v1/issuers/{external_id}"),
        ("/v1/issuers/{external_id}/logo", "put", "/v1/issuers/{external_id}"),
    ):
        parameters = [
            parameter
            for parameter in paths[path][method]["parameters"]
            if parameter["in"] == "header" and parameter["name"] == "X-Issuer-Version"
        ]
        assert len(parameters) == 1, (method, path)
        parameter = parameters[0]
        assert parameter["required"] is True
        assert parameter["schema"]["type"] == "integer"
        assert parameter["schema"]["minimum"] == 1
        assert re.findall(r"\bGET\s+(/[^\s`.,;:)]+)", parameter["description"]) == [source], (
            method,
            path,
        )


def test_ausstelleranlage_dokumentiert_die_tatsaechliche_location(public_api) -> None:
    app, client, tokens = public_api
    operation = app.openapi()["paths"]["/v1/issuers"]["post"]
    header = operation["responses"]["201"]["headers"]["Location"]
    assert header["schema"]["type"] == "string"
    assert "relativ" in header["description"].lower()
    assert "profil" in header["description"].lower()
    registration = operation["requestBody"]["content"]["application/json"]["example"]
    response = client.post(
        "/v1/issuers",
        headers={"X-API-Key": tokens["platform"]["issuer:create"]},
        json=registration,
    )
    assert response.status_code == 201, response.text
    location = response.headers["Location"]
    assert location == f"/v1/issuers/{registration['external_id']}"
    Draft202012Validator(header["schema"]).validate(location)
    profile = client.get(location, headers={"X-API-Key": tokens["platform"]["issuer:read"]})
    assert profile.status_code == 200, profile.text
    assert profile.json()["profile"]["name"] == registration["name"]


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
        platform = path.startswith("/v1/issuers")
        correct_type = "platform" if platform else "issuer"
        url = re.sub(
            r"\{([^}]+)\}",
            lambda match: (
                "firm_123" if match[1] == "external_id" else "00000000-0000-0000-0000-000000000001"
            ),
            path,
        )
        if any(param["name"] == "period" for param in operation.get("parameters", [])):
            url += "?period=2024-Q1"
        # Missing mandatory headers and incomplete bodies prevent any mutation.
        body = {"json": {}} if method in {"post", "put", "patch"} else {}
        assert client.request(method, url, **body).status_code == 401, (method, path)
        assert (
            client.request(method, url, headers={"X-API-Key": "ungueltig"}, **body).status_code
            == 401
        )
        for key_type, scoped_tokens in tokens.items():
            for scope, token in scoped_tokens.items():
                authorized = key_type == correct_type and scope == operation["x-required-scope"]
                if authorized and method != "get":
                    continue
                response = client.request(method, url, headers={"X-API-Key": token}, **body)
                if authorized:
                    assert response.status_code in (200, 404), (
                        method,
                        path,
                        scope,
                        response.status_code,
                    )
                else:
                    assert response.status_code == 403, (
                        method,
                        path,
                        key_type,
                        scope,
                        response.status_code,
                    )
