import secrets
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices import issuance, jobs, ledger, mailing
from invoices.api_docs import INVOICE_EXAMPLE, RETRY_HEADER, errors, operation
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
from invoices.draft_contracts import DraftInput, DraftRef
from invoices.draft_routes import Reference
from invoices.errors import Error, Problem
from invoices.mail_contracts import DeliveryView, SendRequest
from invoices.originals import original_document
from invoices.persistence import drafts
from invoices.service import draft_invoice, fingerprint, prepare_preview
from invoices.uploads import bind

DIGEST_HEADER = {
    "Content-Digest": {
        "description": "SHA-256-Prüfsumme der übertragenen Bytes im Format sha-256=:Base64:.",
        "schema": {"type": "string"},
    }
}
BINARY = {"schema": {"type": "string", "format": "binary"}}


def binary_headers(disposition: str, example: str) -> dict[str, Any]:
    """Describe the headers shared by binary responses."""
    return {
        **DIGEST_HEADER,
        "Content-Disposition": {
            "description": disposition,
            "schema": {"type": "string"},
            "example": example,
        },
        "Cache-Control": {
            "description": "Die Antwort darf nicht zwischengespeichert werden.",
            "schema": {"type": "string", "const": "no-store"},
        },
    }


type InvoiceId = Annotated[UUID, Path(description="ID des Belegs im ausgewählten Unternehmen.")]

type Key = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        description="Eindeutiger Schlüssel je Auftrag. Bei Wiederholung denselben Wert und unveränderte Daten senden.",
        min_length=1,
        max_length=128,
        pattern=r"^[!-~]+$",
    ),
]
type Digest = Annotated[
    str | None,
    Header(
        alias="X-Preview-Fingerprint",
        description="Optionaler Fingerabdruck der bestätigten Vorschau. Bei Abweichung folgt HTTP 409.",
        pattern=r"^[a-f0-9]{64}$",
    ),
]


def berlin_today() -> date:
    return datetime.now(ZoneInfo("Europe/Berlin")).date()


