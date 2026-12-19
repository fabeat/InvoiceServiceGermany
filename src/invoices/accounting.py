"""Select an issuer's documents and publish a complete, verified export."""

from base64 import b64encode
from contextlib import closing
from datetime import datetime
from hashlib import file_digest
from itertools import chain
from tempfile import TemporaryFile
from typing import BinaryIO, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi.responses import StreamingResponse
from sqlalchemy import Engine
from starlette.types import Receive, Scope, Send

from invoices.archive import ArchiveError, LocalArchive
from invoices.documents.accounting import AccountingZip
from invoices.domain.periods import bounds
from invoices.errors import Problem
from invoices.export_contracts import (
    ExportEntry,
    ExportIssue,
    ExportSummary,
    OriginalRef,
    Selection,
)
from invoices.hybrid_reader import HybridReader
from invoices.ledger import MissingInvoice
from invoices.originals import original_pdf
from invoices.persistence.exports import record_export, select_entries


class ExportBlocked(Exception):
    def __init__(self, issues: list[ExportIssue]):
        self.issues = issues


class ExportFormat(Protocol):
    def add(self, entry: ExportEntry, pdf: bytes, xml: bytes | None) -> None: ...
    def finish(self, issuer_id: UUID, summary: ExportSummary, include_xml: bool) -> None: ...
    def close(self) -> None: ...


def _select(db: Engine, issuer_id: UUID, period: str) -> tuple[Selection, ExportSummary]:
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    try:
        start, end, interim = bounds(period, now.date())
    except ValueError:
        raise Problem(
            422,
            "invalid_period",
            "Bitte wählen Sie einen gültigen Zeitraum bis heute.",
            "query.period",
        ) from None
    selected = select_entries(db, issuer_id, start, end)
    items = selected.entries
    cancellations = sum(item.info.original_id is not None for item in items)
    return selected, ExportSummary(
        period=period,
        created_at=now,
        interim=interim,
        invoice_count=len(items) - cancellations,
        cancellation_count=cancellations,
        net_cents=sum(item.info.net_cents for item in items),
        tax_cents=sum(item.info.tax_cents for item in items),
        gross_cents=sum(item.info.gross_cents for item in items),
    )


def summarize(db: Engine, issuer_id: UUID, period: str) -> ExportSummary:
    selected, summary = _select(db, issuer_id, period)
    if selected.issues:
        raise ExportBlocked(selected.issues)
    return summary


def _check_originals(
    db: Engine,
    archive: LocalArchive,
    issuer_id: UUID,
    selected: Selection,
    include_xml: bool = False,
    writer: ExportFormat | None = None,
) -> None:
    issues = selected.issues.copy()
    with HybridReader() as reader:
        for item in chain(selected.invalid_originals, selected.entries):
            info = item.info if isinstance(item, ExportEntry) else item
            try:
                if not info.sha256:
                    raise ArchiveError("Missing digest")
                pdf = original_pdf(db, archive, issuer_id, info, info.sha256)
                credit = None if isinstance(info, OriginalRef) else info.original_id is not None
                xml = reader.read(pdf, info.number, info.issue_date, credit)
            except ArchiveError, MissingInvoice, OSError, ValueError:
                issues.append(
                    ExportIssue(
                        number=info.number,
                        reason="Das Original ist nicht abrufbar oder konnte nicht geprüft werden.",
                    )
                )
                continue
            if writer is not None and not issues and isinstance(item, ExportEntry):
                writer.add(item, pdf, xml if include_xml else None)
    if issues:
        raise ExportBlocked(issues)


def verify_period(db: Engine, archive: LocalArchive, issuer_id: UUID, period: str) -> ExportSummary:
    selected, summary = _select(db, issuer_id, period)
    _check_originals(db, archive, issuer_id, selected)
    return summary


class _Download(StreamingResponse):
    def __init__(self, output: BinaryIO, name: str, digest: bytes, size: int):
        self.output = output
        super().__init__(
            iter(lambda: output.read(256 * 1024), b""),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Content-Length": str(size),
                "Content-Digest": f"sha-256=:{b64encode(digest).decode('ascii')}:",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.output.close()


def export_archive(
    db: Engine,
    archive: LocalArchive,
    issuer_id: UUID,
    actor: str,
    period: str,
    include_xml: bool,
) -> StreamingResponse:
    selected, summary = _select(db, issuer_id, period)

    def record(digest: str | None) -> None:
        record_export(
            db,
            issuer_id,
            created_at=summary.created_at,
            actor=actor,
            period=period,
            include_xml=include_xml,
            count=len(selected.entries) + len(selected.issues),
            sha256=digest,
        )

    suffix = f"_Zwischenstand_{summary.created_at.date()}" if summary.interim else ""
    output = None
    try:
        try:
            output = TemporaryFile(mode="w+b")
            with closing(AccountingZip(output)) as writer:
                _check_originals(db, archive, issuer_id, selected, include_xml, writer)
                writer.finish(issuer_id, summary, include_xml)
            size = output.seek(0, 2)
            output.seek(0)
            digest = file_digest(output, "sha256").digest()
            output.seek(0)
            response = _Download(output, f"Buchhaltung_{period}{suffix}.zip", digest, size)
        except OSError:
            record(None)
            raise Problem(
                503, "export_unavailable", "Die Exportdatei konnte nicht erstellt werden."
            ) from None
        except ExportBlocked:
            record(None)
            raise
        record(digest.hex())
        return response
    except BaseException:
        if output is not None:
            output.close()
        raise
