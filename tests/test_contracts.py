import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from invoices.api import create_app
from invoices.contracts import CalculatedInvoice, Cancellation, InvoiceRequest, Issuer, IssueRequest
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
    for template in ({"accent": "#fffffg"}, {"source": "custom.typ"}, {"accent": {"name": "navy"}}):
        with pytest.raises(ValidationError):
            Template.model_validate(template)


def test_optionale_positionsbeschreibung(examples: Path) -> None:
    data = json.loads((examples / "invoice.json").read_text())
    line = data["lines"][0]
    original = IssueRequest.model_validate(data)
    assert "details" not in original.model_dump()["lines"][0]
    line["details"] = None
    assert IssueRequest.model_validate(data).model_dump_json() == original.model_dump_json()
    line["details"] = "Prüfung & Entwurf\n" + "A" * 482
    assert len(line["details"]) == 500
    request = IssueRequest.model_validate(data)
    assert request.model_dump()["lines"][0]["details"] == line["details"]
    Draft202012Validator(IssueRequest.model_json_schema()).validate(data)


@pytest.mark.parametrize(
    "details",
    [
        "",
        "   ",
        " \n  ",
        "a" * 501,
        " " + "a" * 499 + " ",
        "\ta",
        "a\t",
        "a\tb",
        "a\u202eb",
        "\ufeff",
        "A\ufeffB",
        "a\x00b",
        "a\nb\nc\nd\ne\nf\ng\nh\ni",
        "\n" * 8 + "Text",
        "Text" + "\n" * 8,
        8,
    ],
)
def test_ungueltige_positionsbeschreibung(examples: Path, details: object) -> None:
    data = json.loads((examples / "invoice.json").read_text())
    data["lines"][0]["details"] = details
    published = json.loads((examples.parent / "schemas" / "invoice.v1.json").read_text())
    for schema in (InvoiceRequest.model_json_schema(), published):
        assert not Draft202012Validator(schema).is_valid(data)
    with pytest.raises(ValidationError) as error:
        InvoiceRequest.model_validate(data)
    assert error.value.errors()[0]["loc"] == ("lines", 0, "details")


@pytest.mark.parametrize(
    ("details", "gespeichert"),
    [
        (None, None),
        ("a" * 500, "a" * 500),
        ("  Erste Zeile  \n  Zweite Zeile  ", "Erste Zeile  \n  Zweite Zeile"),
        ("a\nb\nc\nd\ne\nf\ng\nh", "a\nb\nc\nd\ne\nf\ng\nh"),
    ],
)
def test_gueltige_positionsbeschreibung(
    examples: Path, details: str | None, gespeichert: str | None
) -> None:
    data = json.loads((examples / "invoice.json").read_text())
    data["lines"][0]["details"] = details
    published = json.loads((examples.parent / "schemas" / "invoice.v1.json").read_text())
    for schema in (InvoiceRequest.model_json_schema(), published):
        Draft202012Validator(schema).validate(data)
    request = InvoiceRequest.model_validate(data)
    assert request.lines[0].details == gespeichert


@pytest.mark.parametrize("accent", ["#011aFF", "#ffffff", "#000000", "berry", "teal", "navy", None])
def test_akzent_in_profil_und_auftrag(examples, accent):
    design = {"id": "minimal", "accent": accent}
    for model, example, field in (
        (Issuer, "issuer", "default_template"),
        (InvoiceRequest, "invoice", "template"),
    ):
        data = json.loads((examples / f"{example}.json").read_bytes()) | {field: design}
        Draft202012Validator(model.model_json_schema()).validate(data)
        assert getattr(model.model_validate(data), field).accent == accent


@pytest.mark.parametrize(
    "accent",
    [
        "#abc",
        "#abcdef01",
        "#ff00gg",
        " #ffffff",
        "#ffffff\n",
        "red",
        "000000",
        "navy\n",
        "navy ",
        "rgb(0,0,0)",
    ],
)
def test_ungueltige_akzente_in_profil_und_auftrag(examples, accent):
    for model, example, field in (
        (Issuer, "issuer", "default_template"),
        (InvoiceRequest, "invoice", "template"),
    ):
        data = json.loads((examples / f"{example}.json").read_bytes()) | {field: {"accent": accent}}
        assert not Draft202012Validator(model.model_json_schema()).is_valid(data)
        with pytest.raises(ValidationError):
            model.model_validate(data)


