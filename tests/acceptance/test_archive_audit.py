"""Exercise local archive audits against synthetic, issued originals."""

from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from invoices.archive import ArchiveError, LocalArchive
from invoices.audit import audit_local
from invoices.audit_contracts import AuditReport
from invoices.persistence import Base, Event, Invoice

from .test_accounting import accounting_api as accounting_api
from .test_accounting import auth, issue


def _findings(report: AuditReport) -> set[tuple[UUID | None, str]]:
    return {(finding.invoice_id, finding.code) for finding in report.findings}


def _database_contents(engine: Engine) -> dict[str, list[tuple]]:
    with engine.connect() as connection:
        return {
            table.name: [
                tuple(row)
                for row in connection.execute(select(table).order_by(*table.primary_key.columns))
            ]
            for table in Base.metadata.sorted_tables
        }


def _archive_contents(root: Path) -> dict[str, tuple[int, bytes | None]]:
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): (
            path.lstat().st_mode,
            path.read_bytes() if path.is_file() else None,
        )
        for path in root.rglob("*")
    }


def test_archivpruefung_isoliert_aussteller_und_belegt_originale(
    accounting_api, invoice, engine: Engine
) -> None:
    client, keys, root = accounting_api
    updated = client.patch(
        "/v1/issuer",
        headers={**auth(keys["first"]), "X-Issuer-Version": "1"},
        json={"invoice_prefix": "FG-RE"},
    )
    assert updated.status_code == 200
    first = issue(client, keys["first"], invoice, "erste")
    second = issue(client, keys["second"], invoice, "zweite")
    first_id, second_id = UUID(first["id"]), UUID(second["id"])
    issuer_id = UUID(keys["issuer_id"])
    with Session(engine) as session:
        other = session.scalars(select(Invoice).where(Invoice.id == second_id)).one()
        other_issuer = other.issuer_id
        sequence = session.scalars(select(Invoice.sequence).where(Invoice.id == first_id)).one()
        checksum = session.scalars(
            select(Event.checksum)
            .where(Event.invoice_sequence == sequence)
            .order_by(Event.id.desc())
            .limit(1)
        ).one()
    before_db = _database_contents(engine)
    before_files = _archive_contents(root)
    report = audit_local(engine, LocalArchive(root), issuer_id)
    other_report = audit_local(engine, LocalArchive(root), other_issuer)
    assert report.issuer_id == issuer_id
    assert report.checked == 1 and report.unexpected_files == 0 and not report.findings
    assert set(report.evidence) == {first_id}
    evidence = report.evidence[first_id]
    pdf = (root / issuer_id.hex / f"{first_id.hex}.pdf").read_bytes()
    assert evidence.number == first["number"] == "FG-RE-2026-000001"
    assert AuditReport.model_validate_json(report.model_dump_json()) == report
    assert evidence.sha256 == first["sha256"] == sha256(pdf).hexdigest()
    assert evidence.event_checksum == checksum
    assert other_report.checked == 1 and not other_report.findings
    assert set(other_report.evidence) == {second_id}
    assert _database_contents(engine) == before_db
    assert _archive_contents(root) == before_files


def test_archivpruefung_erkennt_beschaedigte_kopien_und_ereignisse(
    accounting_api, invoice, engine: Engine
) -> None:
    client, keys, root = accounting_api
    first = issue(client, keys["first"], invoice, "original")
    invoice_id, issuer_id = UUID(first["id"]), UUID(keys["issuer_id"])
    archive = LocalArchive(root)
    path = root / issuer_id.hex / f"{invoice_id.hex}.pdf"
    original = path.read_bytes()
    with Session(engine) as session:
        row = session.scalars(select(Invoice).where(Invoice.id == invoice_id)).one()
        sequence = row.sequence
        stored_pdf = row.pdf
        events = session.scalars(
            select(Event).where(Event.invoice_sequence == sequence).order_by(Event.id)
        ).all()
        event_id, checksum = events[-1].id, events[-1].checksum
        first_event_id = events[0].id
    assert stored_pdf == original and len(events) >= 2

    with engine.begin() as connection:
        connection.execute(update(Invoice).where(Invoice.id == invoice_id).values(pdf=b"defekt"))
    assert (invoice_id, "database_copy") in _findings(audit_local(engine, archive, issuer_id))
    with engine.begin() as connection:
        connection.execute(update(Invoice).where(Invoice.id == invoice_id).values(pdf=stored_pdf))

    path.unlink()
    assert (invoice_id, "invalid_original") in _findings(audit_local(engine, archive, issuer_id))
    archive.store(issuer_id, invoice_id, original)
    path.chmod(0o600)
    path.write_bytes(b"synthetic damaged original")
    path.chmod(0o400)
    assert (invoice_id, "invalid_original") in _findings(audit_local(engine, archive, issuer_id))
    path.chmod(0o600)
    path.write_bytes(original)
    path.chmod(0o400)

    with engine.begin() as connection:
        connection.execute(update(Event).where(Event.id == event_id).values(checksum="0" * 64))
    assert (invoice_id, "invalid_events") in _findings(audit_local(engine, archive, issuer_id))
    with engine.begin() as connection:
        connection.execute(update(Event).where(Event.id == event_id).values(checksum=checksum))
        connection.execute(delete(Event).where(Event.id == first_event_id))
    assert (invoice_id, "invalid_events") in _findings(audit_local(engine, archive, issuer_id))


