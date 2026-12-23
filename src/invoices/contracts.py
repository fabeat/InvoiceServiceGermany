import os
import re
from datetime import date
from hashlib import sha256
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StringConstraints,
    Tag,
    TypeAdapter,
    ValidationInfo,
    WithJsonSchema,
    field_validator,
    model_validator,
)

from invoices.schema_patterns import label_pattern, trimmed_pattern


def attachment_limit_mib(value: str) -> int:
    if not re.fullmatch(r"[5-9]|1[0-9]|20", value):
        raise ValueError("MAX_ATTACHMENT_MIB must be an integer from 5 to 20")
    return int(value)


MAX_BODY_BYTES = 262144
MAX_ATTACHMENTS = 5
MAX_ATTACHMENT_MIB = attachment_limit_mib(os.getenv("MAX_ATTACHMENT_MIB", "10"))
MAX_ATTACHMENT_BYTES = MAX_ATTACHMENT_MIB * 1024 * 1024
MAX_INVOICE_BYTES = max(12, MAX_ATTACHMENT_MIB * 2 + 2) * 1024 * 1024
MAX_ATTACHMENT_PAGES = 20

type Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=160,
        pattern=r"^[^\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]+$",
    ),
]
_DETAIL_CHAR = r"[^\u0000-\u001f\u007f-\u009f\u2028-\u202e\u2066-\u2069\ufeff]"
# Match the raw input in both Python and JSON Schema, including any final LF.
type LineDetails = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        min_length=1,
        max_length=500,
        pattern=re.compile(rf"^(?=[\s\S]*\S){_DETAIL_CHAR}*(?:\n{_DETAIL_CHAR}*){{0,7}}(?![\s\S])"),
    ),
    AfterValidator(str.strip),
]
type TaxCategory = Literal["standard", "small_business"]
type TaxRate = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        pattern=re.compile(
            r"^(?:standard|reduced|100(?:[.]0{1,2})?|[1-9][0-9]?(?:[.][0-9]{1,2})?|0[.](?:[1-9][0-9]?|0[1-9]))(?![\s\S])"
        ),
    ),
]
type Mailbox = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        max_length=254,
        pattern=re.compile(
            r"^[A-Za-z0-9_+%-]+(\.[A-Za-z0-9_+%-]+)*@([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}(?![\s\S])"
        ),
    ),
]
type Scope = Literal[
    "smtp:manage",
    "invoice:send",
    "issuer:read",
    "issuer:write",
    "archive:manage",
    "invoice:preview",
    "draft:manage",
    "invoice:issue",
    "invoice:cancel",
    "invoice:read",
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True, strict=True)


type ContactLabel = Annotated[
    Label,
    WithJsonSchema(
        {
            "type": "string",
            "minLength": 1,
            "pattern": label_pattern(TypeAdapter(Label).json_schema()),
            "description": "1 bis 160 Zeichen nach Entfernen von Leerraum an den Rändern.",
        }
    ),
]


class Contact(Record):
    model_config = ConfigDict(
        json_schema_extra={
            "description": "Mindestens eine Angabe ist erforderlich. Ohne Kontakt das gesamte Feld weglassen oder null übergeben.",
            "anyOf": [
                {"required": [key], "properties": {key: {"type": "string"}}}
                for key in ("name", "email", "phone")
            ],
        }
    )
    name: ContactLabel | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Name der Ansprechperson.",
        examples=["Anna Beispiel"],
    )
    email: Mailbox | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Kontaktadresse auf dem Beleg. Löst keinen Versand aus.",
        examples=["anna@example.org"],
    )
    phone: ContactLabel | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Telefonnummer für Rückfragen.",
        examples=["+49 30 123456"],
    )

    @model_validator(mode="after")
    def require_contact_detail(self) -> Self:
        if not (self.name or self.email or self.phone):
            raise ValueError("Provide at least one contact detail")
        return self


