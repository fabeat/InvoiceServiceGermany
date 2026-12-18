from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, SecretStr, StringConstraints, model_validator

from invoices.contracts import Mailbox, Record

type MailMode = Literal["disabled", "company", "global"]
type DeliveryStatus = Literal["queued", "sending", "retry", "sent", "unknown", "failed"]


class SMTPServer(Record):
    model_config = ConfigDict(str_strip_whitespace=False)
    host: str = Field(
        max_length=253, pattern=r"^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$"
    )
    port: Literal[465, 587]
    security: Literal["tls", "starttls"]
    username: str = Field(pattern=r"^[!-~]{1,254}$")
    sender: Mailbox
    sender_name: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f-\x9f\u2028\u2029]+$"
        ),
    ]

    @model_validator(mode="after")
    def check_transport(self) -> Self:
        if not self.sender_name.strip():
            raise ValueError("Missing sender name")
        if (self.port == 465) != (self.security == "tls"):
            raise ValueError("Port and TLS mode do not match")
        return self


class SMTPChange(Record):
    model_config = ConfigDict(str_strip_whitespace=False)
    mode: MailMode
    version: int = Field(ge=1)
    server: SMTPServer | None = None
    password: SecretStr | None = Field(
        default=None, repr=False, exclude=True, min_length=1, max_length=1024
    )

    @model_validator(mode="after")
    def check_mode(self) -> Self:
        if self.mode == "company":
            if self.server is None:
                raise ValueError("Company server required")
            if self.password is not None:
                value = self.password.get_secret_value()
                if not value.isascii() or not value.isprintable() or not value.strip():
                    raise ValueError("Invalid SMTP password")
        elif self.server is not None or self.password is not None:
            raise ValueError("Unexpected server settings")
        return self


class SMTPView(Record):
    mode: MailMode
    version: int
    server: SMTPServer | None
    global_available: bool
    password_set: bool


class SendRequest(Record):
    recipient: Mailbox


class AttemptView(Record):
    at: int
    status: DeliveryStatus
    error: str | None


class DeliveryView(Record):
    id: UUID
    recipient: Mailbox
    status: DeliveryStatus
    attempts: int
    error: str | None
    created_at: int
    next_attempt_at: int | None
    history: list[AttemptView]
