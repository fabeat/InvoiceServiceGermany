"""Read-only local archive reconciliation for one issuer."""

from collections import Counter as Counts
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.archive import ArchiveError, LocalArchive
from invoices.archive_settings import destination_for
from invoices.audit_contracts import AuditReport, Evidence, Finding
from invoices.export_contracts import ExportIssue
from invoices.hybrid_reader import HybridReader
from invoices.persistence import Counter, Event, Invoice, get_issuer
from invoices.persistence.archiving import read_setting
from invoices.persistence.exports import export_entry
from invoices.persistence.numbering import format_number


def _chain(session: Session, row: Invoice) -> str | None:
    events = session.scalars(
        select(Event).where(Event.invoice_sequence == row.sequence).order_by(Event.id)
    )
    previous = None
    validated = False
    last = None
    for event in events:
        # Legacy reservations had no digest until the validation event.
        validated |= event.action == "validated"
        expected = ledger.event_checksum(
            row, previous, event.action, event.actor, event.at, row.digest if validated else None
        )
        if event.checksum != expected:
            return None
        previous = expected
        last = event.action
    return previous if validated and last == "issued" else None


def _inspect(
    session: Session,
    archive: LocalArchive,
    reader: HybridReader,
    row: Invoice,
    findings: list[Finding],
) -> Evidence | None:
    start = len(findings)
    target = row.original_id or row.replaces_id
    related = (
        session.scalar(
            select(Invoice).where(Invoice.issuer_id == row.issuer_id, Invoice.id == target)
        )
        if target
        else None
    )
    if isinstance(export_entry(row, row.issuer_id, related), ExportIssue):
        findings.append(Finding(invoice_id=row.id, code="invalid_data"))
    checksum = _chain(session, row)
    if not checksum:
        findings.append(Finding(invoice_id=row.id, code="invalid_events"))
    if not row.pdf or sha256(row.pdf).hexdigest() != row.digest:
        findings.append(Finding(invoice_id=row.id, code="database_copy"))
    try:
        pdf = archive.read(row.issuer_id, row.id, row.digest or "")
        reader.read(
            pdf, row.number, row.issue_date, row.original_id is not None, str(row.issuer_id)
        )
    except ArchiveError, ValueError:
        findings.append(Finding(invoice_id=row.id, code="invalid_original"))
    if len(findings) != start or not checksum or not row.digest:
        return None
    return Evidence(number=row.number, sha256=row.digest, event_checksum=checksum)


def audit_local(
    db: Engine, archive: LocalArchive, issuer_id: UUID, baseline: AuditReport | None = None
) -> AuditReport:
    if baseline is not None and (
        not baseline.checked
        or baseline.issuer_id != issuer_id
        or baseline.findings
        or baseline.unexpected_files
        or baseline.checked != len(baseline.evidence)
    ):
        raise ValueError("Invalid archive baseline")
    started = datetime.now(UTC)
    evidence: dict[UUID, Evidence] = {}
    findings: list[Finding] = []
    checked = 0
    with Session(db) as session, HybridReader() as reader:
        setting = read_setting(session, issuer_id)
        if setting.mode != "local" or destination_for(session, issuer_id, archive) is not archive:
            raise ArchiveError("A bound local archive is required")
        prefix = get_issuer(session, issuer_id).profile.invoice_prefix
        counters = dict(
            session.execute(
                select(Counter.year, Counter.value).where(Counter.issuer_id == issuer_id)
            )
            .tuples()
            .all()
        )
        positions: Counts[int] = Counts()
        rows = session.execute(
            select(Invoice.id, Invoice.number, Invoice.status, Invoice.issue_date)
            .where(Invoice.issuer_id == issuer_id)
            .order_by(Invoice.sequence)
        ).all()
        try:
            files, unexpected = archive.inventory(issuer_id)
        except ArchiveError as exc:
            # The first archive job may still be waiting to create the storage root.
            if not rows or not isinstance(exc.__cause__, FileNotFoundError):
                raise
            files, unexpected = set(), 0
        for identifier, number, status, issued in rows:
            positions[issued.year] += 1
            if number != format_number(prefix, issued.year, positions[issued.year]):
                findings.append(Finding(invoice_id=identifier, code="numbering"))
            if status == "failed":
                continue
            files.discard(identifier)
            if status != "issued":
                findings.append(Finding(invoice_id=identifier, code="pending"))
                continue
            checked += 1
            entry = _inspect(
                session, archive, reader, ledger.find(session, issuer_id, identifier), findings
            )
            if entry is not None:
                evidence[identifier] = entry
        if (not checked and not findings) or counters != dict(positions):
            findings.append(Finding(invoice_id=None, code="numbering"))
    unexpected += len(files)
    if unexpected:
        findings.append(Finding(invoice_id=None, code="unexpected_file"))
    if baseline is not None:
        for identifier, old in baseline.evidence.items():
            current = evidence.get(identifier)
            if current != old:
                findings.append(
                    Finding(
                        invoice_id=identifier,
                        code="missing_evidence" if current is None else "changed_evidence",
                    )
                )
    return AuditReport(
        version=1,
        issuer_id=issuer_id,
        started_at=started,
        finished_at=datetime.now(UTC),
        checked=checked,
        unexpected_files=unexpected,
        evidence=evidence,
        findings=findings,
    )