def test_archivpruefung_meldet_verwaiste_und_fremde_dateien(
    accounting_api, invoice, engine: Engine
) -> None:
    client, keys, root = accounting_api
    issue(client, keys["first"], invoice, "original")
    issuer_id = UUID(keys["issuer_id"])
    archive = LocalArchive(root)
    orphan = uuid4()
    archive.store(issuer_id, orphan, b"synthetic orphan")
    (root / issuer_id.hex / "unbekannt.txt").write_bytes(b"synthetic stray")
    before = _archive_contents(root)
    report = audit_local(engine, archive, issuer_id)
    assert report.unexpected_files == 2
    assert (None, "unexpected_file") in _findings(report)
    assert _archive_contents(root) == before


def test_ausstehender_beleg_verhindert_sauberen_bericht(
    accounting_api, invoice, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, keys, root = accounting_api

    def unavailable(*_args):
        raise ArchiveError("Synthetic archive failure")

    with monkeypatch.context() as patch:
        patch.setattr(LocalArchive, "store", unavailable)
        response = client.post(
            "/v1/invoices", headers=auth(keys["first"], "ausstehend"), json=invoice
        )
    assert response.status_code == 202, response.text
    pending = response.json()
    assert pending["status"] == "archive_pending"
    report = audit_local(engine, LocalArchive(root), UUID(keys["issuer_id"]))
    assert (UUID(pending["id"]), "pending") in _findings(report)
    with pytest.raises(ValueError):
        audit_local(engine, LocalArchive(root), UUID(keys["issuer_id"]), baseline=report)


def test_vergleich_erlaubt_weitere_belege_und_erkennt_geaenderte_nachweise(
    accounting_api, invoice, engine: Engine
) -> None:
    client, keys, root = accounting_api
    first = issue(client, keys["first"], invoice, "erste")
    issuer_id, invoice_id = UUID(keys["issuer_id"]), UUID(first["id"])
    archive = LocalArchive(root)
    baseline = audit_local(engine, archive, issuer_id)
    assert not baseline.findings
    second = issue(client, keys["first"], invoice, "zweite")
    appended = audit_local(engine, archive, issuer_id, baseline=baseline)
    assert not appended.findings and appended.checked == 2
    assert set(appended.evidence) == {invoice_id, UUID(second["id"])}

    altered = baseline.evidence[invoice_id].model_copy(update={"sha256": "0" * 64})
    changed_baseline = baseline.model_copy(update={"evidence": {invoice_id: altered}})
    changed = audit_local(engine, archive, issuer_id, baseline=changed_baseline)
    assert (invoice_id, "changed_evidence") in _findings(changed)
    with pytest.raises(ValueError):
        audit_local(engine, archive, uuid4(), baseline=baseline)
    with pytest.raises(ValueError):
        audit_local(engine, archive, issuer_id, baseline=changed)


def test_vergleich_erkennt_geloeschten_beleg_auch_ohne_datei_und_datenbankzeile(
    accounting_api, invoice, engine: Engine
) -> None:
    client, keys, root = accounting_api
    first = issue(client, keys["first"], invoice, "erste")
    issuer_id, invoice_id = UUID(keys["issuer_id"]), UUID(first["id"])
    archive = LocalArchive(root)
    baseline = audit_local(engine, archive, issuer_id)
    assert not baseline.findings
    with engine.begin() as connection:
        sequence = connection.execute(
            select(Invoice.sequence).where(Invoice.id == invoice_id)
        ).scalar_one()
        connection.execute(delete(Event).where(Event.invoice_sequence == sequence))
        connection.execute(delete(Invoice).where(Invoice.id == invoice_id))
    (root / issuer_id.hex / f"{invoice_id.hex}.pdf").unlink()
    report = audit_local(engine, archive, issuer_id, baseline=baseline)
    assert (invoice_id, "missing_evidence") in _findings(report)


def test_nicht_lokales_archiv_wird_ohne_aenderung_abgelehnt(
    accounting_api, invoice, engine: Engine
) -> None:
    client, keys, root = accounting_api
    response = client.put(
        "/v1/issuer/archive", headers=auth(keys["first"]), json={"mode": "disabled", "version": 1}
    )
    assert response.status_code == 200
    issue(client, keys["first"], invoice, "ohne-archiv")
    before_db, before_files = _database_contents(engine), _archive_contents(root)
    with pytest.raises(ArchiveError):
        audit_local(engine, LocalArchive(root), UUID(keys["issuer_id"]))
    assert _database_contents(engine) == before_db
    assert _archive_contents(root) == before_files
