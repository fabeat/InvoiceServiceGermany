"""Tests for transactional delivery claims and recovery."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, event, select, update
from sqlalchemy.orm import Session

from invoices.persistence.billing import Invoice
from invoices.persistence.delivery import Outcome, claim, due, finish, renew
from invoices.persistence.mail import Delivery, DeliveryEvent
from invoices.persistence.models import IssuerRecord


@pytest.fixture
def deliveries(engine: Engine) -> tuple[UUID, UUID, UUID, UUID]:
    first, second, invoice_id, delivery_id, other_id = (uuid4() for _ in range(5))
    with Session(engine) as session, session.begin():
        session.add_all(IssuerRecord(id=issuer, current_version=1) for issuer in (first, second))
        session.flush()
        for issuer, status in ((first, "issued"), (second, "archive_pending")):
            session.add(
                Invoice(
                    issuer_id=issuer,
                    id=invoice_id,
                    issue_date=date(2026, 12, 18),
                    number="RE-2026-000001",
                    operation_key="synthetic",
                    request_hash="0" * 64,
                    status=status,
                    snapshot=b"synthetic",
                    link_active=1,
                    rules="synthetic",
                )
            )
        session.flush()
        for issuer, identifier in ((first, delivery_id), (second, other_id)):
            session.add(
                Delivery(
                    id=identifier,
                    issuer_id=issuer,
                    invoice_id=invoice_id,
                    operation_key="synthetic",
                    recipient="test@example.invalid",
                    actor="test",
                    config_hash="0" * 64,
                    status="queued",
                    attempts=0,
                    available_at=100,
                    created_at=100,
                )
            )
    return first, second, delivery_id, other_id


def _state(engine: Engine, delivery_id: UUID) -> tuple[str, int, int, str | None, UUID | None]:
    with Session(engine) as session:
        row = session.get_one(Delivery, delivery_id)
        return row.status, row.attempts, row.available_at, row.error, row.lease


def _events(engine: Engine, delivery_id: UUID) -> list[tuple[int, str, str | None]]:
    with Session(engine) as session:
        return [
            (row.at, row.status, row.error)
            for row in session.scalars(
                select(DeliveryEvent)
                .where(DeliveryEvent.delivery_id == delivery_id)
                .order_by(DeliveryEvent.id)
            )
        ]


def test_frist_und_ausstellergrenze_auch_bei_gleicher_beleg_id(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, second, delivery_id, other_id = deliveries
    assert due(engine, 99) == []
    assert due(engine, 100) == [(first, delivery_id)]
    assert claim(engine, second, delivery_id, 100) is None
    assert claim(engine, first, other_id, 100) is None
    assert claim(engine, second, other_id, 100) is None
    assert claim(engine, first, delivery_id, 99) is None
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    assert _state(engine, delivery_id) == ("sending", 1, 400, None, token)
    assert _events(engine, delivery_id) == [(100, "sending", None)]
    assert due(engine, 399) == []
    assert claim(engine, first, delivery_id, 399) is None
    assert not finish(engine, second, delivery_id, token, "sent", None, 101)
    assert not finish(engine, first, other_id, token, "sent", None, 101)
    assert not finish(engine, first, delivery_id, uuid4(), "sent", None, 101)
    assert finish(engine, first, delivery_id, token, "sent", None, 101)
    assert not finish(engine, first, delivery_id, token, "sent", None, 102)
    assert _state(engine, delivery_id) == ("sent", 1, 0, None, None)
    assert _state(engine, other_id) == ("queued", 0, 100, None, None)
    assert _events(engine, other_id) == []
    assert _events(engine, delivery_id) == [(100, "sending", None), (101, "sent", None)]


def test_parallel_uebernimmt_nur_ein_worker(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    barrier = Barrier(4, timeout=15)

    def uebernehmen(_: int) -> UUID | None:
        barrier.wait()
        return claim(engine, first, delivery_id, 100)

    with ThreadPoolExecutor(max_workers=4) as executor:
        tokens = [token for token in executor.map(uebernehmen, range(4)) if token is not None]
    assert len(tokens) == 1
    assert _state(engine, delivery_id) == ("sending", 1, 400, None, tokens[0])
    assert _events(engine, delivery_id) == [(100, "sending", None)]


def test_lease_wird_ohne_status_oder_verlaufswechsel_verlaengert(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    assert renew(engine, first, delivery_id, token, 100)
    assert _state(engine, delivery_id) == ("sending", 1, 400, None, token)
    assert renew(engine, first, delivery_id, token, 399)
    assert _state(engine, delivery_id) == ("sending", 1, 699, None, token)
    assert due(engine, 400) == []
    assert claim(engine, first, delivery_id, 400) is None
    assert _events(engine, delivery_id) == [(100, "sending", None)]


def test_verlaengerung_prueft_aussteller_auftrag_token_status_und_frist(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, second, delivery_id, other_id = deliveries
    assert not renew(engine, first, delivery_id, uuid4(), 100)
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    assert not renew(engine, second, delivery_id, token, 101)
    assert not renew(engine, first, other_id, token, 101)
    assert not renew(engine, first, delivery_id, uuid4(), 101)
    assert not renew(engine, first, delivery_id, token, 400)
    assert not renew(engine, first, delivery_id, token, 401)
    assert _state(engine, delivery_id) == ("sending", 1, 400, None, token)
    assert _state(engine, other_id) == ("queued", 0, 100, None, None)
    assert _events(engine, delivery_id) == [(100, "sending", None)]
    assert _events(engine, other_id) == []
    assert finish(engine, first, delivery_id, token, "sent", None, 402)
    assert not renew(engine, first, delivery_id, token, 403)
    assert _state(engine, delivery_id) == ("sent", 1, 0, None, None)
    assert _events(engine, delivery_id) == [(100, "sending", None), (402, "sent", None)]


def test_verlorene_lease_kann_nach_uebernahme_nicht_verlaengert_werden(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    # A second worker marks the expired send as uncertain before the first resumes.
    assert claim(engine, first, delivery_id, 400) is None
    assert not renew(engine, first, delivery_id, token, 399)
    assert _state(engine, delivery_id) == ("unknown", 1, 0, "acceptance_unclear", None)
    assert _events(engine, delivery_id) == [
        (100, "sending", None),
        (400, "unknown", "acceptance_unclear"),
    ]


def test_altes_token_verlaengert_keinen_neuen_versuch(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    old_token = claim(engine, first, delivery_id, 100)
    assert old_token is not None
    assert finish(engine, first, delivery_id, old_token, "temporary", "smtp_temporary", 100)
    new_token = claim(engine, first, delivery_id, 160)
    assert new_token is not None
    assert not renew(engine, first, delivery_id, old_token, 161)
    assert _state(engine, delivery_id) == ("sending", 2, 460, None, new_token)
    assert _events(engine, delivery_id) == [
        (100, "sending", None),
        (100, "retry", "smtp_temporary"),
        (160, "sending", None),
    ]


def test_verlaengerung_und_zweiter_worker_sind_atomar(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    barrier = Barrier(2, timeout=15)

    def verlaengern() -> bool:
        barrier.wait()
        return renew(engine, first, delivery_id, token, 399)

    def uebernehmen() -> UUID | None:
        barrier.wait()
        return claim(engine, first, delivery_id, 400)

    with ThreadPoolExecutor(max_workers=2) as executor:
        renewal = executor.submit(verlaengern)
        takeover = executor.submit(uebernehmen)
        renewed = renewal.result()
        assert takeover.result() is None
    if renewed:
        assert _state(engine, delivery_id) == ("sending", 1, 699, None, token)
        assert _events(engine, delivery_id) == [(100, "sending", None)]
    else:
        assert _state(engine, delivery_id) == ("unknown", 1, 0, "acceptance_unclear", None)
        assert _events(engine, delivery_id) == [
            (100, "sending", None),
            (400, "unknown", "acceptance_unclear"),
        ]


def test_abbruch_wird_unbekannt_und_nie_erneut_versendet(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, second, delivery_id, _ = deliveries
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    assert due(engine, 400) == [(first, delivery_id)]
    assert claim(engine, second, delivery_id, 400) is None
    assert _state(engine, delivery_id)[0] == "sending"
    assert claim(engine, first, delivery_id, 400) is None
    assert _state(engine, delivery_id) == ("unknown", 1, 0, "acceptance_unclear", None)
    assert not finish(engine, first, delivery_id, token, "sent", None, 401)
    assert claim(engine, first, delivery_id, 9999) is None
    assert due(engine, 9999) == []
    assert _events(engine, delivery_id) == [
        (100, "sending", None),
        (400, "unknown", "acceptance_unclear"),
    ]


def test_versuche_und_wartezeiten_enden_nach_fuenf_versuchen(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    now = 100
    expected: list[tuple[int, str, str | None]] = []
    for attempt, delay in enumerate((60, 300, 1800, 7200, 0), start=1):
        token = claim(engine, first, delivery_id, now)
        assert token is not None
        expected.append((now, "sending", None))
        assert finish(engine, first, delivery_id, token, "temporary", "smtp_temporary", now)
        status = "retry" if attempt < 5 else "failed"
        available = now + delay if delay else 0
        expected.append((now, status, "smtp_temporary"))
        assert _state(engine, delivery_id) == (status, attempt, available, "smtp_temporary", None)
        if delay:
            assert due(engine, available - 1) == []
            assert claim(engine, first, delivery_id, available - 1) is None
            assert due(engine, available) == [(first, delivery_id)]
        now = available
    assert due(engine, 99999) == []
    assert _events(engine, delivery_id) == expected


@pytest.mark.parametrize(("outcome", "status"), [("permanent", "failed"), ("unknown", "unknown")])
def test_endgueltige_fehler_werden_nicht_wiederholt(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID], outcome: str, status: str
) -> None:
    first, _, delivery_id, _ = deliveries
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    assert finish(engine, first, delivery_id, token, outcome, "smtp_error", 101)  # type: ignore[arg-type]
    assert _state(engine, delivery_id) == (status, 1, 0, "smtp_error", None)
    assert due(engine, 99999) == []
    assert _events(engine, delivery_id)[-1] == (101, status, "smtp_error")


def test_fehlertexte_werden_nicht_gespeichert(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    token = claim(engine, first, delivery_id, 100)
    assert token is not None
    with pytest.raises(ValueError):
        finish(engine, first, delivery_id, token, "temporary", "Fehler: geheim", 101)
    assert _state(engine, delivery_id) == ("sending", 1, 400, None, token)
    assert _events(engine, delivery_id) == [(100, "sending", None)]


@pytest.mark.parametrize("outcome", ["invalid", None, 42, [], {}])
def test_ungueltiger_ausgang_und_alte_lease_sind_wirkungslos(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID], outcome: object
) -> None:
    first, _, delivery_id, _ = deliveries
    old_token = claim(engine, first, delivery_id, 100)
    assert old_token is not None
    with pytest.raises(ValueError):
        finish(engine, first, delivery_id, old_token, cast(Outcome, outcome), None, 100)
    assert finish(engine, first, delivery_id, old_token, "temporary", "smtp_temporary", 100)
    new_token = claim(engine, first, delivery_id, 160)
    assert new_token is not None and new_token != old_token
    assert not finish(engine, first, delivery_id, old_token, "sent", None, 161)
    assert _state(engine, delivery_id) == ("sending", 2, 460, None, new_token)
    assert finish(engine, first, delivery_id, new_token, "sent", None, 161)


def test_ereignisfehler_rollt_uebergang_zurueck(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries

    def fehler(
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        if statement.lower().startswith("insert into delivery_events"):
            raise RuntimeError("Synthetic event failure")

    event.listen(engine, "before_cursor_execute", fehler)
    try:
        with pytest.raises(RuntimeError):
            claim(engine, first, delivery_id, 100)
    finally:
        event.remove(engine, "before_cursor_execute", fehler)
    assert _state(engine, delivery_id) == ("queued", 0, 100, None, None)
    assert _events(engine, delivery_id) == []


def test_faellige_auftraege_sind_begrenzt_und_sortiert(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    with Session(engine) as session, session.begin():
        original = session.get_one(Delivery, delivery_id)
        for index in range(12):
            session.add(
                Delivery(
                    id=uuid4(),
                    issuer_id=first,
                    invoice_id=original.invoice_id,
                    operation_key=f"synthetic-{index}",
                    recipient="test@example.invalid",
                    actor="test",
                    config_hash="0" * 64,
                    status="queued",
                    attempts=0,
                    available_at=99 - index,
                    created_at=100,
                )
            )
    result = due(engine, 100)
    assert len(result) == 10
    assert all(issuer == first for issuer, _ in result)
    assert [_state(engine, identifier)[2] for _, identifier in result] == list(range(88, 98))


def test_statuswechsel_des_belegs_verhindert_uebernahme(
    engine: Engine, deliveries: tuple[UUID, UUID, UUID, UUID]
) -> None:
    first, _, delivery_id, _ = deliveries
    with engine.begin() as connection:
        connection.execute(
            update(Invoice).where(Invoice.issuer_id == first).values(status="archive_pending")
        )
    assert due(engine, 100) == []
    assert claim(engine, first, delivery_id, 100) is None
    assert _state(engine, delivery_id) == ("queued", 0, 100, None, None)