class Address(Record):
    contact: Contact | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optionaler Kontakt für Rückfragen, getrennt von Firmenname und Versandadresse.",
    )
    name: Label = Field(
        description="Name oder Firma des Beteiligten.", examples=["Musterfirma GmbH"]
    )
    street: Label = Field(
        description="Straße und Hausnummer der Anschrift.", examples=["Beispielweg 5"]
    )
    postal_code: str = Field(
        description="Fünfstellige deutsche Postleitzahl.", examples=["10115"], pattern=r"^[0-9]{5}$"
    )
    city: Label = Field(description="Ort der Anschrift.", examples=["Berlin"])
    country: Literal["DE"] = Field(
        description="Länderkürzel der Anschrift. Der Dienst unterstützt hier ausschließlich Deutschland.",
        examples=["DE"],
    )


class Customer(Address):
    capacity: Literal["business", "private"] = Field(
        description="Eigenschaft des Rechnungsempfängers als Unternehmen oder Privatperson.",
        examples=["business"],
    )


type Accent = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        pattern=re.compile(r"^(?:teal|navy|berry|#[0-9a-fA-F]{6})(?![\s\S])"),
    ),
]


class Template(Record):
    id: Literal["classic", "modern", "minimal", "plain"] = Field(
        default="classic",
        description="Standardvorlage für die Darstellung der Rechnung.",
        examples=["modern"],
    )
    accent: Accent | None = Field(
        description="Optionale Akzentfarbe als #RRGGBB oder als Farbname teal, navy oder berry. Ohne Angabe gelten die Vorlagenfarben.",
        examples=["#203C68"],
        default=None,
        exclude_if=lambda value: value is None,
    )


INVOICE_PREFIX_PATTERN = r"[A-Z](?:[A-Z0-9]|-(?=[A-Z0-9])){0,11}"
INVOICE_NUMBER_PATTERN = INVOICE_PREFIX_PATTERN + r"-([0-9]{4})-([0-9]{6,})"
InvoicePrefix = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        min_length=1,
        max_length=12,
        pattern=re.compile(rf"^{INVOICE_PREFIX_PATTERN}(?![\s\S])"),
    ),
]


_BIC_PATTERN = r"[A-Za-z0-9]{4}[A-Za-z]{2}[A-Za-z0-9]{2}(?:[A-Za-z0-9]{3})?"
type BIC = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=rf"^{_BIC_PATTERN}$"),
    AfterValidator(str.upper),
    WithJsonSchema({"type": "string", "pattern": trimmed_pattern(_BIC_PATTERN)}),
]
_BANK_LABEL = StringConstraints(
    strip_whitespace=True,
    min_length=1,
    max_length=160,
    pattern=r"^[^\u0000-\u001f\u007f-\u009f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]+$",
)
type BankName = Annotated[
    str,
    _BANK_LABEL,
    WithJsonSchema(
        {
            "type": "string",
            "pattern": label_pattern(TypeAdapter(Annotated[str, _BANK_LABEL]).json_schema()),
        }
    ),
]


