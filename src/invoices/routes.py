import secrets
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import Engine

from invoices import issuance, jobs, ledger, mailing
from invoices.archive import LocalArchive
from invoices.checksum import content_digest
from invoices.contracts import (
    Cancellation,
    InvoicePage,
    InvoiceRequest,
    InvoiceView,
    IssueRequest,
    IssuerSnapshot,
    Scope,
)
from invoices.documents import render_preview
from invoices.documents.cii import attachment_bytes
from invoices.documents.validation import embedded_xml
from invoices.errors import Error, Problem
from invoices.mail_contracts import DeliveryView, SendRequest
from invoices.originals import original_pdf
from invoices.service import fingerprint, prepare_preview
from invoices.uploads import MULTIPART, bind

DIGEST_HEADER = {"Content-Digest": {"schema": {"type": "string"}}}

type Key = Annotated[
    str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$")
]
type Digest = Annotated[
    str | None, Header(alias="X-Preview-Fingerprint", pattern=r"^[a-f0-9]{64}$")
]


def berlin_today() -> date:
    return datetime.now(ZoneInfo("Europe/Berlin")).date()


def preview_response(
    payload: InvoiceRequest, current: IssuerSnapshot, expected: str | None = None
) -> Response:
    prepared = prepare_preview(payload, current, berlin_today())
    digest = fingerprint(prepared)
    if expected and not secrets.compare_digest(expected, digest):
        raise Problem(
            409,
            "preview_changed",
            "Die Daten haben sich geändert. Bitte erstellen Sie eine neue Vorschau.",
        )
    pdf = render_preview(prepared)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "X-Preview-Fingerprint": digest,
            "Content-Digest": content_digest(pdf),
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="entwurf.pdf"',
        },
    )


def dispatch(
    db: Engine,
    archive: LocalArchive,
    actor: str,
    response: Response,
    issuer: IssuerSnapshot,
    key: str,
    payload: IssueRequest | Cancellation,
    original_id: UUID | None = None,
    expected: str | None = None,
    *,
    prefix: str = "/v1/invoices",
) -> InvoiceView:
    view = issuance.submit(
        db,
        archive,
        issuer,
        actor,
        key,
        payload,
        berlin_today(),
        original_id,
        expected,
    )
    if view.status == "failed":
        raise Problem(422, "issuance_failed", "Die Prüfung des Belegs ist fehlgeschlagen.")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"{prefix}/{view.id}"
    if view.status in jobs.ACTIVE:
        response.status_code = 202
        response.headers["Retry-After"] = "30"
    return view


def download(
    db: Engine,
    archive: LocalArchive,
    invoice_id: UUID,
    issuer: IssuerSnapshot,
    extension: str,
    attachment_id: str | None = None,
) -> Response:
    info = ledger.detail(db, issuer.issuer_id, invoice_id)
    if info.status != "issued" or not info.sha256:
        raise ledger.BillingConflict("Not issued")
    pdf = original_pdf(db, archive, issuer.issuer_id, info, info.sha256)
    disposition = f'attachment; filename="{info.number}.{extension}"'
    media_type = f"application/{extension}"
    if attachment_id is None:
        data = pdf if extension == "pdf" else embedded_xml(pdf)
    else:
        item = next((item for item in info.attachments if item.id == attachment_id), None)
        if item is None:
            raise ledger.MissingInvoice
        data = attachment_bytes(embedded_xml(pdf), item)
        media_type = item.mime_type
        disposition = "attachment; filename*=UTF-8''" + quote(item.filename, safe="")
    return Response(
        data,
        media_type=media_type,
        headers={
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
            "Content-Digest": content_digest(data),
            "Cache-Control": "no-store",
        },
    )


