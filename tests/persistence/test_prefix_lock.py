"""Tests for the issuer's permanent invoice prefix lock."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.database import engine_for
from invoices.persistence import Base, Counter, Invoice, create_issuer, get_issuer, update_issuer
from invoices.persistence.archiving import lock_issuer
from invoices.persistence.issuers import Conflict, InvoicePrefixLocked, invoice_prefix_locked
from invoices.persistence.models import IssuerVersionRecord
from invoices.persistence.numbering import candidate_number, claim_number, format_number


@pytest.fixture
def profil() -> Issuer:
    return Issuer(
        name="Musterkanzlei",
        street="Beispielweg 5",
        postal_code="10115",
        city="Berlin",
        country="DE",
        tax_number="123/456/78901",
        tax_category="standard",
    )


def test_praefix_vor_und_nach_vergabe_und_ausstellergrenzen(engine: Engine, profil: Issuer) -> None:
    neu = profil.model_copy(update={"invoice_prefix": "FG-RE"})
    with Session(engine) as session, session.begin():
        erster = create_issuer(session, profil)
        zweiter = create_issuer(session, profil)
        assert not invoice_prefix_locked(session, erster.issuer_id)
        changed = update_issuer(session, erster.issuer_id, 1, neu, None)
        assert changed.profile.invoice_prefix == "FG-RE"
        assert candidate_number(session, erster.issuer_id, 2026, "FG-RE") == "FG-RE-2026-000001"
        assert claim_number(session, erster.issuer_id, 2026, "FG-RE-2026-000001", "FG-RE")
        assert invoice_prefix_locked(session, erster.issuer_id)
        assert not invoice_prefix_locked(session, zweiter.issuer_id)
        with pytest.raises(InvoicePrefixLocked):
            update_issuer(session, erster.issuer_id, 2, profil, None)
        assert get_issuer(session, erster.issuer_id).version == 2
        with pytest.raises(Conflict):
            update_issuer(session, erster.issuer_id, 1, profil, None)
        geaendert = update_issuer(
            session, erster.issuer_id, 2, neu.model_copy(update={"name": "Neuer Name"}), b"Logo"
        )
        assert geaendert.version == 3
        update_issuer(session, zweiter.issuer_id, 1, neu, None)
    with Session(engine) as session:
        assert invoice_prefix_locked(session, erster.issuer_id)
        assert not invoice_prefix_locked(session, zweiter.issuer_id)
        assert candidate_number(session, erster.issuer_id, 2027, "FG-RE") == "FG-RE-2027-000001"
    assert format_number("A1-B", 2026, 1234567) == "A1-B-2026-1234567"


def test_verworfene_vergabe_sperrt_nicht_und_aenderung_ist_rollbar(
    engine: Engine, profil: Issuer
) -> None:
    neu = profil.model_copy(update={"invoice_prefix": "ABC"})
    with Session(engine) as session, session.begin():
        issuer_id = create_issuer(session, profil).issuer_id
    with Session(engine) as session:
        lock_issuer(session, issuer_id)
        assert claim_number(session, issuer_id, 2026, "RE-2026-000001", "RE")
        assert invoice_prefix_locked(session, issuer_id)
        session.rollback()
    with Session(engine) as session:
        assert not invoice_prefix_locked(session, issuer_id)
        update_issuer(session, issuer_id, 1, neu, None)
        session.rollback()
    with Session(engine) as session:
        assert get_issuer(session, issuer_id).profile == profil
        assert not invoice_prefix_locked(session, issuer_id)
        assert session.get(Counter, (issuer_id, 2026)) is None


@pytest.mark.parametrize("status", ["issued", "reserved", "archive_pending", "failed"])
def test_gespeicherte_altbelege_sperren_auch_ohne_zaehler(
    engine: Engine, profil: Issuer, status: str
) -> None:
    with Session(engine) as session, session.begin():
        issuer_id = create_issuer(session, profil).issuer_id
        session.add(
            Invoice(
                issuer_id=issuer_id,
                issue_date=date(2020, 1, 1),
                number="RE-2020-000001",
                operation_key=str(uuid4()),
                request_hash="a" * 64,
                status=status,
                snapshot=b"synthetisch",
                rules="test",
                link_active=None if status == "failed" else 1,
            )
        )
        session.flush()
        assert invoice_prefix_locked(session, issuer_id)
        with pytest.raises(InvoicePrefixLocked):
            update_issuer(
                session, issuer_id, 1, profil.model_copy(update={"invoice_prefix": "NEU"}), None
            )
        assert get_issuer(session, issuer_id).version == 1


def test_altes_profil_ohne_praefix_verwendet_re(engine: Engine, profil: Issuer) -> None:
    with Session(engine) as session, session.begin():
        issuer_id = create_issuer(session, profil).issuer_id
        version = session.get_one(IssuerVersionRecord, (issuer_id, 1))
        old = json.loads(version.profile)
        del old["invoice_prefix"]
        version.profile = json.dumps(old)
    with Session(engine) as session, session.begin():
        assert get_issuer(session, issuer_id).profile.invoice_prefix == "RE"
        assert not invoice_prefix_locked(session, issuer_id)
        assert claim_number(session, issuer_id, 2025, "RE-2025-000001", "RE")
        with pytest.raises(InvoicePrefixLocked):
            update_issuer(
                session, issuer_id, 1, profil.model_copy(update={"invoice_prefix": "NEU"}), None
            )


@pytest.mark.parametrize("vergabe_zuerst", [False, True])
def test_vergabe_und_praefixaenderung_werden_serialisiert(
    engine: Engine, profil: Issuer, vergabe_zuerst: bool
) -> None:
    with Session(engine) as session, session.begin():
        issuer_id = create_issuer(session, profil).issuer_id
    gehalten = Event()
    versucht = Event()
    neu = profil.model_copy(update={"invoice_prefix": "NEU"})

    def erster() -> None:
        with Session(engine) as session, session.begin():
            lock_issuer(session, issuer_id)
            if vergabe_zuerst:
                assert claim_number(session, issuer_id, 2026, "RE-2026-000001", "RE")
            else:
                update_issuer(session, issuer_id, 1, neu, None)
            gehalten.set()
            assert versucht.wait(10)

    def zweiter() -> bool:
        assert gehalten.wait(10)
        versucht.set()
        with Session(engine) as session, session.begin():
            if vergabe_zuerst:
                with pytest.raises(InvoicePrefixLocked):
                    update_issuer(session, issuer_id, 1, neu, None)
                return False
            lock_issuer(session, issuer_id)
            return get_issuer(session, issuer_id).profile.invoice_prefix == "RE"

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(erster), pool.submit(zweiter)
        a.result(timeout=20)
        assert not b.result(timeout=20)
    with Session(engine) as session:
        assert get_issuer(session, issuer_id).profile.invoice_prefix == (
            "RE" if vergabe_zuerst else "NEU"
        )
        assert invoice_prefix_locked(session, issuer_id) is vergabe_zuerst


def test_veralteter_lesestand_kann_praefix_nicht_entsperren(
    engine: Engine, profil: Issuer, tmp_path: Path
) -> None:
    # WAL permits an independent SQLite writer to commit while a reader holds a snapshot.
    if engine.dialect.name == "sqlite":
        path = tmp_path / "snapshot.db"
        with closing(sqlite3.connect(path, autocommit=True)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        db = engine_for(f"sqlite:///{path}")
        Base.metadata.create_all(db)
    else:
        db = engine
    try:
        with Session(db) as session, session.begin():
            issuer_id = create_issuer(session, profil).issuer_id
        with Session(db) as stale:
            assert not invoice_prefix_locked(stale, issuer_id)
            with Session(db) as writer, writer.begin():
                lock_issuer(writer, issuer_id)
                assert claim_number(writer, issuer_id, 2025, "RE-2025-000001", "RE")
            # Some engines reject upgrading a stale snapshot and require a retry.
            with pytest.raises(
                Conflict if db.dialect.name == "sqlite" else (Conflict, InvoicePrefixLocked)
            ):
                update_issuer(
                    stale, issuer_id, 1, profil.model_copy(update={"invoice_prefix": "NEU"}), None
                )
            stale.rollback()
        with Session(db) as session, session.begin():
            assert invoice_prefix_locked(session, issuer_id)
            with pytest.raises(InvoicePrefixLocked):
                update_issuer(
                    session, issuer_id, 1, profil.model_copy(update={"invoice_prefix": "NEU"}), None
                )
            assert get_issuer(session, issuer_id).profile == profil
    finally:
        if db is not engine:
            db.dispose()