class Issuer(Address):
    model_config = ConfigDict(
        json_schema_extra={
            "if": {
                "anyOf": [
                    {"required": [key], "properties": {key: {"type": "string"}}}
                    for key in ("bic", "bank_name")
                ]
            },
            "then": {"required": ["iban"], "properties": {"iban": {"type": "string"}}},
        }
    )

    invoice_prefix: InvoicePrefix = Field(
        default="RE",
        description="Präfix der Rechnungsnummer, 1 bis 12 Zeichen. Beginnt mit A–Z, danach auch Ziffern und einzelne Bindestriche zwischen Zeichen. Ab der ersten Nummernvergabe dauerhaft gesperrt.",
        examples=["RE", "FG-RE"],
    )
    tax_number: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Steuernummer des Finanzamts. Bei elf Ziffern das Landesformat mit Schrägstrichen verwenden. Keine persönliche Steuer-ID.",
        examples=["22/123/45678"],
        pattern=r"^[0-9][0-9/ ]{8,16}[0-9]$",
    )
    vat_id: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Deutsche Umsatzsteuer-Identifikationsnummer. Ohne beide Kennungen sind nur Entwürfe und Vorschauen möglich.",
        examples=["DE123456788"],
        pattern=r"^DE[0-9]{9}$",
    )
    tax_category: TaxCategory = Field(
        description="Steuerliche Einordnung des Ausstellers. Sie muss zur Steuerkategorie der Positionen passen.",
        examples=["standard"],
    )
    default_tax_rate: TaxRate | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Vorgabe bei ausgewiesener Umsatzsteuer. standard steht für 19 %, reduced für 7 %. Feste Prozentsätze als Dezimaltext mit Punkt von 0.01 bis 100. Ohne Vorgabe gilt standard.",
        examples=["standard", "reduced", "7.8"],
    )

    payment_terms_days: int = Field(
        description="Standardzahlungsziel des Ausstellers in Kalendertagen ab Rechnungsdatum.",
        examples=[14],
        default=14,
        ge=0,
        le=365,
    )
    iban: str | None = Field(
        description="Optionale deutsche IBAN des Ausstellers ohne Leerzeichen.",
        default=None,
        pattern=r"^DE[0-9]{20}$",
    )
    bic: BIC | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optionale BIC zur IBAN mit 8 oder 11 Zeichen. Ausgabe in Großbuchstaben in PDF und XML.",
        examples=["TESTDEFFXXX"],
    )
    bank_name: BankName | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optionaler Bankname zur IBAN im PDF. 1 bis 160 Zeichen nach Entfernen von Leerraum an den Rändern.",
        examples=["Beispielbank"],
    )
    default_template: Template | None = Field(
        description="Vorgabe für Vorlage und Akzentfarbe neuer Rechnungen. Ohne Vorgabe gilt die klassische Vorlage.",
        default=None,
        exclude_if=lambda value: value is None,
    )

    @property
    def invoice_template(self) -> Template:
        return self.default_template or Template()

    @field_validator("default_tax_rate")
    @classmethod
    def validate_default_rate(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is not None and info.data.get("tax_category") == "small_business":
            raise ValueError("Small businesses cannot set a VAT rate")
        return value

    @field_validator("tax_number")
    @classmethod
    def check_tax_number(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not 10 <= sum(c.isdigit() for c in value) <= 13:
            raise ValueError("Invalid tax number length")
        return value

    @property
    def founding_mode(self) -> bool:
        return not (self.tax_number or self.vat_id)

    @field_validator("bic", "bank_name")
    @classmethod
    def require_account(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is not None and not info.data.get("iban"):
            raise ValueError("Bank details require an IBAN")
        return value

    @field_validator("iban")
    @classmethod
    def check_iban(cls, value: str | None) -> str | None:
        if value and int(value[4:] + "1314" + value[2:4]) % 97 != 1:
            raise ValueError("Invalid IBAN checksum")
        return value


class NewIssuer(Issuer):
    """Keep earlier stored profiles and issued snapshots readable."""

    @field_validator("tax_number")
    @classmethod
    def require_regional_format(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.replace(" ", "")
        if not re.fullmatch(
            r"(?:[0-9]{2,3}/[0-9]{3}/[0-9]{5}|[0-9]{3}/[0-9]{4}/[0-9]{4}|[0-9]{10}|[0-9]{13})",
            value,
        ):
            raise ValueError("Use a regional format or a supported numeric tax number")
        return value


class IssuerSnapshot(Record):
    issuer_id: UUID
    version: int = Field(ge=1)
    profile: Issuer
    logo: bytes | None = Field(default=None, repr=False, exclude=True)


class ServicePeriod(Record):
    start: date = Field(
        description="Erster Tag des Leistungszeitraums im Format JJJJ-MM-TT.",
        examples=["2026-11-01"],
    )
    end: date = Field(
        description="Letzter Tag des Leistungszeitraums im Format JJJJ-MM-TT. Darf nicht vor dem Beginn liegen.",
        examples=["2026-11-30"],
    )

    @field_validator("start", "end", mode="before")
    @classmethod
    def parse_date(cls, value: object) -> date:
        if isinstance(value, date):
            return value
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("Expected YYYY-MM-DD")
        return date.fromisoformat(value)

    @model_validator(mode="after")
    def check_period(self) -> Self:
        if self.start > self.end:
            raise ValueError("Reversed service period")
        return self


_WHOLE_QUANTITY = re.compile(r"^[1-9][0-9]{0,5}(?:[.]0{1,4})?(?![\s\S])")
type DiscountPercent = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        pattern=re.compile(
            r"^(?:[1-9][0-9]?(?:[.][0-9]{1,2})?|0[.](?:[1-9][0-9]?|0[1-9]))(?![\s\S])"
        ),
    ),
]


class InvoiceLine(Record):
    model_config = ConfigDict(
        json_schema_extra={
            "if": {"properties": {"unit": {"const": "LS"}}},
            "then": {"properties": {"quantity": {"pattern": _WHOLE_QUANTITY.pattern}}},
        }
    )
    description: Label = Field(
        description="Pflichtbezeichnung der abgerechneten Leistung, bis zu 160 Zeichen.",
        examples=["Softwareentwicklung"],
    )
    details: LineDetails | None = Field(
        description="Optionale Ergänzung zur Bezeichnung, bis zu 500 Zeichen und höchstens acht Eingabezeilen.",
        examples=["Import von Bestandsdaten\nAbgleich mit dem Kundenportal"],
        default=None,
        exclude_if=lambda value: value is None,
    )
    quantity: str = Field(
        description="Positive Dezimalmenge als Zeichenfolge mit höchstens vier Nachkommastellen und Punkt als Dezimaltrennzeichen.",
        examples=["32"],
        pattern=r"^(?:[1-9][0-9]{0,5}(?:\.[0-9]{1,4})?|0\.(?:[1-9][0-9]{0,3}|0[1-9][0-9]{0,2}|00[1-9][0-9]?|000[1-9]))$",
        max_length=11,
    )
    unit: Literal["HUR", "C62", "DAY", "LS", "WEE", "MON", "ANN", "KMT", "MIN"] = Field(
        description="Stunden (HUR), Stück (C62), Tage (DAY), ganze Pauschalen (LS), Wochen (WEE), Monate (MON), Jahre (ANN), Kilometer (KMT) oder Minuten (MIN).",
        examples=["HUR", "DAY", "LS", "MON"],
    )
    unit_net_cents: int = Field(
        description="Positiver Nettoeinzelpreis in ganzen Eurocent. Der Dienst berechnet die Positions- und Rechnungssummen.",
        examples=[10000],
        ge=1,
        le=999999999,
    )
    discount_percent: DiscountPercent | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optionaler Positionsrabatt von 0.01 bis 99.99 Prozent als Dezimaltext. Rabatt und verbleibender Nettobetrag müssen gerundet jeweils mindestens einen Cent betragen.",
        examples=["10", "2.5"],
    )
    tax_category: TaxCategory = Field(
        description="Steuerkategorie der Position. Sie muss zum Ausstellerprofil passen.",
        examples=["standard"],
    )
    tax_rate: TaxRate | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optionaler Steuersatz bei ausgewiesener Umsatzsteuer. Ohne Angabe gilt die Profilvorgabe. standard steht für 19 %, reduced für 7 %. Ein fester Satz ist als Dezimaltext von 0.01 bis 100 mit höchstens zwei Nachkommastellen anzugeben.",
        examples=["reduced", "5.5", "7.8"],
    )

    @model_validator(mode="after")
    def check_lump_sum(self) -> Self:
        if self.unit == "LS" and not _WHOLE_QUANTITY.fullmatch(self.quantity):
            raise ValueError("Lump sums require whole quantities")
        return self


