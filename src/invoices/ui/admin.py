"""Administration for an explicitly delegated platform."""

from dataclasses import dataclass
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse
from jinja2 import Environment
from pydantic import Field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices.contracts import Record, Scope
from invoices.database import (
    PLATFORM_SCOPES,
    ApiKey,
    issue_key,
    issue_platform_key,
    key_digest,
    platform_event,
)
from invoices.errors import Problem
from invoices.persistence import get_issuer
from invoices.persistence.platforms import (
    Platform,
    PlatformIssuer,
    PlatformKey,
    companies,
    register_company,
    resolve_company,
)
from invoices.platform_contracts import Company, ExternalId, PlatformScope, Registration
from invoices.ui.access import Access, Admin, Grant, denied


class Selection(Record):
    external_id: ExternalId


class KeyRequest(Record):
    kind: Literal["platform", "company"]
    scopes: list[PlatformScope] = Field(min_length=1, max_length=len(PLATFORM_SCOPES))


class Revocation(Record):
    kind: Literal["platform", "company"]
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


@dataclass(frozen=True)
class Administrator:
    platform_id: UUID
    issuer_id: UUID | None
    actor: str
    csrf: str


def verified(session: Session, access: Access, request: Request) -> Grant | Admin:
    grant = access.authorize(request)
    if isinstance(grant, Admin):
        if session.get(Platform, grant.platform_id) is None:
            raise denied()
    elif grant.platform_id is not None:
        link = session.get(PlatformIssuer, grant.issuer_id)
        if link is None or link.platform_id != grant.platform_id:
            raise denied()
    return grant


def admin_routes(
    db: Engine, access: Access, templates: Environment, headers: dict[str, str]
) -> APIRouter:
    router = APIRouter(include_in_schema=False)

    def administrator(request: Request, response: Response) -> Administrator:
        with Session(db) as session:
            grant = verified(session, access, request)
            if grant.platform_id is None:
                raise denied()
            response.headers["Cache-Control"] = "no-store"
            return Administrator(
                grant.platform_id,
                grant.issuer_id if isinstance(grant, Grant) else None,
                grant.actor,
                access.token(grant),
            )

    admin = Depends(administrator)

    @router.get("/admin")
    def administration(user: Annotated[Administrator, admin]) -> HTMLResponse:
        with Session(db) as session:
            platform = session.get_one(Platform, user.platform_id)
            choices = companies(session, user.platform_id)
            selected = next((item for item in choices if item.issuer_id == user.issuer_id), None)
            keys = [
                {"kind": "platform", "digest": key.digest, "scopes": key.scopes.split()}
                for key in session.scalars(
                    select(PlatformKey).where(PlatformKey.platform_id == user.platform_id)
                )
            ]
            if selected:
                keys.extend(
                    {"kind": "company", "digest": key.digest, "scopes": key.scopes.split()}
                    for key in session.scalars(
                        select(ApiKey).where(ApiKey.issuer_id == selected.issuer_id)
                    )
                )
            html = templates.get_template("admin.html").render(
                is_admin=True,
                csrf=user.csrf,
                platform_name=platform.name,
                companies=choices,
                selected=selected,
                keys=keys,
                scopes=PLATFORM_SCOPES,
                ui_root=f"/ui/c/{selected.issuer_id}" if selected else "/ui",
            )
            return HTMLResponse(html, headers=headers)

    @router.post("/admin/select")
    def select_company(data: Selection, user: Annotated[Administrator, admin]) -> Company:
        with Session(db) as session:
            try:
                issuer_id = resolve_company(session, user.platform_id, data.external_id)
            except LookupError:
                raise denied() from None
            profile = get_issuer(session, issuer_id).profile
            return Company(issuer_id=issuer_id, external_id=data.external_id, name=profile.name)

    @router.post("/admin/companies", status_code=201)
    def create(data: Registration, user: Annotated[Administrator, admin]) -> Company:
        with Session(db) as session, session.begin():
            company = register_company(session, user.platform_id, data)
            platform_event(
                session, user.platform_id, user.actor, "company:create", company.issuer_id
            )
            return company

    @router.post("/admin/keys", status_code=201)
    def provision(data: KeyRequest, user: Annotated[Administrator, admin]) -> dict[str, str]:
        with Session(db) as session, session.begin():
            if data.kind == "platform":
                token = issue_platform_key(
                    session, user.platform_id, tuple(data.scopes), actor=user.actor
                )
            else:
                if user.issuer_id is None or "issuer:create" in data.scopes:
                    raise denied()
                token = issue_key(
                    session, user.issuer_id, cast(tuple[Scope, ...], tuple(data.scopes))
                )
                platform_event(
                    session,
                    user.platform_id,
                    user.actor,
                    "company-key:create",
                    user.issuer_id,
                    key_digest(token),
                )
            return {"key": token, "digest": key_digest(token)}

    @router.post("/admin/revoke")
    def revoke(data: Revocation, user: Annotated[Administrator, admin]) -> dict[str, str]:
        with Session(db) as session, session.begin():
            if data.kind == "platform":
                key = session.scalar(
                    select(PlatformKey).where(
                        PlatformKey.digest == data.digest,
                        PlatformKey.platform_id == user.platform_id,
                    )
                )
            else:
                key = session.scalar(
                    select(ApiKey).where(
                        ApiKey.digest == data.digest, ApiKey.issuer_id == user.issuer_id
                    )
                )
            if key is None:
                raise Problem(404, "key_missing", "Schlüssel nicht gefunden.")
            platform_event(
                session,
                user.platform_id,
                user.actor,
                f"{data.kind}-key:revoke",
                user.issuer_id if data.kind == "company" else None,
                key.digest,
            )
            session.delete(key)
            return {"revoked": key.digest}

    return router
