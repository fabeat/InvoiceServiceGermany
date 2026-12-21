import asyncio
import logging
import re
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, FastAPI, Header, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Send
from starlette.types import Scope as ASGIScope

from invoices import jobs, ledger, mail_worker, mailing
from invoices.accounting import ExportBlocked
from invoices.api_docs import INTRO, INVOICE_EXAMPLE, errors, install_viewers, operation
from invoices.archive import ArchiveError
from invoices.archive_settings import (
    ArchiveChange,
    ArchiveView,
    get_settings,
    local_archive,
    update_settings,
)
from invoices.contracts import (
    MAX_BODY_BYTES,
    AttachmentError,
    InvoiceRequest,
    IssuerSnapshot,
    Scope,
)
from invoices.database import ApiKey, database_url, engine_for, key_digest, platform_event
from invoices.documents import DocumentRenderError, UnsupportedGlyph
from invoices.documents.finalize import ValidationFailed, ValidatorUnavailable
from invoices.domain.calculation import InvalidLines, UnsupportedPeriod
from invoices.draft_routes import draft_routes
from invoices.errors import Error, Problem
from invoices.export_routes import blocked_response, export_routes
from invoices.issuers import IssuerPatch, IssuerView, change_logo, change_profile, view
from invoices.mail_contracts import SMTPChange, SMTPView
from invoices.persistence import Conflict, get_issuer
from invoices.persistence.drafts import DraftConflict, MissingDraft
from invoices.persistence.platforms import (
    DuplicateCompany,
    PlatformKey,
    companies,
    register_company,
    resolve_company,
)
from invoices.platform_contracts import (
    REGISTRATION_EXAMPLE,
    Company,
    ExternalId,
    PlatformScope,
    Registration,
)
from invoices.routes import Digest, billing_routes, binary_headers, preview_response
from invoices.service import UnsupportedTaxGroup
from invoices.ui import ui_routes
from invoices.ui.access import ui_access
from invoices.uploads import MAX_UPLOAD_BYTES, UPLOAD_PATHS, bind, invalid_upload, unpack


def error_response(problem: Problem) -> JSONResponse:
    error = Error(
        code=problem.code, message=problem.message, field=problem.field, request_id=uuid4().hex
    )
    return JSONResponse(
        error.model_dump(), status_code=problem.status, headers={"Cache-Control": "no-store"}
    )


UUID_DASHED = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
UUID_TEXT = rf"(?:{UUID_DASHED}|[0-9a-fA-F]{{32}})"
# Match the UI's Starlette UUID converter and the draft endpoint's Pydantic UUID parser.
UI_UUID = r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}"
DRAFT_UUID = rf"(?:{UUID_TEXT}|\{{{UUID_DASHED}\}}|urn:uuid:{UUID_DASHED})"
ISSUER_PATH = r"v1/issuers/[a-z0-9][a-z0-9_-]{0,63}"
MULTIPART_PATH = re.compile(
    rf"/(?:{ISSUER_PATH}/invoices(?:/preview)?|ui/c/{UI_UUID}/(?:preview|issue)"
    rf"|(?:v1|{ISSUER_PATH}|ui(?:/c/{UI_UUID})?)/drafts(?:/{DRAFT_UUID})?)"
)


class BodyLimit:
    """Bound even chunked requests before parsing JSON or loading images."""

    def __init__(self, app: ASGIApp, ui_enabled: bool = False):
        self.ui_enabled = ui_enabled
        self.app = app

    async def __call__(self, scope: ASGIScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        multipart = (
            scope["method"] == "POST"
            and (
                scope["path"] in UPLOAD_PATHS or MULTIPART_PATH.fullmatch(scope["path"]) is not None
            )
            and (self.ui_enabled or not scope["path"].startswith("/ui/"))
            and Headers(scope=scope).get("content-type", "").split(";", 1)[0].strip().lower()
            == "multipart/form-data"
        )
        limit = MAX_UPLOAD_BYTES if multipart else MAX_BODY_BYTES
        data = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            data.extend(event.get("body", b""))
            if len(data) > limit:
                response = error_response(Problem(413, "too_large", "Die Anfrage ist zu groß."))
                await response(scope, receive, send)
                return
            if not event.get("more_body"):
                break

        try:
            body = await unpack(scope, data) if multipart else bytes(data)
        except Problem as exc:
            await error_response(exc)(scope, receive, send)
            return
        consumed = False

        async def replay() -> Message:
            nonlocal consumed
            if consumed:
                return await receive()
            consumed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


credential = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    description="Unternehmens- oder Plattformschlüssel mit den erforderlichen Rechten. Niemals als URL-Parameter übergeben.",
)