ATTACHMENT_TYPES = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "heic": "image/heic",
    "heif": "image/heif",
}
_CONVERT_TO_JPEG = {"image/heic", "image/heif"}


class AttachmentError(ValueError):
    """The supplied file cannot be used as an invoice attachment."""

    def __init__(self, *args: object, reason: str = "", index: int | None = None):
        super().__init__(*args)
        self.reason = reason
        self.index = index


class Attachment(Record):
    model_config = ConfigDict(str_strip_whitespace=False)
    id: str = Field(
        description="Eindeutige Anlagenkennung für das zugehörige Dateifeld im Multipart-Auftrag. invoice ist reserviert.",
        examples=["hotel"],
        pattern=r"^[a-zA-Z0-9_-]{1,40}$",
    )
    filename: str = Field(
        description="Dateiname der Anlage ohne Pfad. Bei HEIC und HEIF wird ein JPEG mit der Endung .jpg ausgegeben.",
        examples=["Hotel.pdf"],
        max_length=120,
        pattern=r'^[^./\\:"<>|?*\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069][^/\\:"<>|?*\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]*\.(?:[pP][dD][fF]|[jJ][pP][eE]?[gG]|[pP][nN][gG]|[hH][eE][iI][cCfF])$',
    )
    description: Label | None = Field(
        default=None,
        description="Optionale Bezeichnung der Anlage für das Anlagenverzeichnis, bis zu 160 Zeichen.",
        examples=["Übernachtung in Berlin"],
    )
    strip_metadata: bool = Field(
        description="Entfernt bei Bildern auf Wunsch Metadaten. Bei HEIC und HEIF entfernt der Dienst die Quellmetadaten immer. Für PDF nicht zulässig.",
        examples=[True],
        default=False,
        exclude_if=lambda value: not value,
    )
    _content: bytes = PrivateAttr(default=b"")
    _page: bytes | None = PrivateAttr(default=None)
    _upload_digest: bytes = PrivateAttr(default=b"")

    @property
    def mime_type(self) -> str:
        return ATTACHMENT_TYPES[self.filename.rsplit(".", 1)[1].lower()]

    @property
    def output_filename(self) -> str:
        if self.mime_type in _CONVERT_TO_JPEG:
            return self.filename.rsplit(".", 1)[0] + ".jpg"
        return self.filename

    @model_validator(mode="after")
    def check_options(self) -> Self:
        if self.strip_metadata and self.mime_type == "application/pdf":
            raise ValueError("Metadata removal is only available for images")
        return self

    @property
    def page(self) -> bytes | None:
        return self._page

    @property
    def upload_digest(self) -> bytes:
        return self._upload_digest

    def prepared_image(self, content: bytes, page: bytes) -> Self:
        result = self.model_copy(
            update={
                "filename": self.output_filename,
                "strip_metadata": self.strip_metadata or self.mime_type in _CONVERT_TO_JPEG,
            }
        )
        result._content = content
        result._page = page
        # The approved image may have lost EXIF or been converted from HEIC.
        result._upload_digest = sha256(
            self.model_dump_json().encode() + sha256(self.content).digest()
        ).digest()
        return result

    @property
    def content(self) -> bytes:
        return self._content

    def with_content(self, data: bytes) -> Self:
        bound = self.model_copy()
        bound._content = data
        return bound


