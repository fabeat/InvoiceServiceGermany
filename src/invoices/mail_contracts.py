from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, SecretStr, StringConstraints, model_validator

from invoices.contracts import Mailbox, Record

type MailMode = Literal["disabled", "company", "global"]
type DeliveryStatus = Literal["queued", "sending", "retry", "sent", "unknown", "failed"]


class SMTPServer(Record):
    model_config = ConfigDict(str_strip_whitespace=False)
    host: str = Field(
        description="Öffentlicher DNS-Name des SMTP-Servers.",
        examples=["smtp.example.org"],
        max_length=253,
        pattern=r"^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$",
    )
    port: Literal[465, 587] = Field(
        description="SMTP-Port. Port 465 benötigt direktes TLS, Port 587 benötigt STARTTLS.",
        examples=[587],
    )
    security: Literal["tls", "starttls"] = Field(
        description="Verbindungsschutz für den gewählten SMTP-Port.", examples=["starttls"]
    )
    username: str = Field(
        description="SMTP-Benutzername aus druckbaren ASCII-Zeichen ohne Leerzeichen.",
        examples=["rechnung@example.org"],
        pattern=r"^[!-~]{1,254}$",
    )
    sender: Mailbox = Field(
        description="Absenderadresse der versandten Rechnungsnachricht.",
        examples=["rechnung@example.org"],
    )
    sender_name: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f-\x9f\u2028\u2029]+$"
        ),
    ] = Field(
        description="Anzeigename des Absenders in der Rechnungsnachricht.",
        examples=["Musterfirma GmbH"],
    )

    @model_validator(mode="after")
    def check_transport(self) -> Self:
        if not self.sender_name.strip():
            raise ValueError("Missing sender name")
        if (self.port == 465) != (self.security == "tls"):
            raise ValueError("Port and TLS mode do not match")
        return self


class SMTPChange(Record):
    model_config = ConfigDict(str_strip_whitespace=False)
    mode: MailMode = Field(
        description="Versandart des Unternehmenskontos. company verwendet einen eigenen Server, global die Betreiberkonfiguration, disabled schaltet den Versand aus.",
        examples=["company"],
    )
    version: int = Field(
        description="Zuletzt gelesene Version der Versandeinstellungen für die Prüfung auf gleichzeitige Änderungen.",
        examples=[1],
        ge=1,
    )
    server: SMTPServer | None = Field(
        default=None, description="Eigene SMTP-Serverdaten. Nur für die Versandart company angeben."
    )
    password: SecretStr | None = Field(
        description="SMTP-Passwort für den eigenen Zugang. Beim unveränderten Zugang weglassen, um das gespeicherte Passwort beizubehalten.",
        default=None,
        repr=False,
        exclude=True,
        min_length=1,
        max_length=1024,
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
    mode: MailMode = Field(
        description="Aktuell gewählte Versandart des Unternehmenskontos.", examples=["disabled"]
    )
    version: int = Field(description="Aktuelle Version der Versandeinstellungen.", examples=[1])
    server: SMTPServer | None = Field(
        description="Gespeicherte eigene SMTP-Serverdaten, sofern vorhanden."
    )
    global_available: bool = Field(
        description="Zeigt an, ob eine formal gültige globale SMTP-Konfiguration vorliegt.",
        examples=[False],
    )
    password_set: bool = Field(
        description="Zeigt an, ob ein eigenes SMTP-Passwort gespeichert ist.", examples=[False]
    )


class SendRequest(Record):
    recipient: Mailbox = Field(
        description="Einzelne Empfängeradresse für den Versand des Originals.",
        examples=["ziel@example.org"],
    )


class AttemptView(Record):
    at: int = Field(
        description="Zeitpunkt des Ereignisses in Unix-Sekunden.", examples=[1797638400]
    )
    status: DeliveryStatus = Field(
        description="Versandstatus zum Zeitpunkt des Ereignisses.", examples=["sent"]
    )
    error: str | None = Field(
        description="Optionale Fehlerkennung für dieses Versandereignis.",
        examples=["acceptance_unclear"],
    )


class DeliveryView(Record):
    id: UUID = Field(
        description="Eindeutige ID des Versandauftrags.",
        examples=["00000000-0000-4000-8000-000000000001"],
    )
    recipient: Mailbox = Field(
        description="Empfängeradresse für diesen Versandauftrag.", examples=["ziel@example.org"]
    )
    status: DeliveryStatus = Field(
        description="Aktueller Versandstatus. unknown bedeutet, dass die Annahme durch den SMTP-Server unklar ist und keine automatische Wiederholung erfolgt.",
        examples=["queued"],
    )
    attempts: int = Field(description="Anzahl der bisher begonnenen Versandversuche.", examples=[1])
    error: str | None = Field(
        description="Optionale Fehlerkennung des Versandauftrags.", examples=["acceptance_unclear"]
    )
    created_at: int = Field(
        description="Zeitpunkt der Auftragserstellung in Unix-Sekunden.", examples=[1797638400]
    )
    next_attempt_at: int | None = Field(
        description="Frühester Zeitpunkt des nächsten Versuchs in Unix-Sekunden, falls eine Wiederholung geplant ist.",
        examples=[1797638460],
    )
    history: list[AttemptView] = Field(description="Chronologischer Verlauf der Versandereignisse.")
