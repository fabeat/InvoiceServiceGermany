import re
import sys
from base64 import b64encode
from dataclasses import dataclass
from datetime import date, datetime
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.accounting import ExportBlocked, export_archive, summarize, verify_period
from invoices.archive import ArchiveError, LocalArchive
from invoices.archive_settings import ArchiveChange, ArchiveView, get_settings, update_settings
from invoices.contracts import (
    MAX_ATTACHMENT_MIB,
    Cancellation,
    InvoiceRequest,
    InvoiceView,
    Issuer,
    IssueRequest,
    IssuerSnapshot,
)
from invoices.documents.cii import attachment_bytes
from invoices.documents.units import quantity_unit_label
from invoices.draft_routes import Reference, draft_routes
from invoices.errors import Problem
from invoices.export_contracts import PERIOD_PATTERN, ExportIssue, ExportSummary
from invoices.issuers import IssuerPatch, IssuerView, change_logo, change_profile, view
from invoices.mail_contracts import DeliveryView, SendRequest, SMTPChange, SMTPView
from invoices.mailing import (
    deliveries,
    enqueue,
)
from invoices.mailing import get_settings as get_mail_settings
from invoices.mailing import update_settings as update_mail_settings
from invoices.originals import original_document
from invoices.persistence import drafts, get_issuer
from invoices.persistence.billing import summary
from invoices.persistence.exports import history as export_history
from invoices.routes import berlin_today, dispatch, download, preview_response
from invoices.ui.access import Access, Admin, Grant, denied, single
from invoices.ui.admin import admin_routes, verified
from invoices.uploads import bind

DIRECTORY = Path(__file__).parent
STATES = {
    "reserved": "In Prüfung",
    "archive_pending": "Archivierung läuft",
    "issued": "Ausgestellt",
    "failed": "Fehlgeschlagen",
}
DELIVERY_STATES = {
    "queued": "In Warteschlange",
    "sending": "Versand läuft",
    "retry": "Erneuter Versuch geplant",
    "sent": "Vom SMTP-Server angenommen",
    "unknown": "Annahme unklar",
    "failed": "Fehlgeschlagen",
}
DELIVERY_ERRORS = {
    "acceptance_unclear": "Die Annahme durch den SMTP-Server ist unklar.",
    "delivery_unavailable": "Die Versandfreigabe ist vorübergehend nicht verfügbar.",
    "smtp_temporary": "Vorübergehender SMTP-Fehler.",
    "smtp_permanent": "Dauerhafter SMTP-Fehler.",
    "original_unavailable": "Das geprüfte Original ist nicht verfügbar.",
    "settings_changed": "Die SMTP-Einstellungen wurden geändert.",
    "smtp_unavailable": "Der SMTP-Dienst ist nicht verfügbar.",
}
MONTHS = (
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
)
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; frame-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


@cache
def _attachment_casefold() -> dict[str, str]:
    # JavaScript lacks full Unicode case folding. Use the same Unicode version as the API.
    return {
        char: folded
        for char in map(chr, range(sys.maxunicode + 1))
        if (folded := char.casefold()) != char
    }


def money(cents: int) -> str:
    euros, rest = divmod(abs(cents), 100)
    sign = "−" if cents < 0 else ""
    return sign + f"{euros:,}".replace(",", ".") + f",{rest:02d} €"


def accounting_selection(period: str, today: date) -> dict[str, object]:
    year, kind, month, quarter = today.year, "month", today.month, (today.month - 1) // 3 + 1
    if re.fullmatch(PERIOD_PATTERN, period):
        parts = period.split("-")
        year = int(parts[0])
        if len(parts) == 1:
            kind = "year"
        elif parts[1].startswith("Q"):
            kind, quarter = "quarter", int(parts[1][1:])
        else:
            month = int(parts[1])
    return {"year": year, "kind": kind, "month": month, "quarter": quarter}


def accounting_period(
    today: date,
    year: int | None,
    kind: Literal["year", "quarter", "month"],
    month: int | None,
    quarter: int | None,
) -> str:
    selected_year = year or today.year
    if kind == "year":
        return str(selected_year)
    if kind == "quarter":
        return f"{selected_year}-Q{quarter or (today.month - 1) // 3 + 1}"
    return f"{selected_year}-{month or today.month:02d}"


def accounting_url(period: str, cursor: int | None = None, *, root: str = "/ui") -> str:
    params: dict[str, str | int] = {"period": period}
    if cursor is not None:
        params["cursor"] = cursor
    return root + "/accounting?" + urlencode(params)


