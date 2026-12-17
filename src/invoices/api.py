"""HTTP adapter. The credential, never a request field, selects the issuer."""

import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import Body, Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Message, Receive, Send
from starlette.types import Scope as ASGIScope

from invoices.contracts import (
    InvoiceRequest,
    Issuer,
    IssuerSnapshot,
    Label,
    Record,
    Scope,
    TaxCategory,
)
from invoices.database import ApiKey, database_url, engine_for, key_digest
from invoices.documents import DocumentRenderError, render_preview
from invoices.persistence import Conflict, get_issuer, update_issuer
from invoices.service import fingerprint, normalize_logo, prepare_preview


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str, field: str | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.field = field


class Error(Record):
    code: str
    message: str
    field: str | None
    request_id: str


def error_response(problem: Problem) -> JSONResponse:
    error = Error(
        code=problem.code, message=problem.message, field=problem.field, request_id=uuid4().hex
    )
    return JSONResponse(
        error.model_dump(), status_code=problem.status, headers={"Cache-Control": "no-store"}
    )


class BodyLimit:
    """Bound even chunked requests before parsing JSON or loading images."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: ASGIScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        data = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            data.extend(event.get("body", b""))
            if len(data) > 262144:
                response = error_response(Problem(413, "too_large", "Die Anfrage ist zu groß."))
                await response(scope, receive, send)
                return
            if not event.get("more_body"):
                break

        consumed = False

        async def replay() -> Message:
            nonlocal consumed
            if consumed:
                return await receive()
            consumed = True
            return {"type": "http.request", "body": bytes(data), "more_body": False}

        await self.app(scope, replay, send)


class IssuerPatch(Record):
    name: Label | None = None
    street: Label | None = None
    postal_code: str | None = None
    city: Label | None = None
    tax_number: str | None = None
    tax_category: TaxCategory | None = None
    payment_terms_days: int | None = None
    iban: str | None = None


class IssuerView(Record):
    version: int
    profile: Issuer
    has_logo: bool


def view(snapshot: IssuerSnapshot) -> IssuerView:
    return IssuerView(
        version=snapshot.version, profile=snapshot.profile, has_logo=snapshot.logo is not None
    )


credential = APIKeyHeader(name="X-API-Key", auto_error=False)
type Version = Annotated[int, Header(alias="X-Issuer-Version", ge=1)]
type Digest = Annotated[
    str | None, Header(alias="X-Preview-Fingerprint", pattern=r"^[a-f0-9]{64}$")
]


def create_app(engine: Engine | None = None) -> FastAPI:
    db = engine if engine is not None else engine_for(database_url())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if engine is None:
                db.dispose()

    app = FastAPI(
        title="Invoice Service Germany",
        version="0.1.0-dev",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
        responses={status: {"model": Error} for status in (401, 403, 409, 413, 422)},
    )
    app.add_middleware(BodyLimit)

    @app.exception_handler(Problem)
    async def problem_handler(_: Request, exc: Problem) -> JSONResponse:
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0]
        # Unknown field names and input values may contain customer data.
        path = None if first["type"] == "extra_forbidden" else ".".join(map(str, first["loc"]))
        return error_response(
            Problem(422, "invalid_input", "Bitte prüfen Sie die Eingabedaten.", path)
        )

    def authorize(required: Scope) -> Callable[..., IssuerSnapshot]:
        def current(token: Annotated[str | None, Depends(credential)]) -> IssuerSnapshot:
            with Session(db) as session:
                key = session.get(ApiKey, key_digest(token)) if token else None
                if key is None:
                    raise Problem(
                        401, "unauthorized", "Ein gültiger API-Schlüssel ist erforderlich."
                    )
                if required not in key.scopes.split():
                    raise Problem(403, "forbidden", "Die Berechtigung fehlt.")
                return get_issuer(session, key.issuer_id)

        return current

    def save(
        current: IssuerSnapshot, version: int, profile: Issuer, logo: bytes | None
    ) -> IssuerView:
        if version != current.version:
            raise Conflict()
        with Session(db) as session, session.begin():
            updated = update_issuer(session, current.issuer_id, version, profile, logo)
        return view(updated)

    @app.exception_handler(Conflict)
    async def conflict_handler(_: Request, exc: Conflict) -> JSONResponse:
        return error_response(
            Problem(409, "issuer_changed", "Die Ausstellerdaten wurden inzwischen geändert.")
        )

    @app.get("/v1/issuer")
    def issuer(
        current: Annotated[IssuerSnapshot, Depends(authorize("issuer:read"))], response: Response
    ) -> IssuerView:
        response.headers["Cache-Control"] = "no-store"
        return view(current)

    @app.patch("/v1/issuer")
    def patch(
        changes: IssuerPatch,
        version: Version,
        current: Annotated[IssuerSnapshot, Depends(authorize("issuer:write"))],
    ) -> IssuerView:
        if not changes.model_fields_set:
            raise Problem(422, "empty_patch", "Bitte geben Sie Änderungen an.")
        try:
            profile = Issuer.model_validate(
                current.profile.model_dump() | changes.model_dump(exclude_unset=True)
            )
        except ValidationError:
            raise Problem(422, "invalid_issuer", "Bitte prüfen Sie die Ausstellerdaten.") from None
        return save(current, version, profile, current.logo)

    @app.put("/v1/issuer/logo")
    def upload(
        logo: Annotated[bytes, Body(media_type="image/png")],
        version: Version,
        current: Annotated[IssuerSnapshot, Depends(authorize("issuer:write"))],
    ) -> IssuerView:
        try:
            clean = normalize_logo(logo)
            return save(current, version, current.profile, clean)
        except ValueError:
            raise Problem(
                422,
                "invalid_logo",
                "PNG mit höchstens 1024 × 1024 Pixeln und 60 KiB nach Verarbeitung erforderlich.",
            ) from None

    @app.post(
        "/v1/invoices/preview",
        response_class=Response,
        responses={
            200: {
                "content": {"application/pdf": {}},
                "headers": {"X-Preview-Fingerprint": {"schema": {"type": "string"}}},
            }
        },
    )
    def preview(
        payload: InvoiceRequest,
        current: Annotated[IssuerSnapshot, Depends(authorize("invoice:preview"))],
        expected: Digest = None,
    ) -> Response:
        try:
            prepared = prepare_preview(
                payload, current, datetime.now(ZoneInfo("Europe/Berlin")).date()
            )
        except ValueError:
            raise Problem(
                422, "invalid_lines", "Bitte prüfen Sie Steuerkategorie und Nettobeträge.", "lines"
            ) from None
        digest = fingerprint(prepared)
        if expected and not secrets.compare_digest(expected, digest):
            raise Problem(
                409,
                "preview_changed",
                "Die Daten haben sich geändert. Bitte erstellen Sie eine neue Vorschau.",
            )
        try:
            pdf = render_preview(prepared)
        except DocumentRenderError:
            raise Problem(
                500, "preview_failed", "Die Vorschau konnte nicht erstellt werden."
            ) from None
        return Response(
            pdf,
            media_type="application/pdf",
            headers={
                "X-Preview-Fingerprint": digest,
                "Cache-Control": "no-store",
                "Content-Disposition": 'inline; filename="entwurf.pdf"',
            },
        )

    return app
