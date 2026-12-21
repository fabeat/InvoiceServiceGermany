"""Issuer-scoped accounting selection and export attempt history."""

import re
from datetime import date
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, aliased

from invoices.contracts import IssuanceSnapshot
from invoices.domain.archived import archived_totals
from invoices.export_contracts import (
    NUMBER_PATTERN,
    ExportEntry,
    ExportIssue,
    OriginalRef,
    Selection,
)
from invoices.persistence.billing import Invoice, summary
from invoices.persistence.export_history import ExportRecord, history, record_export

__all__ = ["ExportRecord", "export_entry", "history", "record_export", "select_entries"]

_NUMBER = re.compile(NUMBER_PATTERN)
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _valid_number(number: str, issue_date: date) -> bool:
    match = _NUMBER.fullmatch(number)
    return bool(match and int(match[1]) == issue_date.year and int(match[2]) > 0)


def export_entry(
    row: Invoice,
    issuer_id: UUID,
    related: Invoice | None,
) -> ExportEntry | ExportIssue:
    number = row.number if row.number else f"Unbekannt (Beleg {row.sequence})"

    def issue(reason: str) -> ExportIssue:
        return ExportIssue(number=number, reason=reason)

    if row.status == "archive_pending":
        return issue("Die Archivierung läuft noch.")
    if row.status == "reserved":
        return issue("Die Ausstellung ist noch nicht abgeschlossen.")
    if not _valid_number(row.number, row.issue_date):
        return issue("Die Belegnummer ist ungültig.")
    if row.digest is None or _DIGEST.fullmatch(row.digest) is None:
        return issue("Die Prüfsumme des Originals fehlt oder ist ungültig.")

    def checked_snapshot(candidate: Invoice) -> IssuanceSnapshot | str:
        try:
            snapshot = IssuanceSnapshot.model_validate_json(candidate.snapshot)
        except ValidationError, ValueError:
            return "Der gespeicherte Belegstand ist ungültig."
        if snapshot.issuer.issuer_id != issuer_id:
            return "Der gespeicherte Aussteller stimmt nicht mit dem Beleg überein."
        if snapshot.number != candidate.number or snapshot.issue_date != candidate.issue_date:
            return "Belegnummer oder Ausstellungsdatum stimmen nicht mit dem Belegstand überein."
        if candidate.number.rsplit("-", 2)[0] != snapshot.issuer.profile.invoice_prefix:
            return "Das Rechnungspräfix stimmt nicht mit dem Belegstand überein."
        if snapshot.request.external_reference != candidate.reference:
            return "Die Referenz stimmt nicht mit dem Belegstand überein."
        # A cancellation must match its independently verified original below,
        # even when the cancellation was issued under a later rule revision.
        if candidate.original_id is not None:
            return snapshot
        try:
            calculated = archived_totals(snapshot, candidate.rules)
        except ValueError:
            return "Die gespeicherten Beträge können nicht geprüft werden."
        if snapshot.totals != calculated:
            return "Die gespeicherten Beträge sind unvollständig oder widersprüchlich."
        return snapshot

    saved = checked_snapshot(row)
    if isinstance(saved, str):
        return issue(saved)
    totals = saved.totals
    if row.original_id is not None and row.replaces_id is not None:
        return issue("Der Beleg enthält widersprüchliche Bezüge.")
    target_id = row.original_id or row.replaces_id
    if target_id is None:
        if saved.original is not None:
            return issue("Der Originalbezug stimmt nicht mit dem Beleg überein.")
    else:
        if (
            related is None
            or related.id != target_id
            or related.id == row.id
            or related.status != "issued"
            or related.original_id is not None
            or not _valid_number(related.number, related.issue_date)
            or related.digest is None
            or _DIGEST.fullmatch(related.digest) is None
        ):
            return issue("Der bezogene Originalbeleg fehlt oder ist ungültig.")
        source = checked_snapshot(related)
        if isinstance(source, str) or source.original is not None:
            return issue("Der gespeicherte Stand des Originalbelegs ist ungültig.")
        if row.original_id is not None:
            if (
                saved.original is None
                or saved.original.number != source.number
                or saved.original.issue_date != source.issue_date
            ):
                return issue("Der Originalbezug stimmt nicht mit dem Belegstand überein.")
            if (
                saved.issuer != source.issuer
                or saved.request != source.request.model_copy(update={"attachments": []})
                or saved.totals != source.totals
                or saved.due_date != saved.issue_date
            ):
                return issue("Das Storno stimmt nicht vollständig mit dem Originalbeleg überein.")
        elif saved.original is not None:
            return issue("Der Ersetzungsbezug stimmt nicht mit dem Belegstand überein.")

    return ExportEntry(
        info=summary(row, None, saved),
        customer=saved.request.customer.name,
        service_start=saved.request.service_period.start,
        service_end=saved.request.service_period.end,
        totals=totals,
        related_number=related.number if related is not None else None,
        discount_rates=tuple(line.discount_percent for line in saved.request.lines)
        if totals.line_discount_cents is not None
        else (),
    )


def select_entries(db: Engine, issuer_id: UUID, start: date, end: date) -> Selection:
    """Select the inclusive period and its references in one consistent statement."""
    if start > end:
        raise ValueError("The selection period is reversed")
    related = aliased(Invoice)
    query = (
        select(Invoice, related)
        .outerjoin(
            related,
            (related.issuer_id == Invoice.issuer_id)
            & (related.id == func.coalesce(Invoice.original_id, Invoice.replaces_id)),
        )
        .where(
            Invoice.issuer_id == issuer_id,
            Invoice.issue_date >= start,
            Invoice.issue_date <= end,
            Invoice.status.in_(("issued", "reserved", "archive_pending")),
        )
        .order_by(Invoice.issue_date, Invoice.sequence)
        .execution_options(yield_per=100)
    )
    entries: list[ExportEntry] = []
    issues: list[ExportIssue] = []
    invalid_originals: list[OriginalRef] = []
    with Session(db) as session:
        for row, related_row in session.execute(query):
            value = export_entry(row, issuer_id, related_row)
            if isinstance(value, ExportIssue):
                issues.append(value)
                if row.status == "issued" and row.digest and _DIGEST.fullmatch(row.digest):
                    invalid_originals.append(
                        OriginalRef(
                            id=row.id,
                            original_id=row.original_id,
                            number=value.number,
                            issue_date=row.issue_date,
                            sha256=row.digest,
                        )
                    )
            else:
                entries.append(value)
    return Selection(entries=entries, issues=issues, invalid_originals=invalid_originals)
