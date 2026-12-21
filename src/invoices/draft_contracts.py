"""Issuer-scoped editable input. Preview bytes and approvals are never persisted."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, field_validator

from invoices.contracts import InvoiceRequest, Record


class DraftInput(Record):
    invoice: InvoiceRequest = Field(
        description="Bearbeitbare Rechnungsdaten ohne Anlagen. Dateien erst vor der Vorschau hinzufügen."
    )

    @field_validator("invoice")
    @classmethod
    def without_files(cls, value: InvoiceRequest) -> InvoiceRequest:
        if value.attachments:
            raise ValueError("Attach files when previewing the saved draft")
        return value


type Version = Annotated[int, Field(ge=1, le=2147483647)]


class DraftVersion(Record):
    version: Version = Field(description="Zuletzt gelesener Bearbeitungsstand.", examples=[1])


class DraftUpdate(DraftInput):
    version: Version = Field(description="Zuletzt gelesener Bearbeitungsstand.", examples=[1])


class DraftRef(DraftVersion):
    id: UUID = Field(
        strict=False,
        description="Kennung des Entwurfs im Unternehmen.",
        examples=["00000000-0000-4000-8000-000000000001"],
    )


class DraftView(DraftRef):
    invoice: InvoiceRequest = Field(description="Gespeicherte Eingaben ohne Anlagen.")
    updated_at: str = Field(description="Speicherzeit in UTC.")


class DraftSummary(DraftRef):
    customer: str = Field(description="Name des Rechnungsempfängers.")
    updated_at: str = Field(description="Speicherzeit in UTC.")


class DraftPage(Record):
    items: list[DraftSummary] = Field(description="Entwürfe nach letzter Änderung absteigend.")
    total: int = Field(description="Anzahl der gespeicherten Entwürfe.")