def create_app(engine: Engine | None = None, *, archive_root: Path | None = None) -> FastAPI:
    access = ui_access()
    db = engine if engine is not None else engine_for(database_url())

    archive = local_archive(archive_root)

    async def retry_jobs(stop: asyncio.Event, run: Callable[[], None]) -> None:
        while not stop.is_set():
            try:
                await asyncio.to_thread(run)
            except SQLAlchemyError:
                logging.getLogger(__name__).error("Invoice recovery database unavailable")
            try:
                await asyncio.wait_for(stop.wait(), timeout=15)
            except TimeoutError:
                continue

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        stop = asyncio.Event()
        tasks = [
            asyncio.create_task(retry_jobs(stop, fn))
            for fn in (lambda: jobs.recover(db, archive), lambda: mail_worker.recover(db, archive))
        ]
        try:
            yield
        finally:
            stop.set()
            await asyncio.gather(*tasks)
            if engine is None:
                db.dispose()

    app = FastAPI(
        title="Invoice Service Germany",
        version="0.1.0-dev",
        description=INTRO,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
        responses=errors(401, 403, 422, 503),
    )
    install_viewers(app)
    app.add_middleware(BodyLimit, ui_enabled=access is not None)

    @app.exception_handler(AttachmentError)
    async def invalid_attachment(_: Request, exc: AttachmentError) -> JSONResponse:
        return error_response(invalid_upload())

    @app.exception_handler(InvalidLines)
    async def invalid_lines(_: Request, exc: InvalidLines) -> JSONResponse:
        field = "lines"
        if exc.line_index is not None:
            field = f"body.lines.{exc.line_index}"
            if exc.field is not None:
                field += f".{exc.field}"
        message = "Bitte prüfen Sie Steuerkategorie, Steuersatz und Nettobeträge."
        if isinstance(exc, UnsupportedTaxGroup):
            message = (
                "Die ZUGFeRD-Prüfung unterstützt bei Steuersätzen unter 0,5 % "
                "keinen Steuerbetrag ab 0,50 € je Steuergruppe (BR-CO-17)."
            )
        elif exc.field == "tax_rate":
            message = "Bei der Kleinunternehmerregelung darf kein Steuersatz angegeben werden."
        return error_response(Problem(422, "invalid_lines", message, field))

    @app.exception_handler(UnsupportedPeriod)
    async def period_error(_: Request, exc: UnsupportedPeriod) -> JSONResponse:
        return error_response(
            Problem(
                422,
                "unsupported_period",
                "Bitte klären Sie den Steuersatz für diesen Leistungszeitraum.",
                "service_period",
            )
        )

    @app.exception_handler(UnsupportedGlyph)
    async def glyph_error(_: Request, exc: UnsupportedGlyph) -> JSONResponse:
        return error_response(
            Problem(
                422,
                "unsupported_glyph",
                "Die Vorlage unterstützt einzelne Zeichen oder die Schreibrichtung nicht.",
            )
        )

    @app.exception_handler(MissingDraft)
    async def draft_missing(_: Request, exc: MissingDraft) -> JSONResponse:
        return error_response(
            Problem(404, "draft_missing", "Der Entwurf ist nicht mehr verfügbar.")
        )

    @app.exception_handler(DraftConflict)
    async def draft_conflict(_: Request, exc: DraftConflict) -> JSONResponse:
        return error_response(
            Problem(
                409,
                "draft_changed",
                "Der Entwurf wurde inzwischen geändert. Bitte laden Sie ihn erneut.",
            )
        )

    @app.exception_handler(ledger.MissingInvoice)
    async def invoice_missing(_: Request, exc: ledger.MissingInvoice) -> JSONResponse:
        return error_response(Problem(404, "invoice_missing", "Die Rechnung wurde nicht gefunden."))

    @app.exception_handler(ledger.BillingConflict)
    async def invoice_conflict(_: Request, exc: ledger.BillingConflict) -> JSONResponse:
        return error_response(
            Problem(
                409,
                "invoice_conflict",
                "Bitte prüfen Sie den Belegstatus, den Auftrag und die Vorschau.",
            )
        )

    @app.exception_handler(ValidationFailed)
    async def validation_failed(_: Request, exc: ValidationFailed) -> JSONResponse:
        return error_response(
            Problem(422, "issuance_failed", "Die Prüfung des Belegs ist fehlgeschlagen.")
        )

    @app.exception_handler(ledger.IssuanceBusy)
    @app.exception_handler(ValidatorUnavailable)
    async def retry_issuance(_: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, ValidatorUnavailable):
            problem = Problem(
                503, "validator_unavailable", "Die Belegprüfung ist derzeit nicht verfügbar."
            )
        else:
            problem = Problem(503, "issuance_busy", "Bitte wiederholen Sie die Ausstellung.")
        response = error_response(problem)
        response.headers["Retry-After"] = "5"
        return response

    @app.exception_handler(OperationalError)
    async def database_error(_: Request, exc: OperationalError) -> JSONResponse:
        response = error_response(
            Problem(503, "database_unavailable", "Die Datenbank ist derzeit nicht verfügbar.")
        )
        response.headers["Retry-After"] = "5"
        return response

    @app.exception_handler(ArchiveError)
    async def archive_error(_: Request, exc: ArchiveError) -> JSONResponse:
        return error_response(
            Problem(503, "archive_unavailable", "Das Original ist derzeit nicht abrufbar.")
        )

    @app.exception_handler(DocumentRenderError)
    async def render_error(_: Request, exc: DocumentRenderError) -> JSONResponse:
        return error_response(
            Problem(500, "preview_failed", "Die Vorschau konnte nicht erstellt werden.")
        )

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

    def authenticate(
        session: Session,
        request: Request,
        token: str | None,
        required: PlatformScope,
        *,
        platform: bool,
    ) -> ApiKey | PlatformKey:
        key = None
        if token and len(request.headers.getlist("X-API-Key")) == 1:
            digest = key_digest(token)
            key = (
                session.get(PlatformKey, digest)
                if token.startswith("isgp_")
                else session.get(ApiKey, digest)
            )
        if key is None:
            raise Problem(401, "unauthorized", "Ein gültiger API-Schlüssel ist erforderlich.")
        if isinstance(key, PlatformKey) != platform or required not in key.scopes.split():
            raise Problem(403, "forbidden", "Die Berechtigung fehlt.")
        request.state.actor = key.digest
        request.state.scopes = key.scopes.split()
        return key

    def authorize(required: Scope) -> Callable[..., IssuerSnapshot]:
        def current(
            request: Request, token: Annotated[str | None, Depends(credential)]
        ) -> IssuerSnapshot:
            with Session(db) as session:
                key = authenticate(session, request, token, required, platform=False)
                assert isinstance(key, ApiKey)
                return get_issuer(session, key.issuer_id)

        return current

    def platform_access(required: PlatformScope) -> Callable[..., UUID]:
        def identify(request: Request, token: Annotated[str | None, Depends(credential)]) -> UUID:
            with Session(db) as session:
                key = authenticate(session, request, token, required, platform=True)
                assert isinstance(key, PlatformKey)
                return key.platform_id

        return identify

    def for_company(required: Scope) -> Callable[..., IssuerSnapshot]:
        def current(
            request: Request,
            platform_id: Annotated[UUID, Depends(platform_access(required))],
            external_id: Annotated[
                ExternalId, PathParam(description="Kennung des Unternehmens auf dieser Plattform.")
            ],
        ) -> IssuerSnapshot:
            with Session(db) as session:
                try:
                    issuer_id = resolve_company(session, platform_id, external_id)
                except LookupError:
                    raise Problem(404, "issuer_missing", "Unternehmen nicht gefunden.") from None
                issuer = get_issuer(session, issuer_id)
            # Do not upgrade a SQLite read snapshot to a writer under concurrent traffic.
            with Session(db) as session, session.begin():
                platform_event(
                    session,
                    platform_id,
                    request.state.actor,
                    "access:" + request.scope["endpoint"].__name__,
                    issuer_id,
                )
                return issuer

        return current

    @app.exception_handler(DuplicateCompany)
    async def duplicate_company(_: Request, exc: DuplicateCompany) -> JSONResponse:
        return error_response(
            Problem(
                409,
                "company_exists",
                "Diese Unternehmenskennung ist bereits vergeben.",
                "body.external_id",
            )
        )

    @app.post(
        "/v1/issuers",
        status_code=201,
        responses={
            **errors(409, 413),
            201: {
                "description": "Unternehmen angelegt.",
                "headers": {
                    "Location": {
                        "description": "Relative Adresse des neuen Ausstellerprofils auf dieser Plattform.",
                        "required": True,
                        "schema": {"type": "string"},
                        "example": "/v1/issuers/firm_123",
                    }
                },
            },
        },
        **operation(
            "issuer:create",
            "Plattform",
            "Unternehmen anlegen",
            "Nur für Plattformschlüssel. Legt ein neues Unternehmen mit einer innerhalb der Plattform eindeutigen Kennung an. Bestehende Unternehmen werden nicht übernommen.",
            example=REGISTRATION_EXAMPLE,
        ),
    )
    def create_company(
        registration: Registration,
        request: Request,
        response: Response,
        platform_id: Annotated[UUID, Depends(platform_access("issuer:create"))],
    ) -> Company:
        with Session(db) as session, session.begin():
            company = register_company(session, platform_id, registration)
            platform_event(
                session, platform_id, request.state.actor, "company:create", company.issuer_id
            )
            response.headers["Cache-Control"] = "no-store"
            response.headers["Location"] = f"/v1/issuers/{company.external_id}"
            return company

    @app.get(
        "/v1/issuers",
        **operation(
            "issuer:read",
            "Plattform",
            "Unternehmen auflisten",
            "Nur für Plattformschlüssel. Liefert ausschließlich die Unternehmen der eigenen Plattform.",
        ),
    )
    def list_companies(
        request: Request,
        response: Response,
        platform_id: Annotated[UUID, Depends(platform_access("issuer:read"))],
    ) -> list[Company]:
        with Session(db) as session, session.begin():
            response.headers["Cache-Control"] = "no-store"
            platform_event(session, platform_id, request.state.actor, "access:list_companies")
            return companies(session, platform_id)

    @app.exception_handler(Conflict)
    async def conflict_handler(_: Request, exc: Conflict) -> JSONResponse:
        return error_response(
            Problem(409, "issuer_changed", "Die Ausstellerdaten wurden inzwischen geändert.")
        )

    app.exception_handler(ExportBlocked)(blocked_response)
    for prefix, issuer_path, policy in (
        ("/v1", "/v1/issuer", authorize),
        ("/v1/issuers/{external_id}", "/v1/issuers/{external_id}", for_company),
    ):
        missing = errors(404) if policy is for_company else {}
        app.include_router(profile_routes(db, policy, prefix, issuer_path), responses=missing)
        app.include_router(
            draft_routes(db, policy("draft:manage")), prefix=prefix, responses=missing
        )
        app.include_router(billing_routes(db, archive, policy, prefix), responses=missing)
        app.include_router(export_routes(db, archive, policy, prefix), responses=missing)
    if access:
        app.include_router(ui_routes(db, archive, access))
    return app


