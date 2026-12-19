from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import engine_for, issue_key
from invoices.persistence import Base, create_issuer


@pytest.fixture
def patch_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, str, Draft202012Validator]]:
    monkeypatch.setenv("UI_ENABLED", "false")
    db = engine_for(f"sqlite:///{tmp_path / 'issuer-patch.db'}")
    try:
        Base.metadata.create_all(db)
        profile = Issuer(
            name="Beispielstudio GmbH",
            street="Musterweg 1",
            postal_code="20095",
            city="Hamburg",
            country="DE",
            tax_number="22/123/45678",
            tax_category="standard",
        )
        with Session(db) as session, session.begin():
            issuer = create_issuer(session, profile)
            token = issue_key(session, issuer.issuer_id, ("issuer:write",))
        app = create_app(db, archive_root=tmp_path)
        schema = app.openapi()
        body = schema["paths"]["/v1/issuer"]["patch"]["requestBody"]["content"]["application/json"][
            "schema"
        ]
        validator = Draft202012Validator({**body, "components": schema["components"]})
        client = TestClient(app)
        try:
            yield client, token, validator
        finally:
            client.close()
    finally:
        db.dispose()


def _patch(client: TestClient, token: str, changes: dict[str, Any]):
    return client.patch(
        "/v1/issuer", json=changes, headers={"X-API-Key": token, "X-Issuer-Version": "1"}
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "Neue Beispielkanzlei"},
        {"street": "Musterweg 2", "city": "Bremen"},
        {"postal_code": "01234"},
        {"tax_number": "22/123/45678", "tax_category": "small_business"},
        {"payment_terms_days": 0},
        {"payment_terms_days": 365},
        {"iban": "DE36" + "0" * 18},
        {"iban": None},
        {"default_template": {"id": "modern", "accent": "teal"}},
        {"default_template": None},
    ],
)
def test_gueltige_aenderungen_passen_zu_schema_und_api(patch_api, changes) -> None:
    client, token, validator = patch_api
    validator.validate(changes)
    response = _patch(client, token, changes)
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2
    for field, value in changes.items():
        assert response.json()["profile"].get(field) == value


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({}, "empty_patch"),
        ({"name": None}, "invalid_issuer"),
        ({"street": None}, "invalid_issuer"),
        ({"city": None}, "invalid_issuer"),
        ({"postal_code": None}, "invalid_issuer"),
        ({"tax_number": None}, "invalid_issuer"),
        ({"tax_category": None}, "invalid_issuer"),
        ({"payment_terms_days": None}, "invalid_issuer"),
        ({"name": "A" * 161}, "invalid_input"),
        ({"name": "A\nB"}, "invalid_input"),
        ({"postal_code": "1234"}, "invalid_issuer"),
        ({"tax_number": "kein Steuerwert"}, "invalid_issuer"),
        ({"tax_category": "unknown"}, "invalid_input"),
        ({"payment_terms_days": -1}, "invalid_issuer"),
        ({"payment_terms_days": 366}, "invalid_issuer"),
        ({"iban": "FR3600000000000000000000"}, "invalid_issuer"),
        ({"default_template": {"id": "unknown"}}, "invalid_input"),
        ({"country": "DE"}, "invalid_input"),
    ],
)
def test_ungueltige_aenderungen_und_fehlercodes(patch_api, changes, code) -> None:
    client, token, validator = patch_api
    assert not validator.is_valid(changes)
    response = _patch(client, token, changes)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


@pytest.mark.parametrize("changes", [{"tax_number": "1//////////2"}, {"iban": "DE00" + "0" * 18}])
def test_fachliche_pruefung_erfolgt_nach_schema(patch_api, changes) -> None:
    client, token, validator = patch_api
    validator.validate(changes)
    response = _patch(client, token, changes)
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_issuer"