@dataclass(frozen=True)
class User:
    grant: Grant
    issuer: IssuerSnapshot

    @property
    def root(self) -> str:
        return f"/ui/c/{self.grant.issuer_id}" if self.grant.platform_id else "/ui"

    @property
    def scope(self) -> str:
        return sha256(f"{self.grant.actor}|{self.grant.issuer_id}".encode()).hexdigest()


def _defaults(user: User, today: str) -> dict[str, object]:
    profile = user.issuer.profile
    return {
        "schema_version": "1",
        "currency": "EUR",
        "customer": {
            "name": "",
            "street": "",
            "postal_code": "",
            "city": "",
            "country": "DE",
            "capacity": "business",
        },
        "service_period": {"start": today, "end": today},
        "lines": [
            {
                "description": "",
                "quantity": "1",
                "unit": "HUR",
                "unit_net_cents": 0,
                "tax_category": profile.tax_category,
            }
        ],
        "payment_terms_days": profile.payment_terms_days,
        "template": profile.invoice_template.model_dump(),
    }


type CopyMode = Literal["customer", "full"]


def _copy_source(
    db: Engine, archive: LocalArchive, user: User, source_id: UUID, mode: CopyMode, today: str
) -> dict[str, object]:
    issuer_id = user.grant.issuer_id
    with Session(db) as session:
        row = ledger.find(session, issuer_id, source_id)
        if row.status != "issued" or row.original_id is not None:
            raise ledger.BillingConflict("Only issued invoices can be copied")
        saved = ledger.snapshot(row)
        if saved.issuer.issuer_id != issuer_id or saved.number != row.number or saved.original:
            raise ArchiveError("Invoice identity mismatch")
        info = summary(row, None, saved)

    source = saved.request
    files: dict[str, str] = {}
    if mode == "customer":
        invoice = _defaults(user, today)
        invoice["customer"] = source.customer.model_dump(mode="json")
        # Leave the profile defaults live until the user overrides them.
        del invoice["template"], invoice["payment_terms_days"]
    else:
        invoice = source.model_dump(mode="json", exclude={"external_reference"})
        invoice.setdefault("attachments", [])
        invoice["payment_terms_days"] = (saved.due_date - saved.issue_date).days
        category = user.issuer.profile.tax_category
        for line in invoice["lines"]:
            line["tax_category"] = category
            if category == "small_business":
                line.pop("tax_rate", None)
        if source.attachments:
            original = original_document(db, archive, issuer_id, info)
            for item, metadata in zip(source.attachments, invoice["attachments"], strict=True):
                try:
                    content = attachment_bytes(original.xml, item)
                except ValueError:
                    raise ArchiveError("Invalid archived attachment") from None
                files[item.id] = b64encode(content).decode("ascii")
                # The archive already contains the sanitized version of the image.
                metadata.pop("strip_metadata", None)
    return {"number": info.number, "mode": mode, "invoice": invoice, "files": files}


