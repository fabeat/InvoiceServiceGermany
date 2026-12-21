"""Authenticated downloads and summaries for the current issuer."""

from collections.abc import Callable
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from invoices.accounting import ExportBlocked, export_archive, summarize
from invoices.api_docs import operation
from invoices.archive import LocalArchive
from invoices.contracts import IssuerSnapshot, Scope
from invoices.export_contracts import PERIOD_PATTERN, ExportError, ExportHistory, ExportSummary
from invoices.persistence.exports import history
from invoices.routes import BINARY, binary_headers

type Period = Annotated[
    str,
    Query(
        pattern=PERIOD_PATTERN,
        description="Monat (2026-03), Quartal (2026-Q1) oder Jahr (2026) nach Ausstellungsdatum in Europe/Berlin. Keine zukünftigen Zeiträume.",
        examples=["2026-Q1"],
    ),
]

BLOCKED: dict[int | str, dict[str, Any]] = {
    409: {
        "description": "Unvollständiger Bestand. Betroffene Belegnummern und Gründe stehen in issues.",
        "model": ExportError,
    }
}


async def blocked_response(_: Request, exc: ExportBlocked) -> JSONResponse:
    error = ExportError(
        code="export_blocked",
        message="Der Export ist unvollständig. Bitte prüfen Sie die genannten Belege und versuchen Sie es erneut.",
        field=None,
        request_id=uuid4().hex,
        issues=exc.issues,
    )
    return JSONResponse(error.model_dump(), status_code=409, headers={"Cache-Control": "no-store"})


def export_routes(
    db: Engine,
    archive: LocalArchive,
    authorize: Callable[[Scope], Callable[..., IssuerSnapshot]],
    prefix: str = "/v1",
) -> APIRouter:
    router = APIRouter(prefix=prefix + "/exports/accounting")
    reader = Depends(authorize("invoice:read"))

    @router.get(
        "",
        response_class=Response,
        **operation(
            "invoice:read",
            "Buchhaltung",
            "Buchhaltungs-ZIP herunterladen",
            f"Mit `GET {prefix}/exports/accounting?period=2026-Q1&include_xml=true` ein ZIP inklusive XML abrufen. Unverschlüsseltes ZIP mit Original-PDFs, CSV und Prüfsummenmanifest. Laufende Perioden sind Zwischenstände. Bei fehlenden Originalen erfolgt kein Download. Der Verlauf dokumentiert die Erstellung unabhängig vom Empfang.",
        ),
        responses={
            **BLOCKED,
            200: {
                "description": "Vollständig erstelltes, unverschlüsseltes ZIP.",
                "headers": binary_headers(
                    "Dateiname mit Zeitraum und gegebenenfalls Stichtag.",
                    'attachment; filename="Buchhaltung_2026-Q1.zip"',
                ),
                "content": {"application/zip": BINARY},
            },
        },
    )
    def download_accounting(
        request: Request,
        issuer: Annotated[IssuerSnapshot, reader],
        period: Period,
        include_xml: Annotated[
            bool,
            Query(
                description="Eingebettetes Original-XML zusätzlich als eigene Datei je Beleg aufnehmen."
            ),
        ] = False,
    ) -> Response:
        return export_archive(
            db, archive, issuer.issuer_id, "api:" + request.state.actor, period, include_xml
        )

    @router.get(
        "/summary",
        responses=BLOCKED,
        **operation(
            "invoice:read",
            "Buchhaltung",
            "Zeitraum zusammenfassen",
            "Zeigt die Beleganzahl und vorzeichenrichtige Summen in Cent, ohne einen Export zu speichern. Die Originaldateien werden beim Download geprüft.",
        ),
    )
    def accounting_summary(
        response: Response, issuer: Annotated[IssuerSnapshot, reader], period: Period
    ) -> ExportSummary:
        response.headers["Cache-Control"] = "no-store"
        return summarize(db, issuer.issuer_id, period)

    @router.get(
        "/history",
        **operation(
            "invoice:read",
            "Buchhaltung",
            "Exportverlauf anzeigen",
            "Neueste Versuche zuerst. Für ältere Einträge next_cursor als cursor senden. Die ZIP-Dateien selbst werden verworfen.",
        ),
    )
    def export_history(
        response: Response,
        issuer: Annotated[IssuerSnapshot, reader],
        cursor: Annotated[
            int | None, Query(ge=1, le=2**63 - 1, description="Fortsetzungswert aus next_cursor.")
        ] = None,
        limit: Annotated[
            int, Query(ge=1, le=100, description="Höchstzahl der Versuche je Seite.")
        ] = 25,
    ) -> ExportHistory:
        response.headers["Cache-Control"] = "no-store"
        return history(db, issuer.issuer_id, cursor, limit)

    return router