class InvoiceRequest(Record):
    schema_version: Literal["1"] = Field(description="Version des Auftragsformats.", examples=["1"])
    external_reference: Label | None = Field(
        default=None,
        description="Optionale Referenz zur Zuordnung beim Client. Sie ersetzt keinen Idempotenzschlüssel.",
        examples=["example-2026-11"],
    )
    # Keep the contact field path stable across changes to model validators.
    seller_contact: Annotated[Contact, Tag("Contact")] | Literal["none"] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Ohne Angabe oder bei null gilt der Profilkontakt. Ein Objekt ersetzt ihn vollständig für diesen Beleg. Der Wert none blendet ihn aus.",
    )
    customer: Customer = Field(
        description="Name, Anschrift und Eigenschaft des Rechnungsempfängers."
    )
    currency: Literal["EUR"] = Field(
        description="Währung der Rechnung als Code. Unterstützt wird EUR.", examples=["EUR"]
    )
    service_period: ServicePeriod = Field(
        description="Zeitraum der abgerechneten Leistung. Der Steuersatz ist unabhängig vom Zeitraum."
    )
    lines: list[InvoiceLine] = Field(
        description="Eine bis 100 Rechnungspositionen in der gewünschten Reihenfolge.",
        min_length=1,
        max_length=100,
    )
    payment_terms_days: int | None = Field(
        description="Optionale Zahlungsfrist in Kalendertagen ab Rechnungsdatum. Ohne Angabe gilt die Vorgabe des Ausstellers.",
        examples=[14],
        default=None,
        ge=0,
        le=365,
    )
    template: Template = Field(
        description="Optionale Auswahl von Vorlage und Akzent für diesen Beleg. Ohne Angabe gilt die Vorgabe des Ausstellers.",
        default_factory=Template,
    )
    attachments: list[Attachment] = Field(
        description="Bis zu fünf Anlagen in Ausgabereihenfolge. Die Originaldateien sind mit passenden Kennungen im Multipart-Auftrag zu senden.",
        default_factory=list,
        max_length=MAX_ATTACHMENTS,
        exclude_if=lambda value: not value,
    )

    def invoice_fields(self) -> dict[str, object]:
        # Preserve omitted defaults and the private bytes of bound uploads across request types.
        return {
            key: getattr(self, key)
            for key in InvoiceRequest.model_fields
            if key in self.model_fields_set
        }

    @field_validator("attachments")
    @classmethod
    def distinct_attachments(cls, files: list[Attachment]) -> list[Attachment]:
        ids = {file.id for file in files}
        names = {file.output_filename.casefold() for file in files}
        if "invoice" in ids or len(ids) != len(files) or len(names) != len(files):
            raise ValueError("Duplicate or reserved attachment identifier or filename")
        return files


