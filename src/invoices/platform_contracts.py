"""Integration-scoped company and API access contracts."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from invoices.contracts import Issuer, NewIssuer, Record, Scope

EXTERNAL_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
ExternalId = Annotated[str, StringConstraints(strip_whitespace=False, pattern=EXTERNAL_PATTERN)]
type PlatformScope = Scope | Literal["issuer:create"]


class Registration(NewIssuer):
    external_id: ExternalId = Field(
        description="Dauerhafte Kennung innerhalb dieser Plattform. Kleinbuchstaben, Ziffern, Bindestrich oder Unterstrich, zuerst Buchstabe oder Ziffer.",
        examples=["firm_123"],
    )

    def profile(self) -> Issuer:
        return Issuer.model_validate(self.model_dump(exclude={"external_id"}))


class Company(Record):
    external_id: ExternalId = Field(description="Kennung innerhalb dieser Plattform.")
    issuer_id: UUID = Field(description="Interne Ausstellerkennung für die Administration.")
    name: str = Field(description="Aktueller Name des Unternehmens.")


REGISTRATION_EXAMPLE = {
    "external_id": "firm_123",
    "name": "Beispielkanzlei",
    "street": "Musterweg 1",
    "postal_code": "20095",
    "city": "Hamburg",
    "country": "DE",
    "tax_number": "22/123/45678",
    "tax_category": "standard",
    "invoice_prefix": "KM",
}
