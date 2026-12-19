import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, TypeAdapter

from invoices.archive_settings import ArchiveChange, ArchiveView
from invoices.contracts import (
    Address,
    Attachment,
    Cancellation,
    Customer,
    InvoiceLine,
    InvoicePage,
    InvoiceRequest,
    InvoiceView,
    Issuer,
    IssueRequest,
    ServicePeriod,
    Template,
)
from invoices.errors import Error
from invoices.issuers import IssuerPatch, IssuerView
from invoices.mail_contracts import (
    AttemptView,
    DeliveryView,
    SendRequest,
    SMTPChange,
    SMTPServer,
    SMTPView,
)


@pytest.mark.parametrize(
    "model",
    [
        Address,
        Customer,
        Template,
        Issuer,
        ServicePeriod,
        InvoiceLine,
        Attachment,
        InvoiceRequest,
        IssueRequest,
        Cancellation,
        InvoiceView,
        InvoicePage,
        IssuerPatch,
        IssuerView,
        ArchiveChange,
        ArchiveView,
        SMTPServer,
        SMTPChange,
        SMTPView,
        SendRequest,
        AttemptView,
        DeliveryView,
        Error,
    ],
)
def test_feldbeschreibungen_und_beispiele(model: type[BaseModel]) -> None:
    schema = model.model_json_schema()
    for name, field in model.model_fields.items():
        assert field.description, f"{model.__name__}.{name}"
        property_schema = {
            "$defs": schema.get("$defs", {}),
            **schema["properties"][name],
        }
        validator = Draft202012Validator(property_schema, format_checker=FormatChecker())
        for example in field.examples or []:
            validator.validate(example)
            adapter = TypeAdapter(field.rebuild_annotation())
            adapter.validate_json(json.dumps(example))


def test_beispielwerte_erfuellen_fachliche_validierung() -> None:
    issuer = Issuer.model_validate(
        {
            "name": "Beispielstudio GmbH",
            "street": "Musterweg 1",
            "postal_code": "20095",
            "city": "Hamburg",
            "country": "DE",
            "tax_number": "22/123/45678",
            "tax_category": "standard",
        }
    )
    assert issuer.tax_number in (Issuer.model_fields["tax_number"].examples or [])
    server = SMTPServer.model_validate(
        {
            "host": "smtp.example.org",
            "port": 587,
            "security": "starttls",
            "username": "rechnung@example.org",
            "sender": "rechnung@example.org",
            "sender_name": "Musterfirma GmbH",
        }
    )
    assert SMTPChange(mode="company", version=1, server=server).server == server
