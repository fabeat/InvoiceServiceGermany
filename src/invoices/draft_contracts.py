"""Issuer-scoped editable input. Preview bytes and approvals are never persisted."""

from typing import Annotated
from uuid import UUID

from pydantic import Field

from invoices.contracts import InvoiceRequest, Record


class DraftInput(Record):
    invoice: InvoiceRequest = Field(
        description="Bearbeitbare Rechnungsdaten. Bei Anlagen alle Dateien per Multipart mitsenden."
    )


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
    invoice: InvoiceRequest = Field(
        description="Gespeicherte Eingaben mit den Metadaten der Anlagen."
    )
    files: dict[str, str] = Field(
        default_factory=dict,
        exclude_if=lambda value: not value,
        description="Dateiinhalt je Anlagen-ID als Base64. Ohne Anlagen entfällt dieses Feld.",
    )
    updated_at: str = Field(description="Speicherzeit in UTC.")


class DraftSummary(DraftRef):
    customer: str = Field(description="Name des Rechnungsempfängers.")
    updated_at: str = Field(description="Speicherzeit in UTC.")


class DraftPage(Record):
    items: list[DraftSummary] = Field(description="Entwürfe nach letzter Änderung absteigend.")
    total: int = Field(description="Anzahl der gespeicherten Entwürfe.")