def billing_routes(
    db: Engine, archive: LocalArchive, authorize: Callable[[Scope], Callable[..., IssuerSnapshot]]
) -> APIRouter:
    router = APIRouter(prefix="/v1/invoices")
    reader = Depends(authorize("invoice:read"))

    location = {"schema": {"type": "string"}}
    retry = {"schema": {"type": "integer", "minimum": 1}}
    submission_responses: dict[int | str, dict[str, Any]] = {
        200: {"model": InvoiceView, "headers": {"Location": location}},
        202: {"model": InvoiceView, "headers": {"Location": location, "Retry-After": retry}},
        503: {"model": Error, "headers": {"Retry-After": retry}},
    }

    @router.post("", responses=submission_responses, openapi_extra=MULTIPART)
    def issue(
        request: Request,
        response: Response,
        payload: IssueRequest,
        key: Key,
        issuer: Annotated[IssuerSnapshot, Depends(authorize("invoice:issue"))],
        expected: Digest = None,
    ) -> InvoiceView:
        if payload.email_to and "invoice:send" not in request.state.scopes:
            raise Problem(403, "forbidden", "Die Versandberechtigung fehlt.")
        return dispatch(
            db,
            archive,
            request.state.actor,
            response,
            issuer,
            key,
            bind(request, payload),
            expected=expected,
        )

    @router.post("/{invoice_id}/cancellations", responses=submission_responses)
    def cancel(
        request: Request,
        response: Response,
        invoice_id: UUID,
        payload: Cancellation,
        key: Key,
        issuer: Annotated[IssuerSnapshot, Depends(authorize("invoice:cancel"))],
    ) -> InvoiceView:
        if payload.email_to and "invoice:send" not in request.state.scopes:
            raise Problem(403, "forbidden", "Die Versandberechtigung fehlt.")
        return dispatch(
            db, archive, request.state.actor, response, issuer, key, payload, original_id=invoice_id
        )

    sender = Depends(authorize("invoice:send"))

    @router.post(
        "/{invoice_id}/deliveries",
        status_code=202,
        responses={202: {"headers": {"Location": location}}},
    )
    def send_invoice(
        invoice_id: UUID,
        request: Request,
        response: Response,
        key: Key,
        payload: SendRequest,
        issuer: Annotated[IssuerSnapshot, sender],
    ) -> DeliveryView:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Location"] = f"/v1/invoices/{invoice_id}/deliveries"
        return mailing.enqueue(db, issuer.issuer_id, invoice_id, request.state.actor, key, payload)

    @router.get("/{invoice_id}/deliveries")
    def delivery_log(
        invoice_id: UUID, response: Response, issuer: Annotated[IssuerSnapshot, sender]
    ) -> list[DeliveryView]:
        response.headers["Cache-Control"] = "no-store"
        return mailing.deliveries(db, issuer.issuer_id, invoice_id)

    @router.get("")
    def list_invoices(
        issuer: Annotated[IssuerSnapshot, reader],
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        cursor: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
        number: str | None = None,
        status: Literal["reserved", "archive_pending", "issued", "failed"] | None = None,
        reference: str | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> InvoicePage:
        return ledger.summaries(
            db,
            issuer.issuer_id,
            limit=limit,
            cursor=cursor,
            number=number,
            status=status,
            reference=reference,
            start=start,
            end=end,
        )

    @router.get("/{invoice_id}")
    def detail(invoice_id: UUID, issuer: Annotated[IssuerSnapshot, reader]) -> InvoiceView:
        return ledger.detail(db, issuer.issuer_id, invoice_id)

    @router.get(
        "/{invoice_id}/attachments/{attachment_id}",
        response_class=Response,
        responses={
            200: {
                "headers": DIGEST_HEADER,
                "content": {"application/pdf": {}, "image/jpeg": {}, "image/png": {}},
            }
        },
    )
    def attachment(
        invoice_id: UUID, attachment_id: str, issuer: Annotated[IssuerSnapshot, reader]
    ) -> Response:
        return download(db, archive, invoice_id, issuer, "pdf", attachment_id)

    @router.get(
        "/{invoice_id}/pdf",
        response_class=Response,
        responses={200: {"headers": DIGEST_HEADER, "content": {"application/pdf": {}}}},
    )
    def pdf(invoice_id: UUID, issuer: Annotated[IssuerSnapshot, reader]) -> Response:
        return download(db, archive, invoice_id, issuer, "pdf")

    @router.get(
        "/{invoice_id}/xml",
        response_class=Response,
        responses={200: {"headers": DIGEST_HEADER, "content": {"application/xml": {}}}},
    )
    def xml(invoice_id: UUID, issuer: Annotated[IssuerSnapshot, reader]) -> Response:
        return download(db, archive, invoice_id, issuer, "xml")

    return router
