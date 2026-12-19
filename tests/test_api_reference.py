"""Tests for the generated OpenAPI reference."""

import json
from pathlib import Path

from tools.api_reference import render_reference


def test_referenz_zeigt_vertrag_und_beispiele() -> None:
    schema = {
        "openapi": "3.1.0",
        "info": {"title": "Rechnungsdienst", "version": "1"},
        "tags": [{"name": "Rechnungen", "description": "Rechnungen verwalten."}],
        "components": {
            "securitySchemes": {"Key": {"type": "apiKey", "in": "header", "name": "X-API-Key"}},
            "schemas": {
                "Rechnung": {
                    "type": "object",
                    "required": ["positionen"],
                    "additionalProperties": False,
                    "properties": {
                        "positionen": {
                            "type": "array",
                            "minItems": 1,
                            "items": {"$ref": "#/components/schemas/Position"},
                        },
                        "notiz": {
                            "anyOf": [{"type": "string", "maxLength": 80}, {"type": "null"}],
                            "default": None,
                            "description": "Freie Notiz | optional",
                            "examples": ["Hallo"],
                        },
                    },
                },
                "Position": {
                    "type": "integer",
                    "minimum": 1,
                    "examples": [5],
                },
            },
            "examples": {"Rechnung": {"summary": "Synthetischer Auftrag", "value": {"id": 5}}},
            "parameters": {
                "Limit": {
                    "name": "limit",
                    "in": "query",
                    "schema": {"type": "integer", "minimum": 1},
                }
            },
            "headers": {"Retry": {"schema": {"type": "integer", "minimum": 1}}},
            "responses": {
                "Warten": {
                    "description": "Angenommen",
                    "headers": {"Retry-After": {"$ref": "#/components/headers/Retry"}},
                    "content": {
                        "application/json": {"schema": {"$ref": "#/components/schemas/Rechnung"}}
                    },
                }
            },
        },
        "security": [{"Key": []}],
        "paths": {
            "/rechnungen/{id}": {
                "parameters": [
                    {"$ref": "#/components/parameters/Limit"},
                    {"in": "path", "name": "id", "required": True, "schema": {"type": "string"}},
                ],
                "post": {
                    "tags": ["Rechnungen"],
                    "summary": "Rechnung ausstellen",
                    "description": "Erstellt einen Beleg.",
                    "x-required-scope": "invoice:issue",
                    "parameters": [
                        {
                            "in": "query",
                            "name": "limit",
                            "schema": {"type": "integer", "default": 10},
                        }
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Rechnung"},
                                "examples": {"auftrag": {"$ref": "#/components/examples/Rechnung"}},
                            },
                            "multipart/form-data": {
                                "schema": {
                                    "type": "object",
                                    "required": ["invoice"],
                                    "properties": {
                                        "invoice": {
                                            "type": "string",
                                            "description": "Rechnungs-JSON",
                                        }
                                    },
                                    "additionalProperties": {"type": "string", "format": "binary"},
                                }
                            },
                        },
                    },
                    "responses": {"202": {"$ref": "#/components/responses/Warten"}},
                },
            }
        },
    }
    reference = render_reference(schema)
    assert "## Rechnungen" in reference
    assert "Rechnung ausstellen" in reference
    assert "**Berechtigung** `invoice:issue`" in reference
    assert "**Anmeldung** `X-API-Key` (Header)" in reference
    assert "Standard `10`" in reference
    assert "Minimum `1`" in reference
    assert "Felder für `multipart/form-data`" in reference
    assert "Rechnungs-JSON" in reference
    assert "Liste von [`Position`](#modell-Position)" in reference
    assert "Synthetischer Auftrag" in reference
    assert '```json\n{\n  "id": 5\n}\n```' in reference
    assert "`Retry-After` (`integer` · Minimum `1`)" in reference
    assert "Freie Notiz \\| optional" in reference
    assert "`notiz` | `string` | Nein | Ja" in reference
    assert 'Beispiel `"Hallo"`' in reference
    assert "Weitere Felder sind nicht erlaubt." in reference


def test_referenz_bleibt_bei_anderer_schluesselreihenfolge_gleich() -> None:
    schema = {
        "info": {"title": "Test"},
        "paths": {
            "/b": {"get": {"responses": {"204": {"description": "No Content"}}}},
            "/a": {"get": {"responses": {"200": {"description": "Successful Response"}}}},
        },
        "components": {"schemas": {"B": {"type": "string"}, "A": {"type": "integer"}}},
    }

    def reverse_keys(value: object) -> object:
        if isinstance(value, dict):
            return {key: reverse_keys(item) for key, item in reversed(value.items())}
        if isinstance(value, list):
            return [reverse_keys(item) for item in value]
        return value

    reordered = reverse_keys(schema)
    assert isinstance(reordered, dict)
    assert render_reference(schema) == render_reference(reordered)
    assert "Kein Inhalt" in render_reference(schema)
    empty = render_reference({})
    assert empty.startswith("# API-Referenz\n") and empty.endswith("## Übersicht\n")
    assert "just export" in empty


def test_referenz_verarbeitet_verschachtelte_typen_und_weitere_beispiele() -> None:
    schema = {
        "components": {
            "schemas": {
                "Variante": {
                    "oneOf": [
                        {"type": "string", "pattern": "x" * 100},
                        {"type": "integer", "exclusiveMinimum": 0},
                        {"type": "null"},
                    ]
                },
                "Kombination": {"allOf": [{"$ref": "#/components/schemas/Variante"}]},
            }
        },
        "paths": {
            "/test": {
                "post": {
                    "security": [],
                    "requestBody": {
                        "content": {
                            "text/plain": {"schema": {"type": "string"}, "example": "Beispieltext"}
                        }
                    },
                    "responses": {
                        "200": {
                            "description": "Ergebnis",
                            "content": {
                                "application/json": {
                                    "schema": {"type": "object"},
                                    "example": {"a": 1},
                                }
                            },
                        }
                    },
                }
            }
        },
    }
    reference = render_reference(schema)
    assert "Muster im OpenAPI-Vertrag" in reference
    assert "x" * 100 not in reference
    assert "Größer als `0`" in reference
    assert "`string` oder `integer`" in reference
    assert "```text\nBeispieltext\n```" in reference
    assert '```json\n{\n  "a": 1\n}\n```' in reference


def test_referenz_deckt_veroeffentlichten_vertrag_ab() -> None:
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "openapi.v1.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    reference = render_reference(schema)
    assert reference == (schema_path.parents[1] / "docs" / "api.md").read_text(encoding="utf-8")
    for path, methods in schema["paths"].items():
        for method in methods:
            if method in {"get", "post", "put", "patch", "delete", "head", "options", "trace"}:
                assert f"### {method.upper()} `{path}`" in reference
    for name in schema["components"]["schemas"]:
        assert f'<a id="modell-{name}"></a>' in reference
    assert "Content-Digest" in reference
    assert "multipart/form-data" in reference


def test_recht_wird_in_beschreibung_nicht_wiederholt() -> None:
    schema = {
        "paths": {
            "/test": {
                "get": {
                    "x-required-scope": "invoice:read",
                    "description": "Erforderliches Recht: `invoice:read`.\n\nLiefert den Beleg.",
                }
            }
        }
    }
    reference = render_reference(schema)
    assert reference.count("invoice:read") == 1
    assert "Liefert den Beleg." in reference
