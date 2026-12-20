import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from time import time
from typing import Literal
from uuid import UUID

from fastapi import Request
from pydantic import BaseModel, ConfigDict, StrictBool, TypeAdapter

from invoices.errors import Problem


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: str
    sub: str

    @property
    def actor(self) -> str:
        identity = json.dumps(["ui", self.provider, self.sub])
        return hashlib.sha256(identity.encode()).hexdigest()


class Admin(Identity):
    role: Literal["admin"]
    platform_id: UUID


class Grant(Identity):
    issuer_id: UUID
    role: Literal["viewer", "editor"]
    manage_issuer: StrictBool = False
    manage_archive: StrictBool = False
    manage_smtp: StrictBool = False
    send_invoice: StrictBool = False

    platform_id: UUID | None = None


def single(request: Request, name: str) -> str:
    values = request.headers.getlist(name)
    if len(values) != 1:
        raise denied()
    return values[0]


def denied() -> Problem:
    return Problem(403, "ui_forbidden", "Für diese Aktion fehlt die Berechtigung.")


@dataclass(frozen=True)
class Access:
    origin: str
    secret: bytes = field(repr=False)
    grants: dict[str, Grant | Admin] = field(repr=False)

    def token(self, grant: Grant | Admin, nonce: str | None = None) -> str:
        nonce = nonce or f"{int(time())}.{secrets.token_hex(16)}"
        binding = f"ui-csrf|{self.origin}|{grant.actor}|{grant.platform_id}|{grant.role}|"
        if isinstance(grant, Grant):
            binding += (
                f"{grant.issuer_id}|{grant.manage_issuer}|{grant.manage_archive}|"
                f"{grant.manage_smtp}|{grant.send_invoice}|"
            )
        binding += nonce
        return nonce + "." + hmac.digest(self.secret, binding.encode(), "sha256").hex()

    def authorize(self, request: Request) -> Grant | Admin:
        proof = single(request, "X-UI-Proxy-Secret")
        host = single(request, "Host")
        if not hmac.compare_digest(self.secret, proof.encode()):
            raise denied()
        try:
            host_origin = canonical_origin("https://" + host)
        except ValueError:
            raise denied() from None
        if host_origin != self.origin:
            raise denied()
        grant = self.grants.get(single(request, "Remote-Sub"))
        if grant is None:
            raise denied()
        company_id = request.path_params.get("company_id")
        if company_id is not None:
            if not isinstance(grant, Admin):
                raise denied()
            # The database membership check follows before any access to company data.
            grant = Grant(
                provider=grant.provider,
                sub=grant.sub,
                issuer_id=company_id,
                platform_id=grant.platform_id,
                role="editor",
                manage_issuer=True,
                manage_archive=True,
                manage_smtp=True,
                send_invoice=True,
            )
        if request.method == "POST":
            if grant.role == "viewer" or single(request, "Origin") != self.origin:
                raise denied()
            media_type = single(request, "Content-Type").split(";", 1)[0].strip().lower()
            if getattr(request.scope.get("route"), "name", None) == "issuer_logo":
                if media_type != "image/png":
                    raise Problem(
                        415, "png_required", "Bitte senden Sie eine PNG-Datei.", "body.logo"
                    )
            elif media_type != "application/json":
                raise Problem(415, "json_required", "Bitte senden Sie JSON.")
            csrf = single(request, "X-CSRF-Token")
            if not re.fullmatch(r"[0-9]{10}\.[0-9a-f]{32}\.[0-9a-f]{64}", csrf):
                raise denied()
            nonce, _ = csrf.rsplit(".", 1)
            if not 0 <= time() - int(nonce.split(".")[0]) <= 3600 or not hmac.compare_digest(
                self.token(grant, nonce), csrf
            ):
                raise Problem(403, "ui_expired", "Bitte laden Sie die Seite neu.")
        return grant


def canonical_origin(value: str) -> str:
    match = re.fullmatch(r"(?ai:https)://([A-Za-z0-9.-]+)(?::([0-9]{1,5}))?", value)
    if not match:
        raise ValueError
    hostname, port_text = match.groups()
    if len(hostname) > 253 or not all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
        for label in hostname.split(".")
    ):
        raise ValueError
    port = int(port_text) if port_text else 443
    if not 1 <= port <= 65535:
        raise ValueError
    suffix = f":{port}" if port != 443 else ""
    return f"https://{hostname.lower()}{suffix}"


def _configuration() -> Access:
    origin = canonical_origin(os.environ["UI_ORIGIN"])
    provider = os.environ["UI_PROVIDER"]
    secret = os.environ["UI_PROXY_SECRET"]
    if (
        not provider.strip()
        or provider != provider.strip()
        or not re.fullmatch("[a-zA-Z0-9_-]{32,256}", secret)
    ):
        raise ValueError
    grants: dict[str, Grant | Admin] = {}
    for grant in TypeAdapter(list[Grant | Admin]).validate_json(os.environ["UI_ACCESS"]):
        if (
            grant.provider != provider
            or (isinstance(grant, Grant) and grant.platform_id is not None)
            or (
                isinstance(grant, Grant)
                and (
                    grant.manage_issuer
                    or grant.manage_archive
                    or grant.manage_smtp
                    or grant.send_invoice
                )
                and grant.role != "editor"
            )
            or not re.fullmatch(r"[!-~]{1,255}", grant.sub)
            or "," in grant.sub
            or grant.sub in grants
        ):
            raise ValueError
        grants[grant.sub] = grant
    if not grants:
        raise ValueError
    return Access(origin, secret.encode(), grants)


def ui_access() -> Access | None:
    enabled = os.environ.get("UI_ENABLED", "false").strip().lower()
    if enabled == "false":
        return None
    if enabled != "true":
        raise ValueError("UI_ENABLED muss true oder false sein.")
    try:
        return _configuration()
    except ValueError, KeyError:
        raise ValueError(
            "Ungültige UI-Konfiguration. Bitte UI_ORIGIN, UI_PROXY_SECRET, UI_PROVIDER und UI_ACCESS prüfen."
        ) from None
