"""Tests for transactional invoice numbering."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, event, select
from sqlalchemy.orm import Session

from invoices.persistence.billing import Counter
from invoices.persistence.models import IssuerRecord
from invoices.persistence.numbering import candidate_number, claim_number


@pytest.fixture
def aussteller(engine: Engine) -> tuple[UUID, UUID]:
    ids = uuid4(), uuid4()
    with Session(engine) as session, session.begin():
        session.add_all(IssuerRecord(id=issuer_id, current_version=1) for issuer_id in ids)
    return ids


def test_vorschau_und_veraltete_nummer_schreiben_nichts(
    engine: Engine, aussteller: tuple[UUID, UUID]
) -> None:
    issuer_id, _ = aussteller

    def keine_schreibabfrage(
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        assert statement.lstrip().split()[0].upper() not in {"INSERT", "UPDATE", "DELETE"}

    event.listen(engine, "before_cursor_execute", keine_schreibabfrage)
    try:
        with Session(engine) as session:
            # Pending changes must not be flushed by a read or a rejected claim.
            session.add(IssuerRecord(id=uuid4(), current_version=1))
            assert candidate_number(session, issuer_id, 2026, "RE") == "RE-2026-000001"
            assert not claim_number(session, issuer_id, 2026, "RE-2026-000002", "RE")
            assert not claim_number(session, issuer_id, 2026, "RE-2026-1", "RE")
    finally:
        event.remove(engine, "before_cursor_execute", keine_schreibabfrage)

    with Session(engine) as session:
        assert session.scalars(select(Counter)).all() == []


def test_veraltete_nummer_aendert_bestehenden_zaehler_nicht(
    engine: Engine, aussteller: tuple[UUID, UUID]
) -> None:
    issuer_id, _ = aussteller
    with Session(engine) as session, session.begin():
        assert claim_number(session, issuer_id, 2026, "RE-2026-000001", "RE")
        assert candidate_number(session, issuer_id, 2026, "RE") == "RE-2026-000002"
        assert not claim_number(session, issuer_id, 2026, "RE-2026-000001", "RE")
    with Session(engine) as session:
        assert session.get_one(Counter, (issuer_id, 2026)).value == 1


@pytest.mark.parametrize("vorhanden", [False, True])
def test_abbruch_rollt_neuen_und_bestehenden_zaehler_zurueck(
    engine: Engine, aussteller: tuple[UUID, UUID], vorhanden: bool
) -> None:
    issuer_id, _ = aussteller
    if vorhanden:
        with Session(engine) as session, session.begin():
            assert claim_number(session, issuer_id, 2026, "RE-2026-000001", "RE")
    number = "RE-2026-000002" if vorhanden else "RE-2026-000001"
    with Session(engine) as session:
        assert claim_number(session, issuer_id, 2026, number, "RE")
        session.rollback()
    with Session(engine) as session:
        assert candidate_number(session, issuer_id, 2026, "RE") == number
        counter = session.get(Counter, (issuer_id, 2026))
        assert (counter.value if counter else None) == (1 if vorhanden else None)


def test_aussteller_und_jahre_haben_getrennte_zaehler(
    engine: Engine, aussteller: tuple[UUID, UUID]
) -> None:
    first, second = aussteller
    with Session(engine) as session, session.begin():
        assert claim_number(session, first, 2026, "RE-2026-000001", "RE")
        assert claim_number(session, first, 2026, "RE-2026-000002", "RE")
        assert claim_number(session, first, 2027, "RE-2027-000001", "RE")
        assert claim_number(session, second, 2026, "RE-2026-000001", "RE")
    with Session(engine) as session:
        assert candidate_number(session, first, 2026, "RE") == "RE-2026-000003"
        assert candidate_number(session, first, 2027, "RE") == "RE-2027-000002"
        assert candidate_number(session, second, 2026, "RE") == "RE-2026-000002"
        assert candidate_number(session, second, 2027, "RE") == "RE-2027-000001"