@pytest.mark.parametrize(
    "rate",
    [
        "standard",
        "reduced",
        "7.8",
        "5.5",
        "0.01",
        "0.10",
        "9",
        "8.25",
        "19.00",
        "100",
        "100.00",
        None,
    ],
)
def test_tax_rate_contracts(examples: Path, rate: str | None) -> None:
    data = json.loads((examples / "invoice-mixed.json").read_text())
    data["lines"][0]["tax_rate"] = rate
    profile = json.loads((examples / "issuer.json").read_text()) | {"default_tax_rate": rate}
    for model, payload in ((Issuer, profile), (InvoiceRequest, data), (IssueRequest, data)):
        Draft202012Validator(model.model_json_schema()).validate(payload)
        parsed = model.model_validate(payload).model_dump(mode="json")
        if rate is None:
            assert "default_tax_rate" not in parsed
            assert not parsed.get("lines") or "tax_rate" not in parsed["lines"][0]
        elif model is Issuer:
            assert parsed["default_tax_rate"] == rate
        else:
            assert parsed["lines"][0]["tax_rate"] == rate


@pytest.mark.parametrize(
    "rate",
    [
        "",
        "0",
        "0.00",
        "07",
        "100.01",
        "101",
        "-1",
        "5.000",
        "7,8",
        "7.8\n",
        " 7.8",
        "1e1",
        "NaN",
        "exempt",
        19,
        True,
    ],
)
def test_invalid_tax_rate_contracts(examples: Path, rate: object) -> None:
    data = json.loads((examples / "invoice.json").read_text())
    data["lines"][0]["tax_rate"] = rate
    profile = json.loads((examples / "issuer.json").read_text()) | {"default_tax_rate": rate}
    for model, payload in ((Issuer, profile), (InvoiceRequest, data), (IssueRequest, data)):
        assert not Draft202012Validator(model.model_json_schema()).is_valid(payload)
        with pytest.raises(ValidationError):
            model.model_validate(payload)


def test_incomplete_or_ambiguous_tax_breakdown_is_rejected() -> None:
    data = {
        "line_net_cents": (100, 100),
        "net_cents": 200,
        "tax_cents": 26,
        "gross_cents": 226,
        "tax_rate_percent": None,
        "line_tax_rates": ("19", "7"),
        "tax_groups": (
            {"rate_percent": "19", "net_cents": 100, "tax_cents": 19},
            {"rate_percent": "7", "net_cents": 100, "tax_cents": 7},
        ),
    }
    assert CalculatedInvoice.model_validate(data).rates == ("19", "7")
    for patch in (
        {"line_tax_rates": None},
        {"line_tax_rates": ("19",)},
        {"tax_groups": None},
        {"line_tax_rates": ("7", "19")},
        {"tax_rate_percent": 19},
    ):
        with pytest.raises(ValidationError):
            CalculatedInvoice.model_validate(data | patch)


def test_contact_example_and_optional_values(examples: Path) -> None:
    data = json.loads((examples / "invoice-contacts.json").read_bytes())
    for model in (InvoiceRequest, IssueRequest):
        schema = Draft202012Validator(model.model_json_schema())
        schema.validate(data)
        request = model.model_validate(data)
        assert request.customer.contact and request.customer.contact.phone == "+49 30 123456"
        assert request.model_dump()["seller_contact"] == {"email": "projekt@example.org"}
        for value in (None, "none", {"phone": "+49 30 123456"}, {"email": None, "name": "Klara"}):
            valid = data | {"seller_contact": value}
            schema.validate(valid)
            model.model_validate(valid)
        for value in (
            {},
            {"name": None},
            {"email": "user@"},
            {"phone": "A\nB"},
            {"other": "X"},
            True,
        ):
            invalid = data | {"seller_contact": value}
            assert not schema.is_valid(invalid)
            with pytest.raises(ValidationError):
                model.model_validate(invalid)


@pytest.mark.parametrize(
    "key,value,valid",
    [
        (key, value, valid)
        for key in ("name", "phone")
        for value, valid in [
            (" ", False),
            ("\t\u2002", False),
            ("  " + "X" * 160 + " ", True),
            (" " + "X" * 161, False),
        ]
    ]
    + [("email", "kontakt@example.org\n", False)],
)
def test_contact_whitespace_contract(examples, key, value, valid):
    from invoices.issuers import IssuerPatch

    for model, payload in (
        (IssuerPatch, {"contact": {key: value}}),
        (
            InvoiceRequest,
            json.loads((examples / "invoice.json").read_bytes()) | {"seller_contact": {key: value}},
        ),
    ):
        assert Draft202012Validator(model.model_json_schema()).is_valid(payload) == valid
        if valid:
            model.model_validate(payload)
        else:
            with pytest.raises(ValidationError):
                model.model_validate(payload)


