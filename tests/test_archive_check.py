import json
import logging
import socket
import sys
from datetime import date
from pathlib import Path
from threading import Thread
from uuid import UUID, uuid4

import facturx
import jsonschema
import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from invoices import cli, hybrid_reader, jobs, ledger
from invoices.archive import LocalArchive
from invoices.audit_contracts import AuditReport
from invoices.contracts import InvoiceRequest, Issuer
from invoices.database import engine_for, migrate
from invoices.persistence import Invoice, create_issuer
from invoices.service import prepare_preview
from tests.test_cli import PDF, PREVIEW_PDF, XML

DAY = date(2026, 12, 17)
NUMBER = "TEST-2026-001"


def test_parser_verwirft_fehler_und_bleibt_fuer_naechsten_beleg_verfuegbar():
    broken_xml = XML.replace(b"ram:LineID", b"ram:OtherParty")
    bad = facturx.generate_from_binary(
        PREVIEW_PDF, broken_xml, check_xsd=False, afrelationship="alternative"
    )
    with hybrid_reader.HybridReader() as reader:
        for pdf, number, day, credit in (
            (PDF, NUMBER, DAY, True),
            (PDF, "other", DAY, False),
            (PDF, NUMBER, date(2026, 12, 16), False),
            (bad, NUMBER, DAY, False),
            (b"secret", NUMBER, DAY, False),
        ):
            with pytest.raises(ValueError, match="Invalid archived PDF|stored identity"):
                reader.read(pdf, number, day, credit, "TEST-SELLER")
        assert reader.read(PDF, NUMBER, DAY, False, "TEST-SELLER").xml == XML


def test_parser_abbruch_und_neustart(monkeypatch):
    with hybrid_reader.HybridReader() as reader:
        with monkeypatch.context() as patch:
            parent, child = socket.socketpair()
            child.close()
            patch.setattr(reader, "_start", lambda: reader.enter_context(parent))
            with pytest.raises(OSError):
                reader.read(PDF, NUMBER, DAY, False, "TEST-SELLER")
        assert reader.read(PDF, NUMBER, DAY, False, "TEST-SELLER").xml == XML


def test_interner_parserkanal_nimmt_mehrere_dokumente_an(monkeypatch):
    get_logger = logging.getLogger
    detached = logging.Logger("test-private")
    monkeypatch.setattr(
        logging, "getLogger", lambda name=None: detached if name == "pypdf" else get_logger(name)
    )
    parent, worker = socket.socketpair()
    with worker:
        worker.settimeout(3)
        thread = Thread(target=hybrid_reader._serve, args=(worker,))
        thread.start()
        with parent:
            parent.settimeout(3)
            for pdf, expected in ((PDF, XML), (b"broken", b"")):
                parent.sendall(len(pdf).to_bytes(4) + pdf)
                size = int.from_bytes(hybrid_reader._receive(parent, 4))
                assert hybrid_reader._receive(parent, size) == expected
        thread.join(timeout=3)
        assert not thread.is_alive()
    monkeypatch.setattr(hybrid_reader, "_check_pdf", lambda *args, **kwargs: None)
    with pytest.raises(ValueError):
        hybrid_reader._parse(b"")


def test_pruefbericht_und_exitcodes(tmp_path: Path, examples: Path, monkeypatch, capsys):
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(tmp_path))
    url = f"sqlite:///{tmp_path}/audit.db"
    monkeypatch.setenv("DATABASE_URL", url)
    archive = LocalArchive(tmp_path / "archive")
    monkeypatch.setenv("ARCHIVE_ROOT", str(archive.root))
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    db = engine_for(url)
    migrate(db)
    with Session(db) as session, session.begin():
        profile = Issuer.model_validate(
            json.loads((examples / "issuer.json").read_bytes()) | {"invoice_prefix": "FG-RE"}
        )
        issuer = create_issuer(session, profile)
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    prepared = prepare_preview(request, issuer, DAY)
    identifier = ledger.issue(db, prepared, "a" * 64, "b" * 64, "synthetic", archive=archive)
    jobs.process(db, archive, issuer.issuer_id, identifier)
    capsys.readouterr()

    def run(issuer_id: UUID, *args: str, expected=0):
        monkeypatch.setattr(sys, "argv", ["invoices", "check-archive", str(issuer_id), *args])
        if expected:
            with pytest.raises(SystemExit) as exc:
                cli.main()
            assert exc.value.code == expected
        else:
            cli.main()
        return capsys.readouterr()

    good = run(issuer.issuer_id)
    assert not good.err
    report = AuditReport.model_validate_json(good.out)
    assert report.checked == 1 and not report.findings
    assert report.evidence[identifier].number == "FG-RE-2026-000001"
    schema = examples.parent / "schemas/archive-audit.v1.json"
    jsonschema.validate(json.loads(good.out), json.loads(schema.read_bytes()))
    path = tmp_path / "protected.json"
    path.write_text(good.out)
    comparison = ("--baseline", str(path))
    assert json.loads(run(issuer.issuer_id, *comparison).out)["findings"] == []
    with Session(db) as session, session.begin():
        session.execute(update(Invoice).values(snapshot=b"{}", number="RE-2026-000009"))
    result = run(issuer.issuer_id, *comparison, expected=1)
    assert not result.err
    codes = {entry["code"] for entry in json.loads(result.out)["findings"]}
    assert {
        "invalid_events",
        "invalid_data",
        "invalid_original",
        "numbering",
        "missing_evidence",
    } <= codes
    assert run(uuid4(), expected=2).out == ""
    path.write_text("SYNTHETIC_SECRET")
    error = run(issuer.issuer_id, *comparison, expected=2)
    assert not error.out and "SYNTHETIC_SECRET" not in error.err
    db.dispose()
    absent = tmp_path / "missing" / "audit.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{absent}")
    assert run(issuer.issuer_id, expected=2).out == ""
    assert not absent.parent.exists()