def profile_routes(
    db: Engine,
    authorize: Callable[[Scope], Callable[..., IssuerSnapshot]],
    prefix: str,
    issuer_path: str,
) -> APIRouter:
    router = APIRouter()
    version_header = Header(
        alias="X-Issuer-Version",
        ge=1,
        description=f"Aktuelle Profilversion aus GET {issuer_path}. Bei HTTP 409 das Profil erneut laden.",
    )
    smtp_admin = Depends(authorize("smtp:manage"))

    @router.get(
        issuer_path + "/smtp",
        **operation(
            "smtp:manage",
            "Versand",
            "SMTP-Einstellungen lesen",
            "Zeigt den Versandmodus und die Verfügbarkeit des globalen Zugangs. Das gespeicherte Passwort wird nie ausgegeben.",
        ),
    )
    def smtp_settings(
        current: Annotated[IssuerSnapshot, smtp_admin], response: Response
    ) -> SMTPView:
        response.headers["Cache-Control"] = "no-store"
        return mailing.get_settings(db, current.issuer_id)

    @router.put(
        issuer_path + "/smtp",
        responses=errors(409, 413),
        **operation(
            "smtp:manage",
            "Versand",
            "SMTP-Einstellungen ändern",
            "Die SMTP-Version im JSON mitsenden. Bei company sind eigene Serverdaten erforderlich. Beim erstmaligen Einrichten oder Wechsel der Verbindung ein Passwort angeben. Der Wechsel zu disabled oder global entfernt den eigenen Zugang.",
            example={"version": 1, "mode": "disabled"},
        ),
    )
    def set_smtp(
        changes: SMTPChange, current: Annotated[IssuerSnapshot, smtp_admin], response: Response
    ) -> SMTPView:
        response.headers["Cache-Control"] = "no-store"
        return mailing.update_settings(db, current.issuer_id, changes)

    admin = Depends(authorize("archive:manage"))

    @router.get(
        issuer_path + "/archive",
        **operation(
            "archive:manage",
            "Archivierung",
            "Archivwahl abrufen",
            "Liefert den Archivmodus, seine eigene Versionsnummer und die Sperre des Unternehmens. Neue Konten beginnen mit dem lokalen Archiv.",
        ),
    )
    def archive_settings(
        current: Annotated[IssuerSnapshot, admin], response: Response
    ) -> ArchiveView:
        response.headers["Cache-Control"] = "no-store"
        return get_settings(db, current.issuer_id)

    @router.put(
        issuer_path + "/archive",
        responses=errors(409, 413),
        **operation(
            "archive:manage",
            "Archivierung",
            "Archiv für das Unternehmen auswählen",
            "Die aktuelle Archivversion mitsenden. Nach der ersten verbindlich gespeicherten Rechnung ist die Wahl gesperrt. S3 erfordert geprüften Object Lock im Compliance-Modus. Ein Wechsel von verschlüsseltem S3 auf S3 ohne clientseitige Verschlüsselung erfordert vor der ersten Rechnung ausdrücklich s3_encrypted: false. Bei disabled übernimmt der Client die Archivierung.",
            example={"version": 1, "mode": "local"},
        ),
    )
    def set_archive(
        changes: ArchiveChange, current: Annotated[IssuerSnapshot, admin], response: Response
    ) -> ArchiveView:
        response.headers["Cache-Control"] = "no-store"
        return update_settings(db, current.issuer_id, changes)

    @router.get(
        issuer_path,
        **operation(
            "issuer:read",
            "Aussteller",
            "Ausstellerprofil lesen",
            "Liefert das Profil des ausgewählten Unternehmens, die Versionsnummer, die Präfixsperre und den Logo-Status. Diese Version für Profil- und Logoänderungen verwenden.",
        ),
    )
    def issuer(
        current: Annotated[IssuerSnapshot, Depends(authorize("issuer:read"))], response: Response
    ) -> IssuerView:
        response.headers["Cache-Control"] = "no-store"
        with Session(db) as session:
            return view(session, current)

    @router.patch(
        issuer_path,
        responses=errors(409, 413),
        **operation(
            "issuer:write",
            "Aussteller",
            "Ausstellerprofil ändern",
            "Mindestens ein Feld angeben. Fehlende Felder bleiben unverändert. Bei Name, Straße, Ort, Postleitzahl, Steuernummer, USt-IdNr. und IBAN entfernt der Dienst umgebenden Leerraum vor der Prüfung. Mit null lassen sich Steuernummer, USt-IdNr., IBAN, Standardsteuersatz und Gestaltungsvorgabe entfernen. invoice_prefix lässt sich nur vor der ersten Nummernvergabe ändern. default_template ersetzt die gesamte Gestaltungsvorgabe. Bereits ausgestellte Belege bleiben unverändert.",
            example={
                "invoice_prefix": "FG-RE",
                "payment_terms_days": 14,
                "default_template": {"id": "modern", "accent": "#203C68"},
            },
        ),
    )
    def patch(
        changes: IssuerPatch,
        version: Annotated[int, version_header],
        response: Response,
        current: Annotated[IssuerSnapshot, Depends(authorize("issuer:write"))],
    ) -> IssuerView:
        response.headers["Cache-Control"] = "no-store"
        return change_profile(db, current, version, changes)

    @router.put(
        issuer_path + "/logo",
        responses=errors(409, 413),
        **operation(
            "issuer:write",
            "Aussteller",
            "Firmenlogo ersetzen",
            "Eine PNG-Datei als unveränderte Binärdaten senden. Grenzen sind 256 KiB Eingabe, 1024 × 1024 Pixel und 60 KiB nach Normalisierung. Profil und Logo teilen sich eine Versionsnummer.",
        ),
    )
    def upload(
        logo: Annotated[
            bytes,
            Body(
                media_type="image/png",
                description="PNG als Binärdaten ohne Base64-Kodierung.",
                json_schema_extra={"format": "binary"},
            ),
        ],
        version: Annotated[int, version_header],
        response: Response,
        current: Annotated[IssuerSnapshot, Depends(authorize("issuer:write"))],
    ) -> IssuerView:
        response.headers["Cache-Control"] = "no-store"
        return change_logo(db, current, version, logo)

    @router.post(
        prefix + "/invoices/preview",
        **operation(
            "invoice:preview",
            "Rechnungen",
            "PDF-Vorschau erstellen",
            "Erzeugt eine flüchtige PDF-Vorschau ohne Nummer. Nur bei persist=true speichert der Dienst nach erfolgreicher Prüfung zusätzlich einen neuen Entwurf mit Anlagen. Dafür ist draft:manage erforderlich. Jeder erfolgreiche Aufruf mit persist=true legt einen eigenen Entwurf an. Den Fingerabdruck für eine spätere Freigabe aufbewahren. Anlagen im Multipart-Format bei der Ausstellung unverändert erneut mitsenden.",
            example=INVOICE_EXAMPLE,
            api_prefix=prefix,
            multipart_model=InvoiceRequest,
        ),
        response_class=Response,
        responses={
            **errors(409, 413, 500),
            200: {
                "description": "PDF-Entwurf mit Freigabefingerabdruck.",
                "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
                "headers": {
                    **binary_headers(
                        "Vorschau zur Anzeige im Browser mit festem Dateinamen.",
                        'inline; filename="entwurf.pdf"',
                    ),
                    "X-Draft-Id": {
                        "description": "ID des neuen Entwurfs, nur bei persist=true.",
                        "schema": {"type": "string", "format": "uuid"},
                    },
                    "X-Draft-Version": {
                        "description": "Version des neuen Entwurfs, nur bei persist=true.",
                        "schema": {"type": "integer", "minimum": 1},
                    },
                    "X-Preview-Fingerprint": {
                        "description": "Prüfwert für die unveränderte Freigabe dieser Vorschau.",
                        "schema": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                    },
                },
            },
        },
    )
    def preview(
        request: Request,
        payload: InvoiceRequest,
        current: Annotated[IssuerSnapshot, Depends(authorize("invoice:preview"))],
        expected: Digest = None,
        persist: Annotated[
            Literal["true", "false"],
            Query(
                description="Nur true speichert zusätzlich die Eingaben mit Anlagen als neuen Entwurf."
            ),
        ] = "false",
    ) -> Response:
        if len(request.query_params.getlist("persist")) > 1:
            raise Problem(422, "invalid_draft", "Bitte geben Sie persist nur einmal an.")
        if persist == "true" and "draft:manage" not in request.state.scopes:
            raise Problem(403, "forbidden", "Die Berechtigung für Entwürfe fehlt.")
        return preview_response(
            bind(request, payload), current, expected, save_to=db if persist == "true" else None
        )

    return router