@pytest.mark.parametrize(
    "quantity", ["1", "1.0", "1.0000", "2", "999999.0000", "2.00", "0.5", "2.01", "1000000"]
)
def test_lump_sum_requires_whole_quantity(examples, quantity):
    data = json.loads((examples / "invoice.json").read_bytes())
    data["lines"][0].update(unit="LS", quantity=quantity)
    valid = quantity not in {"0.5", "2.01", "1000000"}
    assert Draft202012Validator(InvoiceRequest.model_json_schema()).is_valid(data) == valid
    if valid:
        InvoiceRequest.model_validate(data)
    else:
        with pytest.raises(ValidationError):
            InvoiceRequest.model_validate(data)


@pytest.mark.parametrize("value", [None, "0.01", "0.10", "1", "10.0", "99.99"])
def test_optional_discount_keeps_undiscounted_snapshots_unchanged(examples, value):
    data = json.loads((examples / "invoice.json").read_bytes())
    data["lines"][0]["discount_percent"] = value
    Draft202012Validator(InvoiceRequest.model_json_schema()).validate(data)
    line = InvoiceRequest.model_validate(data).lines[0]
    assert line.discount_percent == value
    assert ("discount_percent" in line.model_dump()) == (value is not None)


@pytest.mark.parametrize(
    "value", [0, 10, True, "", "0", "0.00", "-1", "100", "1.123", "01", "1,5", "5\n", " 5"]
)
def test_discount_contract_rejects_invalid_values(examples, value):
    data = json.loads((examples / "invoice.json").read_bytes())
    data["lines"][0]["discount_percent"] = value
    assert not Draft202012Validator(InvoiceRequest.model_json_schema()).is_valid(data)
    with pytest.raises(ValidationError):
        InvoiceRequest.model_validate(data)


@pytest.mark.parametrize("discounts", [(), (0,), (-1,), (1, 2)])
def test_calculated_discounts_require_a_complete_nonnegative_breakdown(discounts):
    with pytest.raises(ValidationError):
        CalculatedInvoice(
            line_net_cents=(100,),
            line_discount_cents=discounts,
            net_cents=100,
            tax_rate_percent=19,
            tax_cents=19,
            gross_cents=119,
        )


def test_zahlungsdaten_im_profil_und_in_der_registrierung(examples: Path) -> None:
    from invoices.platform_contracts import Registration

    data = json.loads((examples / "issuer-payment.json").read_text())
    schema = Draft202012Validator(Issuer.model_json_schema())
    schema.validate(data)
    profile = Issuer.model_validate(data)
    assert profile.bic == "TESTDEFFXXX"
    assert profile.bank_name == "Beispielbank"
    assert Registration.model_validate(data | {"external_id": "test"}).profile() == profile
    for field in ("bank_name", "bic"):
        partial = data | {field: None}
        schema.validate(partial)
        assert field not in Issuer.model_validate(partial).model_dump()
        for iban in ({}, {"iban": None}):
            incomplete = {key: value for key, value in partial.items() if key != "iban"} | iban
            assert not schema.is_valid(incomplete)
            with pytest.raises(ValidationError):
                Issuer.model_validate(incomplete)


def test_zahlungsdaten_aendern_die_freigabe_ohne_alte_profile_umzuschreiben(examples: Path) -> None:
    from datetime import date
    from uuid import uuid4

    from invoices.contracts import IssuerSnapshot
    from invoices.service import fingerprint, prepare_preview

    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    legacy = profile.model_dump()
    assert "bank_name" not in legacy and "bic" not in legacy
    initial = IssuerSnapshot(issuer_id=uuid4(), version=1, profile=profile)
    payment = json.loads((examples / "issuer-payment.json").read_text())
    fingerprints = set()
    for data in (legacy, payment, payment | {"bic": "TESTDEFF"}, payment | {"bank_name": "Bank B"}):
        updated = initial.model_copy(update={"profile": Issuer.model_validate(data)})
        fingerprints.add(fingerprint(prepare_preview(request, updated, date(2026, 12, 17))))
    assert len(fingerprints) == 4