type ResolvedRate = Annotated[
    str, StringConstraints(pattern=r"^(?:100|(?:0|[1-9][0-9]?)(?:[.][0-9]?[1-9])?)$")
]


class TaxGroup(Record):
    rate_percent: ResolvedRate
    net_cents: int
    tax_cents: int


class CalculatedInvoice(Record):
    line_net_cents: tuple[int, ...]
    line_discount_cents: tuple[Annotated[int, Field(ge=0)], ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    net_cents: int
    tax_cents: int
    gross_cents: int
    # Keep the original snapshot representation for single-rate invoices.
    tax_rate_percent: Annotated[int, Field(ge=0, le=100)] | ResolvedRate | None
    line_tax_rates: tuple[ResolvedRate, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    tax_groups: tuple[TaxGroup, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def check_rate_structure(self) -> Self:
        if self.line_discount_cents is not None and (
            len(self.line_discount_cents) != len(self.line_net_cents)
            or not any(self.line_discount_cents)
        ):
            raise ValueError("Invalid line discounts")
        if self.tax_rate_percent is None:
            if (
                not self.line_tax_rates
                or len(self.line_tax_rates) != len(self.line_net_cents)
                or not self.tax_groups
                or len(self.tax_groups) < 2
                or tuple(dict.fromkeys(self.line_tax_rates))
                != tuple(group.rate_percent for group in self.tax_groups)
            ):
                raise ValueError("Incomplete tax breakdown")
        elif self.line_tax_rates is not None or self.tax_groups is not None:
            raise ValueError("Ambiguous tax breakdown")
        return self

    @property
    def discounts(self) -> tuple[int, ...]:
        return self.line_discount_cents or (0,) * len(self.line_net_cents)

    @property
    def rates(self) -> tuple[str, ...]:
        if self.line_tax_rates is not None:
            return self.line_tax_rates
        return (str(self.tax_rate_percent),) * len(self.line_net_cents)

    @property
    def groups(self) -> tuple[TaxGroup, ...]:
        if self.tax_groups is not None:
            return self.tax_groups
        return (
            TaxGroup(
                rate_percent=str(self.tax_rate_percent),
                net_cents=self.net_cents,
                tax_cents=self.tax_cents,
            ),
        )


class Preview(Record):
    issuer: IssuerSnapshot
    request: InvoiceRequest
    totals: CalculatedInvoice
    issue_date: date
    due_date: date

    @property
    def seller_contact(self) -> Contact | None:
        contact = self.request.seller_contact
        if contact == "none":
            return None
        return contact or self.issuer.profile.contact


class OriginalReference(Record):
    number: str
    issue_date: date
    reason: Label


class IssuanceSnapshot(Preview):
    number: str
    original: OriginalReference | None = None


class IssueRequest(InvoiceRequest):
    email_to: Mailbox | None = Field(
        description="Optionale einzelne Empfängeradresse für den Versand des ausgestellten Originals. Erfordert zusätzlich invoice:send und gehört zum idempotenten Auftrag.",
        examples=["ziel@example.org"],
        default=None,
        exclude_if=lambda value: value is None,
    )
    replaces_invoice_id: UUID | None = Field(
        description="Optionale ID des zuvor vollständig stornierten Originalbelegs, den die neue Rechnung ersetzt.",
        examples=["00000000-0000-4000-8000-000000000001"],
        default=None,
        strict=False,
    )


class Cancellation(Record):
    reason: Label = Field(
        description="Begründung für das Vollstorno, die auf dem Stornobeleg erscheint.",
        examples=["Auftrag aufgehoben"],
    )
    email_to: Mailbox | None = Field(
        description="Optionale einzelne Empfängeradresse für den Versand des Stornobelegs. Erfordert zusätzlich invoice:send und gehört zum idempotenten Auftrag.",
        examples=["ziel@example.org"],
        default=None,
        exclude_if=lambda value: value is None,
    )


class InvoiceView(Record):
    id: UUID = Field(
        description="Eindeutige ID des Belegs im Unternehmenskonto.",
        examples=["00000000-0000-4000-8000-000000000001"],
    )
    number: str = Field(
        description="Für diesen Beleg vergebene Rechnungsnummer.", examples=["RE-2026-000001"]
    )
    status: str = Field(
        description="Bearbeitungsstatus des Belegs. Bei aktiver Archivierung folgt auf archive_pending die Freigabe als issued.",
        examples=["issued"],
    )
    issue_date: date = Field(description="Ausstellungsdatum des Belegs.", examples=["2026-12-19"])
    reference: str | None = Field(
        description="Optionale externe Referenz aus dem Auftrag.", examples=["example-2026-11"]
    )
    original_id: UUID | None = Field(
        description="ID des Originalbelegs, wenn dieser Beleg ein Vollstorno ist.",
        examples=["00000000-0000-4000-8000-000000000001"],
    )
    cancellation_id: UUID | None = Field(
        description="ID des ausgestellten Stornobelegs, sofern ein solcher Bezug besteht.",
        examples=["00000000-0000-4000-8000-000000000001"],
    )
    replaces_invoice_id: UUID | None = Field(
        description="ID des durch diese Neuausstellung ersetzten Originalbelegs, sofern angegeben.",
        examples=["00000000-0000-4000-8000-000000000001"],
    )
    net_cents: int = Field(
        description="Nettosumme in ganzen Eurocent. Beim Vollstorno ist der Betrag negativ.",
        examples=[320000],
    )
    tax_cents: int = Field(
        description="Steuersumme in ganzen Eurocent. Beim Vollstorno ist der Betrag negativ oder null.",
        examples=[60800],
    )
    gross_cents: int = Field(
        description="Bruttosumme in ganzen Eurocent. Beim Vollstorno ist der Betrag negativ.",
        examples=[380800],
    )
    sha256: str | None = Field(
        description="Gespeicherte SHA-256-Prüfsumme des Original-PDF als Hexadezimalwert, sofern vorhanden.",
        examples=["0000000000000000000000000000000000000000000000000000000000000000"],
    )
    error: str | None = Field(
        description="Optionale Fehlerkennung zum Bearbeitungsstatus.", examples=["archive_failed"]
    )
    rules: str = Field(
        description="Kennung der verwendeten Vorlage, des Rechnungsformats und der Steuerregeln.",
        examples=[
            "classic-1:0000000000000000000000000000000000000000000000000000000000000000 / Factur-X 1.09.2 EN16931 / tax de-3"
        ],
    )
    attachments: list[Attachment] = Field(
        description="Metadaten der ausgegebenen Anlagen in ihrer Ausgabereihenfolge. HEIC und HEIF werden als JPEG ausgegeben.",
        default_factory=list,
        exclude_if=lambda value: not value,
    )


class InvoicePage(Record):
    items: list[InvoiceView] = Field(
        description="Belege dieser Seite in absteigender Ausstellungsreihenfolge."
    )
    next_cursor: int | None = Field(
        description="Cursor für die nächste Seite. Ohne weiteren Eintrag ist der Wert null.",
        examples=[42],
    )
