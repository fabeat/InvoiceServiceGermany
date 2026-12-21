"""Contracts shared by the accounting selection, formats and transports."""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from invoices.contracts import INVOICE_NUMBER_PATTERN, CalculatedInvoice, InvoiceView, Record
from invoices.errors import Error

NUMBER_PATTERN = INVOICE_NUMBER_PATTERN
PERIOD_PATTERN = r"^[1-9][0-9]{3}(-(0[1-9]|1[0-2]|Q[1-4]))?$"


class ExportIssue(Record):
    number: str = Field(description="Betroffene Belegnummer.", examples=["RE-2026-000001"])
    reason: str = Field(
        description="Grund für den Abbruch.", examples=["Die Archivierung läuft noch."]
    )


class ExportError(Error):
    issues: list[ExportIssue] = Field(description="Alle betroffenen Belege mit Grund.")


class ExportSummary(Record):
    period: str = Field(
        pattern=PERIOD_PATTERN,
        description="Kalendermonat, Quartal oder Jahr.",
        examples=["2026-Q1"],
    )
    created_at: datetime = Field(description="Zeitpunkt der Auswahl mit Berliner Zeitzonenversatz.")
    interim: bool = Field(description="Der Zeitraum läuft noch.")
    invoice_count: int = Field(
        ge=0, description="Anzahl Rechnungen einschließlich Neuausstellungen."
    )
    cancellation_count: int = Field(ge=0, description="Anzahl Vollstornos.")
    net_cents: int = Field(description="Netto in Cent nach Stornos.")
    tax_cents: int = Field(description="Steuer in Cent nach Stornos.")
    gross_cents: int = Field(description="Brutto in Cent nach Stornos.")


class ExportManifest(Record):
    schema_version: Literal["1"] = Field(description="Version des Manifestformats.")
    issuer_id: UUID = Field(description="Unternehmenskonto des Exports.")
    summary: ExportSummary = Field(description="Auswahl und Summen des Exports.")
    include_xml: bool = Field(description="XML als separate Dateien enthalten.")
    files: dict[str, str] = Field(
        description="ZIP-Pfad auf SHA-256 in Hex, ohne das Manifest selbst."
    )


class ExportHistoryItem(Record):
    id: int = Field(description="Laufende Kennung des Exportversuchs.")
    created_at: datetime = Field(description="Zeitpunkt der Auswahl mit Zeitzonenversatz.")
    actor: str = Field(description="Pseudonyme Kennung von UI-Nutzer oder API-Schlüssel.")
    period: str = Field(description="Gewählter Zeitraum.", examples=["2026-03"])
    include_xml: bool = Field(description="Separate XML-Dateien angefordert.")
    count: int = Field(ge=0, description="Anzahl ausgewählter Belege.")
    result: Literal["created", "failed"] = Field(
        description="Erstellung gelungen oder abgebrochen, unabhängig vom Empfang."
    )
    sha256: str | None = Field(description="SHA-256 des erstellten ZIP, bei Abbruch null.")


class ExportHistory(Record):
    items: list[ExportHistoryItem] = Field(
        description="Exportversuche des Unternehmens, neueste zuerst."
    )
    next_cursor: int | None = Field(
        description="Für ältere Einträge als cursor senden, sonst null."
    )


@dataclass(frozen=True)
class ExportEntry:
    info: InvoiceView
    customer: str
    service_start: date
    service_end: date
    totals: CalculatedInvoice
    related_number: str | None
    discount_rates: tuple[str | None, ...] = ()


@dataclass(frozen=True)
class OriginalRef:
    id: UUID
    original_id: UUID | None
    number: str
    issue_date: date
    sha256: str


@dataclass(frozen=True)
class Selection:
    entries: list[ExportEntry]
    issues: list[ExportIssue]
    invalid_originals: list[OriginalRef] = field(default_factory=list)