def preview_response(
    payload: InvoiceRequest,
    current: IssuerSnapshot,
    expected: str | None = None,
    *,
    save_to: Engine | None = None,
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
    response = Response(
        pdf,
        media_type="application/pdf",
        headers={
            "X-Preview-Fingerprint": digest,
            "Content-Digest": content_digest(pdf),
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="entwurf.pdf"',
        },
    )
    if save_to is not None:
        draft = DraftInput(invoice=draft_invoice(payload, rendered=prepared.request))
        with Session(save_to) as session, session.begin():
            saved = drafts.create(session, current.issuer_id, draft)
        response.headers["X-Draft-Id"] = str(saved.id)
        response.headers["X-Draft-Version"] = str(saved.version)
    return response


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
    draft: DraftRef | None = None,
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
        draft=draft,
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
    original = original_document(db, archive, issuer.issuer_id, info)
    disposition = f'attachment; filename="{info.number}.{extension}"'
    media_type = f"application/{extension}"
    if attachment_id is None:
        data = original.pdf if extension == "pdf" else original.xml
    else:
        item = next((item for item in info.attachments if item.id == attachment_id), None)
        if item is None:
            raise ledger.MissingInvoice
        data = attachment_bytes(original.xml, item)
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
    db: Engine,
    archive: LocalArchive,
    authorize: Callable[[Scope], Callable[..., IssuerSnapshot]],
    prefix: str = "/v1",
) -> APIRouter:
    router = APIRouter(prefix=prefix + "/invoices")

    def invoice_path(request: Request) -> str:
        return prefix.format(**request.path_params) + "/invoices"

    reader = Depends(authorize("invoice:read"))

    location = {"description": "Relative URL für die Statusabfrage.", "schema": {"type": "string"}}
    submission_responses: dict[int | str, dict[str, Any]] = {
        **errors(404, 409, 413, 500),
        200: {
            "description": "Beleg ausgestellt und abrufbar.",
            "model": InvoiceView,
            "headers": {"Location": location},
        },
        202: {
            "description": "Auftrag angenommen. Bearbeitung oder Archivierung läuft noch.",
            "model": InvoiceView,
            "headers": {"Location": location, "Retry-After": RETRY_HEADER},
        },
        503: {
            "description": "Vorübergehend nicht verfügbar. Den unveränderten Auftrag mit demselben Schlüssel wiederholen.",
            "model": Error,
            "headers": {"Retry-After": RETRY_HEADER},
        },
    }

    @router.post(
        "",
        responses=submission_responses,
        **operation(
            "invoice:issue",
            "Rechnungen",
            "Rechnung verbindlich ausstellen",
            "Erzeugt eine nummerierte Rechnung und prüft das ZUGFeRD-PDF. Bei aktivem Archiv ist das Original erst nach dessen Bestätigung abrufbar. Ohne template gilt die Gestaltung des Ausstellers. Für email_to ist zusätzlich invoice:send erforderlich. Im Gründungsmodus ohne Steuerkennung ist die Ausstellung gesperrt (HTTP 409). Ein gespeicherter Entwurf kann mit X-Draft-Id und X-Draft-Version bei erfolgreicher Nummernvergabe entfernt werden. Dafür ist draft:manage erforderlich. Die vollständigen Rechnungsdaten sind weiterhin zu übermitteln.",
            example=INVOICE_EXAMPLE,
            api_prefix=prefix,
            multipart_model=IssueRequest,
        ),
    )
    def issue(
        request: Request,
        response: Response,
        payload: IssueRequest,
        key: Key,
        issuer: Annotated[IssuerSnapshot, Depends(authorize("invoice:issue"))],
        draft: Reference,
        expected: Digest = None,
    ) -> InvoiceView:
        if draft and "draft:manage" not in request.state.scopes:
            raise Problem(403, "forbidden", "Die Berechtigung für Entwürfe fehlt.")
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
            draft=draft,
            prefix=invoice_path(request),
        )

    @router.post(
        "/{invoice_id}/cancellations",
        responses=submission_responses,
        **operation(
            "invoice:cancel",
            "Rechnungen",
            "Rechnung vollständig stornieren",
            "Erstellt einen eigenen Gegenbeleg mit Bezug auf die ausgestellte Rechnung. Der Grund ist erforderlich. Das Original bleibt erhalten. Die API weist negative Summen aus. Für email_to ist zusätzlich invoice:send erforderlich.",
            example={"reason": "Auftrag aufgehoben"},
        ),
    )
    def cancel(
        request: Request,
        response: Response,
        invoice_id: InvoiceId,
        payload: Cancellation,
        key: Key,
        issuer: Annotated[IssuerSnapshot, Depends(authorize("invoice:cancel"))],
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
            payload,
            original_id=invoice_id,
            prefix=invoice_path(request),
        )

    sender = Depends(authorize("invoice:send"))

    @router.post(
        "/{invoice_id}/deliveries",
        status_code=202,
        responses={
            **errors(404, 409, 413),
            202: {
                "description": "Versandauftrag angenommen. Den Verlauf über Location prüfen.",
                "headers": {"Location": location},
            },
        },
        **operation(
            "invoice:send",
            "Versand",
            "E-Mail-Versand beauftragen",
            "Sendet das ausgestellte Original über die konfigurierte SMTP-Verbindung. Bei Wiederholung denselben Schlüssel, Beleg und Empfänger angeben. Für einen weiteren Versand einen neuen Schlüssel wählen.",
            example={"recipient": "buchhaltung@example.org"},
        ),
    )
    def send_invoice(
        invoice_id: InvoiceId,
        request: Request,
        response: Response,
        key: Key,
        payload: SendRequest,
        issuer: Annotated[IssuerSnapshot, sender],
    ) -> DeliveryView:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Location"] = f"{invoice_path(request)}/{invoice_id}/deliveries"
        return mailing.enqueue(db, issuer.issuer_id, invoice_id, request.state.actor, key, payload)

    @router.get(
        "/{invoice_id}/deliveries",
        responses=errors(404),
        **operation(
            "invoice:send",
            "Versand",
            "Versandverlauf abrufen",
            "Liefert Aufträge und Versuche für den Beleg. sent bezeichnet die Annahme durch den SMTP-Server. Bei unknown vor erneutem Versand die tatsächliche Annahme klären.",
        ),
    )
    def delivery_log(
        invoice_id: InvoiceId, response: Response, issuer: Annotated[IssuerSnapshot, sender]
    ) -> list[DeliveryView]:
        response.headers["Cache-Control"] = "no-store"
        return mailing.deliveries(db, issuer.issuer_id, invoice_id)

    @router.get(
        "",
        **operation(
            "invoice:read",
            "Rechnungen",
            "Rechnungen und Stornos auflisten",
            "Zeigt die Belege des Unternehmens in absteigender Reihenfolge. Filter lassen sich kombinieren. Für die nächste Seite next_cursor als cursor senden und die Filter beibehalten.",
        ),
    )
    def list_invoices(
        issuer: Annotated[IssuerSnapshot, reader],
        limit: Annotated[
            int, Query(ge=1, le=100, description="Höchstzahl der Belege je Seite.")
        ] = 50,
        cursor: Annotated[
            int | None,
            Query(
                ge=1,
                le=2**63 - 1,
                description="Fortsetzungswert aus next_cursor der vorherigen Seite.",
            ),
        ] = None,
        number: Annotated[
            str | None, Query(description="Vollständige Rechnungs- oder Stornonummer.")
        ] = None,
        status: Annotated[
            Literal["reserved", "archive_pending", "issued", "failed"] | None,
            Query(
                description="Bearbeitungsstatus. reserved und failed kommen bei älteren Belegen vor."
            ),
        ] = None,
        reference: Annotated[
            str | None, Query(description="Exakte externe Referenz des Auftrags.")
        ] = None,
        start: Annotated[
            date | None,
            Query(description="Erstes Ausstellungsdatum einschließlich, im Format JJJJ-MM-TT."),
        ] = None,
        end: Annotated[
            date | None,
            Query(description="Letztes Ausstellungsdatum einschließlich, im Format JJJJ-MM-TT."),
        ] = None,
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

    @router.get(
        "/{invoice_id}",
        responses=errors(404),
        **operation(
            "invoice:read",
            "Rechnungen",
            "Belegstatus und Summen abrufen",
            "Liefert Nummer, Status, Beträge, Bezüge zu anderen Belegen und Anlagen. Für den Download auf issued warten. Die Prüfsumme bezieht sich auf das gespeicherte PDF.",
        ),
    )
    def detail(invoice_id: InvoiceId, issuer: Annotated[IssuerSnapshot, reader]) -> InvoiceView:
        return ledger.detail(db, issuer.issuer_id, invoice_id)

    @router.get(
        "/{invoice_id}/attachments/{attachment_id}",
        response_class=Response,
        **operation(
            "invoice:read",
            "Dokumente",
            "Einzelne Anlage herunterladen",
            "Liest die im XML des Originals eingebettete Anlage anhand ihrer ID. HEIC und HEIF werden als konvertiertes JPEG zurückgegeben.",
        ),
        responses={
            **errors(404, 409),
            200: {
                "description": "Binärdaten der eingebetteten Anlage.",
                "headers": binary_headers(
                    "Download mit filename* in UTF-8. Nach der Konvertierung kann die Dateiendung .jpg sein.",
                    "attachment; filename*=UTF-8''Beleg.png",
                ),
                "content": {"application/pdf": BINARY, "image/jpeg": BINARY, "image/png": BINARY},
            },
        },
    )
    def attachment(
        invoice_id: InvoiceId,
        attachment_id: Annotated[
            str, Path(description="Kennung aus attachments des Belegs, kein Dateiname.")
        ],
        issuer: Annotated[IssuerSnapshot, reader],
    ) -> Response:
        return download(db, archive, invoice_id, issuer, "pdf", attachment_id)

    @router.get(
        "/{invoice_id}/pdf",
        response_class=Response,
        **operation(
            "invoice:read",
            "Dokumente",
            "Originalrechnung als PDF abrufen",
            "Liefert das gespeicherte ZUGFeRD-Original mit eingebettetem XML. Das gilt auch für Stornobelege.",
        ),
        responses={
            **errors(404, 409),
            200: {
                "description": "Gespeichertes Original als PDF.",
                "headers": binary_headers(
                    "Download mit Rechnungsnummer und der Endung .pdf.",
                    'attachment; filename="RE-2026-000001.pdf"',
                ),
                "content": {"application/pdf": BINARY},
            },
        },
    )
    def pdf(invoice_id: InvoiceId, issuer: Annotated[IssuerSnapshot, reader]) -> Response:
        return download(db, archive, invoice_id, issuer, "pdf")

    @router.get(
        "/{invoice_id}/xml",
        response_class=Response,
        **operation(
            "invoice:read",
            "Dokumente",
            "Eingebettetes Rechnungs-XML abrufen",
            "Liefert die unveränderten Bytes der im PDF eingebetteten factur-x.xml einschließlich möglicher Anlagen.",
        ),
        responses={
            **errors(404, 409),
            200: {
                "description": "Gespeichertes Original als XML.",
                "headers": binary_headers(
                    "Download mit Rechnungsnummer und der Endung .xml.",
                    'attachment; filename="RE-2026-000001.xml"',
                ),
                "content": {"application/xml": BINARY},
            },
        },
    )
    def xml(invoice_id: InvoiceId, issuer: Annotated[IssuerSnapshot, reader]) -> Response:
        return download(db, archive, invoice_id, issuer, "xml")

    return router
