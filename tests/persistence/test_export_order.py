"""Regression tests for the ordering and pagination of accounting export attempts."""

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices.persistence.export_history import ExportRecord, history, record_export
from invoices.persistence.models import IssuerRecord


@pytest.fixture
def aussteller(engine: Engine) -> tuple[UUID, UUID]:
    ids = uuid4(), uuid4()
    with Session(engine) as session, session.begin():
        session.add_all(IssuerRecord(id=issuer_id, current_version=1) for issuer_id in ids)
    return ids


def _abrufen(engine: Engine, issuer_id: UUID, zeit: datetime, anzahl: int) -> None:
    record_export(
        engine,
        issuer_id,
        created_at=zeit,
        actor="api:synthetisch",
        period="2026-10",
        include_xml=False,
        count=anzahl,
        sha256=None,
    )


def test_verlauf_folgt_dem_beginn_auch_bei_spaetem_abschluss_und_zeitumstellung(
    engine: Engine, aussteller: tuple[UUID, UUID]
) -> None:
    erster, zweiter = aussteller
    zeiten = [
        datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
        datetime(2026, 10, 25, 1, 30, tzinfo=UTC),
        datetime(2026, 10, 25, 2, 45, tzinfo=timezone(timedelta(hours=2))),
        datetime(2026, 10, 25, 2, 30, tzinfo=timezone(timedelta(hours=1))),
        datetime(2026, 10, 25, 0, 29, 59, 999999, tzinfo=UTC),
        datetime(2026, 10, 25, 1, 30, 0, 1, tzinfo=UTC),
    ]
    for anzahl, zeit in enumerate(zeiten):
        _abrufen(engine, erster, zeit, anzahl)
    _abrufen(engine, zweiter, datetime(2026, 10, 26, tzinfo=UTC), 99)

    with Session(engine) as session:
        gespeichert = {
            anzahl: zeit
            for anzahl, zeit in session.execute(
                select(ExportRecord.count, ExportRecord.created_at).where(
                    ExportRecord.issuer_id == erster
                )
            )
        }
    assert gespeichert == {
        0: "2026-10-25T00:30:00.000000+00:00",
        1: "2026-10-25T01:30:00.000000+00:00",
        2: "2026-10-25T00:45:00.000000+00:00",
        3: "2026-10-25T01:30:00.000000+00:00",
        4: "2026-10-25T00:29:59.999999+00:00",
        5: "2026-10-25T01:30:00.000001+00:00",
    }

    komplett = history(engine, erster)
    assert [eintrag.count for eintrag in komplett.items] == [5, 3, 1, 2, 0, 4]
    assert [eintrag.created_at.isoformat() for eintrag in komplett.items] == [
        "2026-10-25T02:30:00.000001+01:00",
        "2026-10-25T02:30:00+01:00",
        "2026-10-25T02:30:00+01:00",
        "2026-10-25T02:45:00+02:00",
        "2026-10-25T02:30:00+02:00",
        "2026-10-25T02:29:59.999999+02:00",
    ]
    assert komplett.next_cursor is None


def test_seiten_ueberspringen_und_verdoppeln_keine_eintraege(
    engine: Engine, aussteller: tuple[UUID, UUID]
) -> None:
    erster, zweiter = aussteller
    basis = datetime(2026, 3, 1, tzinfo=UTC)
    for anzahl, sekunden in enumerate([2, 4, 1, 4, 3, 0]):
        _abrufen(engine, erster, basis + timedelta(seconds=sekunden), anzahl)
    _abrufen(engine, zweiter, basis + timedelta(seconds=9), 99)
    fremder_cursor = history(engine, zweiter).items[0].id
    assert history(engine, erster, cursor=fremder_cursor).items == []
    assert history(engine, erster, cursor=10**8).items == []

    erste = history(engine, erster, limit=2)
    assert [eintrag.count for eintrag in erste.items] == [3, 1]
    assert erste.next_cursor is not None
    # A new attempt newer than the cursor must not shift later pages.
    _abrufen(engine, erster, basis + timedelta(seconds=10), 100)
    zweite = history(engine, erster, cursor=erste.next_cursor, limit=2)
    assert [eintrag.count for eintrag in zweite.items] == [4, 0]
    assert zweite.next_cursor is not None
    dritte = history(engine, erster, cursor=zweite.next_cursor, limit=2)
    assert [eintrag.count for eintrag in dritte.items] == [2, 5]
    assert dritte.next_cursor is None
    ids = [eintrag.id for seite in (erste, zweite, dritte) for eintrag in seite.items]
    assert len(set(ids)) == 6
