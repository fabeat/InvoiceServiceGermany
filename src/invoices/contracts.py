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
    field_validator,
    model_validator,
)

MAX_BODY_BYTES = 262144
MAX_ATTACHMENTS = 5
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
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
type Mailbox = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        max_length=254,
        pattern=r"^[A-Za-z0-9_+%-]+(\.[A-Za-z0-9_+%-]+)*@([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$",
    ),
]
type Scope = Literal[
    "smtp:manage",
    "invoice:send",
    "issuer:read",
    "issuer:write",
    "archive:manage",
    "invoice:preview",
    "invoice:issue",
    "invoice:cancel",
    "invoice:read",
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True, strict=True)


class Address(Record):
    name: Label
    street: Label
    postal_code: str = Field(pattern=r"^[0-9]{5}$")
    city: Label
    country: Literal["DE"]


class Customer(Address):
    capacity: Literal["business", "private"]


type Accent = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        pattern=re.compile(r"^(?:teal|navy|berry|#[0-9a-fA-F]{6})(?![\s\S])"),
    ),
]


class Template(Record):
    id: Literal["classic", "modern", "minimal", "plain"] = "classic"
    accent: Accent | None = Field(default=None, exclude_if=lambda value: value is None)


class Issuer(Address):
    tax_number: str = Field(pattern=r"^[0-9][0-9/ ]{8,16}[0-9]$")
    tax_category: TaxCategory
    payment_terms_days: int = Field(default=14, ge=0, le=365)
    iban: str | None = Field(default=None, pattern=r"^DE[0-9]{20}$")
    default_template: Template | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def invoice_template(self) -> Template:
        return self.default_template or Template()

    @field_validator("tax_number")
    @classmethod
    def check_tax_number(cls, value: str) -> str:
        if not 10 <= sum(c.isdigit() for c in value) <= 13:
            raise ValueError("Invalid tax number length")
        return value

    @field_validator("iban")
    @classmethod
    def check_iban(cls, value: str | None) -> str | None:
        if value and int(value[4:] + "1314" + value[2:4]) % 97 != 1:
            raise ValueError("Invalid IBAN checksum")
        return value


class IssuerSnapshot(Record):
    issuer_id: UUID
    version: int = Field(ge=1)
    profile: Issuer
    logo: bytes | None = Field(default=None, repr=False, exclude=True)


class ServicePeriod(Record):
    start: date
    end: date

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


class InvoiceLine(Record):
    description: Label
    details: LineDetails | None = Field(default=None, exclude_if=lambda value: value is None)
    quantity: str = Field(
        pattern=r"^(?:[1-9][0-9]{0,5}(?:\.[0-9]{1,4})?|0\.(?:[1-9][0-9]{0,3}|0[1-9][0-9]{0,2}|00[1-9][0-9]?|000[1-9]))$",
        max_length=11,
    )
    unit: Literal["HUR", "C62"]
    unit_net_cents: int = Field(ge=1, le=999999999)
    tax_category: TaxCategory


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


class Attachment(Record):
    model_config = ConfigDict(str_strip_whitespace=False)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    filename: str = Field(
        max_length=120,
        pattern=r'^[^./\\:"<>|?*\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069][^/\\:"<>|?*\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]*\.(?:[pP][dD][fF]|[jJ][pP][eE]?[gG]|[pP][nN][gG]|[hH][eE][iI][cCfF])$',
    )
    description: Label | None = None
    strip_metadata: bool = Field(default=False, exclude_if=lambda value: not value)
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
    schema_version: Literal["1"]
    external_reference: Label | None = None
    customer: Customer
    currency: Literal["EUR"]
    service_period: ServicePeriod
    lines: list[InvoiceLine] = Field(min_length=1, max_length=100)
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    template: Template = Field(
        default_factory=Template,
        description="Omit to use the issuer's default template and accent.",
    )
    attachments: list[Attachment] = Field(
        default_factory=list, max_length=MAX_ATTACHMENTS, exclude_if=lambda value: not value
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


class CalculatedInvoice(Record):
    line_net_cents: tuple[int, ...]
    net_cents: int
    tax_cents: int
    gross_cents: int
    tax_rate_percent: Literal[0, 16, 19]


class Preview(Record):
    issuer: IssuerSnapshot
    request: InvoiceRequest
    totals: CalculatedInvoice
    issue_date: date
    due_date: date


class OriginalReference(Record):
    number: str
    issue_date: date
    reason: Label


class IssuanceSnapshot(Preview):
    number: str
    original: OriginalReference | None = None


class IssueRequest(InvoiceRequest):
    email_to: Mailbox | None = Field(default=None, exclude_if=lambda value: value is None)
    replaces_invoice_id: UUID | None = Field(default=None, strict=False)


class Cancellation(Record):
    reason: Label
    email_to: Mailbox | None = Field(default=None, exclude_if=lambda value: value is None)


class InvoiceView(Record):
    id: UUID
    number: str
    status: str
    issue_date: date
    reference: str | None
    original_id: UUID | None
    cancellation_id: UUID | None
    replaces_invoice_id: UUID | None
    net_cents: int
    tax_cents: int
    gross_cents: int
    sha256: str | None
    error: str | None
    rules: str
    attachments: list[Attachment] = Field(default_factory=list, exclude_if=lambda value: not value)


class InvoicePage(Record):
    items: list[InvoiceView]
    next_cursor: int | None
