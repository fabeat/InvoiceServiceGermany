"""Shared draft operations for company keys, platform keys and authenticated editors."""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api_docs import INVOICE_EXAMPLE, errors, operation
from invoices.contracts import IssuerSnapshot
from invoices.draft_contracts import (
    DraftInput,
    DraftPage,
    DraftRef,
    DraftUpdate,
    DraftVersion,
    DraftView,
)
from invoices.errors import Problem
from invoices.persistence import drafts


def draft_reference(
    request: Request,
    draft_id: Annotated[
        UUID | None,
        Header(
            alias="X-Draft-Id",
            description="Optionaler Entwurf, der mit der Nummernvergabe entfernt wird. Erfordert draft:manage und X-Draft-Version.",
        ),
    ] = None,
    version: Annotated[
        int | None,
        Header(
            alias="X-Draft-Version",
            ge=1,
            le=2147483647,
            description="Zuletzt gelesene Version des Entwurfs. Nur zusammen mit X-Draft-Id.",
        ),
    ] = None,
) -> DraftRef | None:
    if draft_id is None and version is None:
        return None
    if (
        draft_id is None
        or version is None
        or any(
            len(request.headers.getlist(name)) != 1 for name in ("X-Draft-Id", "X-Draft-Version")
        )
    ):
        raise Problem(422, "invalid_draft", "Bitte geben Sie Entwurfs-ID und Version zusammen an.")
    return DraftRef(id=draft_id, version=version)


type DraftId = Annotated[
    UUID, Path(description="Kennung des Entwurfs im ausgewählten Unternehmen.")
]
type Reference = Annotated[DraftRef | None, Depends(draft_reference)]


def draft_routes(db: Engine, current: Callable[..., IssuerSnapshot]) -> APIRouter:
    def private(response: Response) -> None:
        response.headers["Cache-Control"] = "no-store"

    router = APIRouter(prefix="/drafts", dependencies=[Depends(private)])
    auth = Depends(current)
    example = {"invoice": INVOICE_EXAMPLE}

    @router.get(
        "",
        **operation(
            "draft:manage",
            "Entwürfe",
            "Entwürfe auflisten",
            "Zeigt bis zu 25 Entwürfe des Unternehmens, zuletzt bearbeitete zuerst.",
        ),
    )
    def list_drafts(
        issuer: Annotated[IssuerSnapshot, auth],
        offset: Annotated[
            int, Query(ge=0, le=2147483647, description="Anzahl zu überspringender Entwürfe.")
        ] = 0,
    ) -> DraftPage:
        with Session(db) as session:
            return drafts.listing(session, issuer.issuer_id, offset)

    @router.post(
        "",
        status_code=201,
        response_model_exclude_unset=True,
        responses=errors(413),
        **operation(
            "draft:manage",
            "Entwürfe",
            "Entwurf speichern",
            "Speichert die Eingaben ohne Anlagen, Nummer oder Freigabe. Die Vorschau bleibt flüchtig.",
            example=example,
        ),
    )
    def create_draft(payload: DraftInput, issuer: Annotated[IssuerSnapshot, auth]) -> DraftView:
        with Session(db) as session, session.begin():
            return drafts.create(session, issuer.issuer_id, payload)

    @router.get(
        "/{draft_id}",
        response_model_exclude_unset=True,
        responses=errors(404),
        **operation(
            "draft:manage",
            "Entwürfe",
            "Entwurf lesen",
            "Liefert den aktuellen Stand. Vor Ausstellung mit dem aktuellen Profil erneut prüfen.",
        ),
    )
    def get_draft(draft_id: DraftId, issuer: Annotated[IssuerSnapshot, auth]) -> DraftView:
        with Session(db) as session:
            return drafts.get(session, issuer.issuer_id, draft_id)

    @router.post(
        "/{draft_id}",
        response_model_exclude_unset=True,
        responses=errors(404, 409, 413),
        **operation(
            "draft:manage",
            "Entwürfe",
            "Entwurf ändern",
            "Ersetzt den gelesenen Stand. Bei Versionskonflikt den Entwurf erneut laden.",
            example=example | {"version": 1},
        ),
    )
    def update_draft(
        draft_id: DraftId, payload: DraftUpdate, issuer: Annotated[IssuerSnapshot, auth]
    ) -> DraftView:
        with Session(db) as session, session.begin():
            return drafts.update_draft(session, issuer.issuer_id, draft_id, payload)

    @router.post(
        "/{draft_id}/delete",
        responses=errors(404, 409, 413),
        **operation(
            "draft:manage",
            "Entwürfe",
            "Entwurf verwerfen",
            "Entfernt nur den angegebenen Bearbeitungsstand eines noch vorhandenen Entwurfs.",
            example={"version": 1},
        ),
    )
    def delete_draft(
        draft_id: DraftId, payload: DraftVersion, issuer: Annotated[IssuerSnapshot, auth]
    ) -> dict[str, bool]:
        with Session(db) as session, session.begin():
            drafts.remove(session, issuer.issuer_id, draft_id, payload.version)
        return {}

    return router
