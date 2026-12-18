import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from invoices.api import create_app
from invoices.contracts import Cancellation, InvoiceRequest, Issuer, IssueRequest
from invoices.database import engine_for


def test_published_contracts(examples: Path) -> None:
    path = examples.parent / "schemas"
    for model, name in [
        (Issuer, "issuer"),
        (InvoiceRequest, "invoice"),
        (IssueRequest, "issue"),
        (Cancellation, "cancellation"),
    ]:
        schema = json.loads((path / f"{name}.v1.json").read_text())
        assert schema == model.model_json_schema()
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(
            json.loads(
                (examples / ("invoice.json" if name == "issue" else f"{name}.json")).read_text()
            )
        )
    assert create_app(engine_for("sqlite://")).openapi() == json.loads(
        (path / "openapi.v1.json").read_text()
    )


@pytest.mark.parametrize("quantity", ["0", "0.0000", "0.00001", "1e5", "-1", "1,5", 1.25, True])
def test_bad_quantity(examples: Path, quantity: object) -> None:
    data = json.loads((examples / "invoice.json").read_text())
    data["lines"][0]["quantity"] = quantity
    with pytest.raises(ValidationError):
        InvoiceRequest.model_validate(data)


@pytest.mark.parametrize("start", ["2026-12-01", "2026-11-31", "20261101", 1])
def test_bad_period(examples: Path, start: object) -> None:
    data = json.loads((examples / "invoice.json").read_text())
    data["service_period"]["start"] = start
    with pytest.raises(ValidationError):
        InvoiceRequest.model_validate(data)


def test_bank_details(examples: Path) -> None:
    data = json.loads((examples / "issuer.json").read_text())
    data["iban"] = "DE89370400440532013000"
    assert Issuer.model_validate(data).iban == data["iban"]
    data["iban"] = "DE00370400440532013000"
    with pytest.raises(ValidationError):
        Issuer.model_validate(data)


def test_profile_terms_and_logo_affect_confirmation(examples: Path) -> None:
    from datetime import date
    from uuid import uuid4

    from invoices.contracts import IssuerSnapshot
    from invoices.service import fingerprint, prepare_preview

    data = json.loads((examples / "invoice.json").read_text())
    del data["payment_terms_days"]
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    issuer = IssuerSnapshot(issuer_id=uuid4(), version=1, profile=profile)
    today = date(2026, 12, 17)
    preview = prepare_preview(InvoiceRequest.model_validate(data), issuer, today)
    assert preview.due_date == date(2026, 12, 31)
    other = preview.model_copy(update={"issuer": issuer.model_copy(update={"logo": b"other"})})
    assert fingerprint(preview) != fingerprint(other)
    data["payment_terms_days"] = 0
    assert prepare_preview(InvoiceRequest.model_validate(data), issuer, today).due_date == today


def test_bad_tax_number(examples: Path) -> None:
    data = json.loads((examples / "issuer.json").read_text())
    with pytest.raises(ValidationError):
        Issuer.model_validate(data | {"tax_number": "1//////////2"})


def test_akzent_ist_optional_und_teil_der_freigabe(examples: Path) -> None:
    from datetime import date
    from uuid import uuid4

    from invoices.contracts import IssuerSnapshot, Template
    from invoices.service import fingerprint, prepare_preview

    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    assert request.template.model_dump_json() == '{"id":"classic"}'
    assert Template(accent=None).model_dump_json() == '{"id":"classic"}'
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    issuer = IssuerSnapshot(issuer_id=uuid4(), version=1, profile=profile)
    variants = [
        request.model_copy(update={"template": Template(accent=accent)})
        for accent in (None, "teal", "navy", "berry")
    ]
    assert len({fingerprint(prepare_preview(v, issuer, date(2026, 12, 17))) for v in variants}) == 4
    for template in ({"accent": "#ffffff"}, {"source": "custom.typ"}, {"accent": {"name": "navy"}}):
        with pytest.raises(ValidationError):
            Template.model_validate(template)
