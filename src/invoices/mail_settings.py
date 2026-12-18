import os
from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr, ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.errors import Problem
from invoices.mail_contracts import SMTPChange, SMTPServer, SMTPView
from invoices.persistence.archiving import lock_issuer
from invoices.persistence.mail import SMTPSetting
from invoices.persistence.models import IssuerRecord


@dataclass(frozen=True)
class Route:
    server: SMTPServer
    password: str = field(repr=False)
    mode: str

    @property
    def fingerprint(self) -> str:
        return sha256(f"{self.mode}|{self.server.model_dump_json()}".encode()).hexdigest()


def _global() -> Route | None:
    raw = os.getenv("SMTP_GLOBAL_CONFIG")
    password = os.getenv("SMTP_GLOBAL_PASSWORD")
    if not raw or not password:
        return None
    try:
        server = SMTPServer.model_validate_json(raw)
        SMTPChange(mode="company", version=1, server=server, password=SecretStr(password))
    except ValidationError:
        return None
    return Route(server, password, "global")


def _unavailable() -> Problem:
    return Problem(
        409, "smtp_unavailable", "Bitte prüfen Sie die SMTP-Einstellungen des Unternehmens."
    )


def _cipher() -> Fernet:
    try:
        return Fernet(os.environ["SMTP_ENCRYPTION_KEY"])
    except KeyError, ValueError:
        raise _unavailable() from None


def _binding(issuer_id: UUID, server: SMTPServer) -> bytes:
    return f"{issuer_id}|{server.host}|{server.port}|{server.security}|{server.username}\0".encode()


def _password(setting: SMTPSetting, server: SMTPServer) -> str:
    try:
        value = _cipher().decrypt(setting.ciphertext or "")
    except InvalidToken:
        raise _unavailable() from None
    prefix = _binding(setting.issuer_id, server)
    if not value.startswith(prefix):
        raise _unavailable()
    return value[len(prefix) :].decode("ascii")


def resolve(session: Session, issuer_id: UUID) -> Route:
    setting = session.get(SMTPSetting, issuer_id)
    if setting is None or setting.mode == "disabled":
        raise Problem(
            409, "smtp_disabled", "Der E-Mail-Versand ist für dieses Unternehmen deaktiviert."
        )
    if setting.mode == "global":
        route = _global()
        if route is None:
            raise _unavailable()
        return route
    if setting.mode != "company" or not setting.server:
        raise _unavailable()
    try:
        server = SMTPServer.model_validate_json(setting.server)
    except ValidationError:
        raise _unavailable() from None
    return Route(server, _password(setting, server), "company")


def _view(setting: SMTPSetting | None) -> SMTPView:
    return SMTPView.model_validate(
        {
            "mode": setting.mode if setting else "disabled",
            "version": setting.version if setting else 1,
            "server": SMTPServer.model_validate_json(setting.server)
            if setting and setting.server
            else None,
            "global_available": _global() is not None,
            "password_set": bool(setting and setting.ciphertext),
        }
    )


def get_settings(db: Engine, issuer_id: UUID) -> SMTPView:
    with Session(db) as session:
        if session.get(IssuerRecord, issuer_id) is None:
            raise LookupError("Issuer not found")
        return _view(session.get(SMTPSetting, issuer_id))


def update_settings(db: Engine, issuer_id: UUID, changes: SMTPChange) -> SMTPView:
    with Session(db) as session, session.begin():
        lock_issuer(session, issuer_id)
        setting = session.get(SMTPSetting, issuer_id)
        if setting is None:
            setting = SMTPSetting(issuer_id=issuer_id, version=1, mode="disabled")
            session.add(setting)
        if setting.version != changes.version:
            raise Problem(409, "smtp_changed", "Die SMTP-Einstellungen wurden inzwischen geändert.")
        server = changes.server
        if changes.mode == "global" and _global() is None:
            raise _unavailable()
        if server is None:
            setting.ciphertext = None
            setting.server = None
        else:
            if changes.password is not None:
                bound = _binding(issuer_id, server) + changes.password.get_secret_value().encode(
                    "ascii"
                )
                setting.ciphertext = _cipher().encrypt(bound).decode("ascii")
            else:
                if (
                    not setting.ciphertext
                    or not setting.server
                    or _binding(issuer_id, server)
                    != _binding(issuer_id, SMTPServer.model_validate_json(setting.server))
                ):
                    raise Problem(
                        422,
                        "smtp_password_required",
                        "Bitte geben Sie das SMTP-Passwort erneut ein.",
                        "body.password",
                    )
                _password(setting, server)
            setting.server = server.model_dump_json()
        setting.mode = changes.mode
        setting.version += 1
        return _view(setting)
