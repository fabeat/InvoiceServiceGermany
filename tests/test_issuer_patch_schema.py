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
        {"invoice_prefix": "F"},
        {"invoice_prefix": "FG-RE"},
        {"invoice_prefix": "A12345678901"},
        {"name": "Neue Beispielkanzlei"},
        {"street": "Musterweg 2", "city": "Bremen"},
        {"postal_code": "01234"},
        {"tax_number": "22/123/45678", "tax_category": "small_business"},
        {"payment_terms_days": 0},
        {"payment_terms_days": 365},
        {"iban": "DE36" + "0" * 18},
        {"iban": None},
        {"bic": None, "bank_name": None},
        {"iban": "DE36" + "0" * 18, "bic": "TESTDEFF"},
        {"iban": "DE36" + "0" * 18, "bank_name": "Ä" * 160},
        {"tax_number": None},
        {"tax_number": "123/1234/5678"},
        {"tax_number": "123/123/45678"},
        {"tax_number": "1234567890123"},
        {"tax_number": "1234567890"},
        {"vat_id": None},
        {"vat_id": "DE123456788"},
        {"default_template": {"id": "modern", "accent": "teal"}},
        {"default_template": None},
        {"default_tax_rate": None},
        {"default_tax_rate": "reduced"},
        {"default_tax_rate": "7.8"},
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
        ({"invoice_prefix": None}, "invalid_issuer"),
        *[
            ({"invoice_prefix": value}, "invalid_input")
            for value in (
                "",
                "fg",
                " FG",
                "FG ",
                "FG\n",
                "FG--RE",
                "-A",
                "A-",
                "1A",
                "A/B",
                "A" * 13,
            )
        ],
        ({"bic": "TESTDEFFXX"}, "invalid_input"),
        ({"bic": "TEST99FF"}, "invalid_input"),
        ({"bic": "TEßTDEFF"}, "invalid_input"),
        ({"bank_name": "Bank\nBeispiel"}, "invalid_input"),
        ({"bank_name": "\u200b"}, "invalid_input"),
        ({"bank_name": "\u00ad"}, "invalid_input"),
        ({"bank_name": "Muster\u2060bank"}, "invalid_input"),
        ({"bank_name": "Muster\u200cbank"}, "invalid_input"),
        ({"bank_name": "Muster\u200dbank"}, "invalid_input"),
        ({"bank_name": "A" * 161}, "invalid_input"),
        ({"name": None}, "invalid_issuer"),
        ({"street": None}, "invalid_issuer"),
        ({"city": None}, "invalid_issuer"),
        ({"postal_code": None}, "invalid_issuer"),
        ({"vat_id": "DEinvalid"}, "invalid_issuer"),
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
        ({"default_tax_rate": 19}, "invalid_input"),
        ({"default_tax_rate": "0"}, "invalid_input"),
        ({"default_tax_rate": "7,8"}, "invalid_input"),
    ],
)
def test_ungueltige_aenderungen_und_fehlercodes(patch_api, changes, code) -> None:
    client, token, validator = patch_api
    assert not validator.is_valid(changes)
    response = _patch(client, token, changes)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


@pytest.mark.parametrize(
    "changes",
    [
        {"tax_number": "1//////////2"},
        {"tax_number": "1/2345678901"},
        {"tax_number": "123////45678901"},
        {"tax_number": "12/34/5678901"},
        {"tax_number": "123456789012"},
        {"tax_number": "12345678901"},
        {"tax_number": "12 345 678 901"},
        {"iban": "DE00" + "0" * 18},
    ],
)
def test_fachliche_pruefung_erfolgt_nach_schema(patch_api, changes) -> None:
    client, token, validator = patch_api
    validator.validate(changes)
    response = _patch(client, token, changes)
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_issuer"


@pytest.mark.parametrize(
    ("changes", "normalized"),
    [
        (
            {"iban": "DE36" + "0" * 18, "bic": " testdeffxxx ", "bank_name": " Beispielbank "},
            {"bic": "TESTDEFFXXX", "bank_name": "Beispielbank"},
        ),
        ({"postal_code": " 20095 "}, {"postal_code": "20095"}),
        ({"tax_number": " 22/123/45678 "}, {"tax_number": "22/123/45678"}),
        ({"tax_number": "2 2/1 23/45 678"}, {"tax_number": "22/123/45678"}),
        ({"iban": "\u00a0DE36" + "0" * 18 + "\t"}, {"iban": "DE36" + "0" * 18}),
        ({"name": "\t " + "Ä" * 160 + "\n\u00a0"}, {"name": "Ä" * 160}),
        ({"street": "\u2003Musterweg 1\u3000"}, {"street": "Musterweg 1"}),
        ({"city": "\u0085Hamburg\u202f"}, {"city": "Hamburg"}),
        ({"name": "A\u00a0B"}, {"name": "A\u00a0B"}),
        ({"name": " " + "😀" * 160 + " "}, {"name": "😀" * 160}),
    ],
)
def test_rand_leerraum_wird_nach_der_eingabe_normalisiert(patch_api, changes, normalized) -> None:
    client, token, validator = patch_api
    validator.validate(changes)
    response = _patch(client, token, changes)
    assert response.status_code == 200, response.text
    for field, value in normalized.items():
        assert response.json()["profile"][field] == value


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "\u00a0"},
        {"street": " \t\n\u2003"},
        {"city": "\u00a0\u202f\u3000"},
        {"name": " " + "Ä" * 161 + " "},
        {"name": "😀" * 161},
        {"city": "A\tB"},
        {"street": "A\u0085B"},
        {"name": "A\u202eB"},
        {"postal_code": " 200 95 "},
        {"tax_number": " 22/123/45678x "},
        {"iban": " DE36 000000000000000000 "},
    ],
)
def test_ungueltiger_leerraum_und_zeichen_werden_abgelehnt(patch_api, changes) -> None:
    client, token, validator = patch_api
    assert not validator.is_valid(changes)
    response = _patch(client, token, changes)
    assert response.status_code == 422, response.text


def test_feldbeschreibungen_nennen_normalisierte_laengengrenzen(patch_api) -> None:
    _, _, validator = patch_api
    profile_label = Issuer.model_json_schema()["$defs"]["Label"]
    patch_schema = validator.schema["components"]["schemas"]["IssuerPatch"]
    for field in ("name", "street", "city"):
        description = patch_schema["properties"][field]["description"]
        assert "Leerraum" in description
        assert (
            f"{profile_label['minLength']} bis {profile_label['maxLength']} Zeichen" in description
        )