def ui_routes(db: Engine, archive: LocalArchive, access: Access) -> APIRouter:
    templates = Environment(
        loader=FileSystemLoader(DIRECTORY / "templates"), autoescape=True, undefined=StrictUndefined
    )
    templates.globals["quantity_unit_label"] = quantity_unit_label
    templates.filters.update(
        money=money,
        draft_time=lambda value: (
            datetime.fromisoformat(value)
            .astimezone(ZoneInfo("Europe/Berlin"))
            .strftime("%d.%m.%Y %H:%M")
        ),
        datum=lambda d: d.strftime("%d.%m.%Y"),
        state=STATES.__getitem__,
        mail_time=lambda t: datetime.fromtimestamp(t, ZoneInfo("Europe/Berlin")).strftime(
            "%d.%m.%Y %H:%M"
        ),
        export_time=lambda d: d.astimezone(ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y %H:%M"),
    )

    def current(request: Request) -> User:
        with Session(db) as session:
            grant = verified(session, access, request)
            if isinstance(grant, Admin):
                if request.method == "GET" and request.url.path == "/ui/":
                    raise HTTPException(
                        303, headers={"Location": "/ui/admin", "Cache-Control": "no-store"}
                    )
                raise denied()
            try:
                issuer = get_issuer(session, grant.issuer_id)
            except LookupError:
                raise denied() from None
        return User(grant, issuer)

    auth = Depends(current)
    router = APIRouter(include_in_schema=False, dependencies=[auth])
    entry = APIRouter(prefix="/ui", include_in_schema=False)

    def authorized_asset(request: Request) -> None:
        with Session(db) as session:
            grant = verified(session, access, request)
            if isinstance(grant, Grant) and grant.platform_id is None:
                try:
                    get_issuer(session, grant.issuer_id)
                except LookupError:
                    raise denied() from None

    assets = APIRouter(include_in_schema=False, dependencies=[Depends(authorized_asset)])
    headers = {
        "Content-Security-Policy": CSP,
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }

    def page(
        name: str, user: User, *, profile: Issuer | None = None, **context: object
    ) -> HTMLResponse:
        editor = user.grant.role == "editor"
        html = templates.get_template(name).render(
            issuer=profile or user.issuer.profile,
            ui_root=user.root,
            is_admin=user.grant.platform_id is not None,
            settings_page=name.removesuffix(".html")
            if name in {"issuer.html", "archive.html", "smtp.html"}
            else None,
            csrf=access.token(user.grant),
            can_issue=editor,
            can_cancel=editor,
            can_manage_issuer=user.grant.manage_issuer,
            can_manage_archive=editor and user.grant.manage_archive,
            can_manage_smtp=editor and user.grant.manage_smtp,
            can_send_invoice=editor and user.grant.send_invoice,
            delivery_states=DELIVERY_STATES,
            delivery_errors=DELIVERY_ERRORS,
            **context,
        )
        return HTMLResponse(html, headers=headers)

    def asset(name: str, media_type: str) -> Response:
        return Response(
            (DIRECTORY / name).read_bytes(),
            media_type=media_type,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @assets.get("/style.css")
    def style() -> Response:
        return asset("style.css", "text/css")

    @assets.get("/app.js")
    def script() -> Response:
        return asset("app.js", "text/javascript")

    @assets.get("/http.js")
    def http_script() -> Response:
        return asset("http.js", "text/javascript")

    @assets.get("/design.js")
    def design_script() -> Response:
        return asset("design.js", "text/javascript")

    @assets.get("/tax-rate.js")
    def tax_rate_script() -> Response:
        return asset("tax-rate.js", "text/javascript")

    @assets.get("/design.css")
    def design_style() -> Response:
        return asset("design.css", "text/css")

    @assets.get("/issuer.js")
    def issuer_script() -> Response:
        return asset("issuer.js", "text/javascript")

    @assets.get("/issuer.css")
    def issuer_style() -> Response:
        return asset("issuer.css", "text/css")

    @assets.get("/accounting.js")
    def accounting_script() -> Response:
        return asset("accounting.js", "text/javascript")

    @assets.get("/admin.js")
    def admin_script() -> Response:
        return asset("admin.js", "text/javascript")

    @assets.get("/admin.css")
    def admin_style() -> Response:
        return asset("admin.css", "text/css")

    def manager(user: Annotated[User, auth]) -> IssuerSnapshot:
        if not user.grant.manage_issuer:
            raise denied()
        return user.issuer

    def version(request: Request, response: Response) -> int:
        values = request.headers.getlist("X-Issuer-Version")
        if len(values) != 1 or not re.fullmatch(r"[1-9][0-9]{0,9}", values[0]):
            raise Problem(422, "invalid_version", "Bitte prüfen Sie die Profilversion.")
        response.headers["Cache-Control"] = "no-store"
        return int(values[0])

    @router.get("/issuer", dependencies=[Depends(manager)])
    def issuer_page(user: Annotated[User, auth]) -> HTMLResponse:
        with Session(db) as session:
            settings = view(session, user.issuer)
        return page(
            "issuer.html",
            user,
            profile=settings.profile,
            version=settings.version,
            has_logo=settings.has_logo,
            invoice_prefix_locked=settings.invoice_prefix_locked,
            invoice_year=berlin_today().year,
        )

    @router.post("/issuer")
    def issuer_profile(
        changes: IssuerPatch,
        issuer: Annotated[IssuerSnapshot, Depends(manager)],
        expected: Annotated[int, Depends(version)],
    ) -> IssuerView:
        return change_profile(db, issuer, expected, changes)

    @router.post("/issuer/logo")
    def issuer_logo(
        logo: Annotated[bytes, Body(media_type="image/png")],
        issuer: Annotated[IssuerSnapshot, Depends(manager)],
        expected: Annotated[int, Depends(version)],
    ) -> IssuerView:
        return change_logo(db, issuer, expected, logo)

    def archive_manager(user: Annotated[User, auth]) -> User:
        if user.grant.role != "editor" or not user.grant.manage_archive:
            raise denied()
        return user

    @router.get("/archive")
    def archive_page(user: Annotated[User, Depends(archive_manager)]) -> HTMLResponse:
        settings = get_settings(db, user.grant.issuer_id)
        return page("archive.html", user, settings=settings)

    @router.post("/archive")
    def archive_settings(
        changes: ArchiveChange, user: Annotated[User, Depends(archive_manager)], response: Response
    ) -> ArchiveView:
        response.headers["Cache-Control"] = "no-store"
        return update_settings(db, user.grant.issuer_id, changes)

    @router.get("/archive.js", dependencies=[Depends(archive_manager)])
    def archive_script() -> Response:
        return asset("archive.js", "text/javascript")

    def smtp_manager(user: Annotated[User, auth]) -> User:
        if user.grant.role != "editor" or not user.grant.manage_smtp:
            raise denied()
        return user

    def sender(user: Annotated[User, auth]) -> User:
        if user.grant.role != "editor" or not user.grant.send_invoice:
            raise denied()
        return user

    @router.get("/smtp")
    def smtp_page(user: Annotated[User, Depends(smtp_manager)]) -> HTMLResponse:
        return page("smtp.html", user, settings=get_mail_settings(db, user.grant.issuer_id))

    @router.post("/smtp")
    def smtp_settings(
        changes: SMTPChange, user: Annotated[User, Depends(smtp_manager)], response: Response
    ) -> SMTPView:
        response.headers["Cache-Control"] = "no-store"
        return update_mail_settings(db, user.grant.issuer_id, changes)

    @router.get("/smtp.js", dependencies=[Depends(smtp_manager)])
    def smtp_script() -> Response:
        return asset("smtp.js", "text/javascript")

    @router.get("/delivery.js", dependencies=[Depends(sender)])
    def delivery_script() -> Response:
        return asset("delivery.js", "text/javascript")

    def editor_issuer(user: Annotated[User, auth]) -> IssuerSnapshot:
        if user.grant.role != "editor":
            raise denied()
        return user.issuer

    router.include_router(draft_routes(db, editor_issuer))

    @router.get("/")
    def listing(
        user: Annotated[User, auth],
        draft_offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
        q: Annotated[str, Query(max_length=160)] = "",
        status: Literal["", "issued", "reserved", "archive_pending", "failed"] = "",
        cursor: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    ) -> HTMLResponse:
        result = ledger.summaries(
            db,
            user.grant.issuer_id,
            search=q.strip(),
            status=status or None,
            cursor=cursor,
            limit=25,
        )
        next_url = None
        if result.next_cursor:
            next_url = (
                user.root
                + "/?"
                + urlencode({"q": q, "status": status, "cursor": result.next_cursor})
            )
        saved = None
        if user.grant.role == "editor":
            with Session(db) as session:
                saved = drafts.listing(session, user.grant.issuer_id, draft_offset)
                if draft_offset and not saved.items and saved.total:
                    draft_offset = (saved.total - 1) // drafts.PAGE_SIZE * drafts.PAGE_SIZE
                    saved = drafts.listing(session, user.grant.issuer_id, draft_offset)
        return page(
            "list.html",
            user,
            page=result,
            q=q,
            status=status,
            next_url=next_url,
            drafts=saved,
            draft_offset=draft_offset,
        )

    def accounting_view(
        user: User,
        period: str,
        cursor: int | None = None,
        issues: list[ExportIssue] | None = None,
        error: str | None = None,
        status_code: int = 200,
        summary: ExportSummary | None = None,
        verified: bool = False,
    ) -> HTMLResponse:
        if summary is None and error is None and issues is None:
            try:
                summary = summarize(db, user.grant.issuer_id, period)
            except ExportBlocked as exc:
                issues = exc.issues
                status_code = 409
            except Problem as exc:
                if exc.status != 422:
                    raise
                error = exc.message
                status_code = exc.status
        history = export_history(db, user.grant.issuer_id, cursor=cursor, limit=25)
        today = berlin_today()
        response = page(
            "accounting.html",
            user,
            selection=accounting_selection(period, today),
            months=MONTHS,
            current_year=today.year,
            period=period,
            summary=summary,
            verified=verified,
            issues=issues or [],
            error=error,
            history=history,
            retry_url=accounting_url(period, root=user.root),
            first_url=accounting_url(period, root=user.root) if cursor is not None else None,
            next_url=(
                accounting_url(period, history.next_cursor, root=user.root)
                if history.next_cursor is not None
                else None
            ),
        )
        response.status_code = status_code
        return response

    @router.get("/accounting")
    def accounting_page(
        user: Annotated[User, auth],
        period: Annotated[str | None, Query(max_length=7)] = None,
        year: Annotated[int | None, Query(ge=1000, le=9999)] = None,
        kind: Literal["year", "quarter", "month"] = "month",
        month: Annotated[int | None, Query(ge=1, le=12)] = None,
        quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
        cursor: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    ) -> HTMLResponse:
        today = berlin_today()
        if period is None:
            period = accounting_period(today, year, kind, month, quarter)
        return accounting_view(user, period, cursor)

    def accounting_fetch(request: Request) -> None:
        if request.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"):
            raise denied()

    @router.get("/accounting/check")
    def accounting_check(
        request: Request,
        user: Annotated[User, auth],
        period: Annotated[str, Query(max_length=7)],
        year: Annotated[int | None, Query(ge=1000, le=9999)] = None,
        kind: Literal["year", "quarter", "month"] = "month",
        month: Annotated[int | None, Query(ge=1, le=12)] = None,
        quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
    ) -> HTMLResponse:
        accounting_fetch(request)
        if year is not None:
            selected = accounting_period(berlin_today(), year, kind, month, quarter)
            if selected != period:
                return accounting_view(
                    user,
                    selected,
                    error="Die Auswahl wurde geändert. Bitte zeigen Sie den Zeitraum erneut an.",
                    status_code=409,
                )
        try:
            summary = verify_period(db, archive, user.grant.issuer_id, period)
        except ExportBlocked as exc:
            return accounting_view(user, period, issues=exc.issues, status_code=409, verified=True)
        except Problem as exc:
            if exc.status not in (422, 503):
                raise
            return accounting_view(user, period, error=exc.message, status_code=exc.status)
        return accounting_view(user, period, summary=summary, verified=True)

    @router.get("/accounting/download")
    def accounting_download(
        request: Request,
        user: Annotated[User, auth],
        period: Annotated[str, Query(max_length=7)],
        include_xml: bool = False,
    ) -> Response:
        accounting_fetch(request)
        try:
            return export_archive(
                db, archive, user.grant.issuer_id, "ui:" + user.grant.actor, period, include_xml
            )
        except ExportBlocked as exc:
            return accounting_view(user, period, issues=exc.issues, status_code=409)
        except Problem as exc:
            if exc.status not in (422, 503):
                raise
            return accounting_view(user, period, error=exc.message, status_code=exc.status)

    @router.get("/new")
    def new(
        request: Request,
        user: Annotated[User, auth],
        draft_id: UUID | None = None,
        source_id: UUID | None = None,
        copy_mode: CopyMode | None = None,
    ) -> HTMLResponse:
        if user.grant.role != "editor":
            raise denied()
        if (
            (source_id is None) != (copy_mode is None)
            or (draft_id is not None and source_id is not None)
            or any(
                len(request.query_params.getlist(key)) > 1
                for key in ("draft_id", "source_id", "copy_mode")
            )
        ):
            raise Problem(422, "invalid_input", "Bitte wählen Sie genau eine Quelle aus.")
        today = berlin_today().isoformat()
        draft = None
        copy_source = None
        if draft_id is not None:
            with Session(db) as session:
                draft = drafts.get(session, user.grant.issuer_id, draft_id).model_dump(
                    mode="json", exclude_unset=True
                )
        elif source_id is not None and copy_mode is not None:
            copy_source = _copy_source(db, archive, user, source_id, copy_mode, today)
        return page(
            "new.html",
            user,
            draft=draft,
            copy_source=copy_source,
            max_attachment_mib=MAX_ATTACHMENT_MIB,
            today=today,
            defaults=_defaults(user, today),
            scope=user.scope,
            default_tax_rate=user.issuer.profile.default_tax_rate,
            casefold=_attachment_casefold(),
        )

    @router.get("/form-settings")
    def settings(user: Annotated[User, auth]) -> JSONResponse:
        if user.grant.role != "editor":
            raise denied()
        profile = user.issuer.profile
        return JSONResponse(
            {
                "scope": user.scope,
                **({"contact": profile.contact.model_dump()} if profile.contact else {}),
                "founding_mode": profile.founding_mode,
                "template": profile.invoice_template.model_dump(),
                "tax_category": profile.tax_category,
                "default_tax_rate": profile.default_tax_rate,
                "payment_terms_days": profile.payment_terms_days,
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/invoices/{invoice_id}")
    def detail(invoice_id: UUID, user: Annotated[User, auth]) -> HTMLResponse:
        info = ledger.detail(db, user.grant.issuer_id, invoice_id)
        with Session(db) as session:
            snapshot = ledger.snapshot(ledger.find(session, user.grant.issuer_id, invoice_id))
            pending = ledger.pending_cancellation(session, user.grant.issuer_id, invoice_id)
        return page(
            "detail.html",
            user,
            invoice=info,
            snapshot=snapshot,
            pending_cancellation_id=pending,
            deliveries=(
                deliveries(db, user.grant.issuer_id, invoice_id)
                if info.status == "issued" and user.grant.send_invoice
                else []
            ),
        )

    @router.post("/invoices/{invoice_id}/deliveries")
    def send_invoice(
        request: Request,
        response: Response,
        invoice_id: UUID,
        payload: SendRequest,
        user: Annotated[User, Depends(sender)],
    ) -> DeliveryView:
        key = confirmed(request, "send")
        if ledger.detail(db, user.grant.issuer_id, invoice_id).status != "issued":
            raise Problem(
                409, "invoice_not_issued", "Nur ausgestellte Belege können versendet werden."
            )
        response.headers["Cache-Control"] = "no-store"
        return enqueue(db, user.grant.issuer_id, invoice_id, user.grant.actor, key, payload)

    @router.get("/invoices/{invoice_id}/attachments/{attachment_id}")
    def attachment(invoice_id: UUID, attachment_id: str, user: Annotated[User, auth]) -> Response:
        return download(db, archive, invoice_id, user.issuer, "pdf", attachment_id)

    @router.get("/invoices/{invoice_id}/{extension}")
    def original(
        invoice_id: UUID, extension: Literal["pdf", "xml"], user: Annotated[User, auth]
    ) -> Response:
        return download(db, archive, invoice_id, user.issuer, extension)

    @router.post("/preview")
    def preview(request: Request, payload: InvoiceRequest, user: Annotated[User, auth]) -> Response:
        return preview_response(bind(request, payload), user.issuer)

    def operation_key(request: Request) -> str:
        try:
            return str(UUID(single(request, "Idempotency-Key")))
        except ValueError:
            raise denied() from None

    def confirmed(request: Request, action: str) -> str:
        if single(request, "X-Confirm") != action:
            raise denied()
        return operation_key(request)

    @router.post("/issue/status")
    def issue_status(request: Request, user: Annotated[User, auth]) -> JSONResponse:
        invoice_id = ledger.issued_operation(
            db, user.grant.issuer_id, user.grant.actor, operation_key(request)
        )
        return JSONResponse(
            {"id": str(invoice_id) if invoice_id else None}, headers={"Cache-Control": "no-store"}
        )

    @router.post("/issue")
    def issue(
        request: Request,
        response: Response,
        payload: InvoiceRequest,
        user: Annotated[User, auth],
        draft: Reference,
    ) -> InvoiceView:
        key = confirmed(request, "issue")
        fingerprint = single(request, "X-Preview-Fingerprint")
        if not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
            raise denied()
        return dispatch(
            db,
            archive,
            user.grant.actor,
            response,
            user.issuer,
            key,
            IssueRequest.model_validate(bind(request, payload).invoice_fields()),
            expected=fingerprint,
            draft=draft,
            prefix=user.root + "/invoices",
        )

    @router.post("/invoices/{invoice_id}/cancel")
    def cancel(
        request: Request,
        response: Response,
        invoice_id: UUID,
        payload: Cancellation,
        user: Annotated[User, auth],
    ) -> InvoiceView:
        if "email_to" in payload.model_fields_set:
            raise Problem(
                422, "email_not_allowed", "Bitte verwenden Sie die separate Versandaktion."
            )
        return dispatch(
            db,
            archive,
            user.grant.actor,
            response,
            user.issuer,
            confirmed(request, "cancel"),
            payload,
            original_id=invoice_id,
            prefix=user.root + "/invoices",
        )

    administration = admin_routes(db, access, templates, headers)
    for prefix in ("", "/c/{company_id:uuid}"):
        scoped = APIRouter(prefix=prefix, include_in_schema=False)
        scoped.include_router(administration)
        scoped.include_router(router)
        scoped.include_router(assets)
        entry.include_router(scoped)
    return entry
