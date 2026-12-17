"""Tests for atomic number reservation and idempotent retries."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Barrier
from uuid import UUID

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.contracts import InvoiceRequest, Issuer, Preview
from invoices.persistence import Counter, Event, Invoice, create_issuer, update_issuer
from invoices.service import prepare_preview

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
HASH = "a" * 64


@pytest.fixture
def vorbereitet(engine: Engine) -> Preview:
    profile = Issuer.model_validate_json((EXAMPLES / "issuer.json").read_text())
    request = InvoiceRequest.model_validate_json((EXAMPLES / "invoice.json").read_text())
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
    return prepare_preview(request, issuer, date(2026, 12, 31))


def _nummern(engine: Engine) -> list[str]:
    with Session(engine) as session:
        return list(session.scalars(select(Invoice.number).order_by(Invoice.number)))


def test_jahreswechsel_beginnt_einen_neuen_nummernkreis(
    engine: Engine, vorbereitet: Preview
) -> None:
    folgejahr = prepare_preview(vorbereitet.request, vorbereitet.issuer, date(2027, 1, 1))
    for preview, key in ((vorbereitet, "a"), (vorbereitet, "b"), (folgejahr, "c")):
        ledger.reserve(engine, preview, key, HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001", "RE-2026-000002", "RE-2027-000001"]
    with Session(engine) as session:
        counters = session.scalars(select(Counter).order_by(Counter.year)).all()
        assert [(counter.year, counter.value) for counter in counters] == [(2026, 2), (2027, 1)]


def test_wiederholung_bleibt_nach_ausstelleraenderung_gueltig(
    engine: Engine, vorbereitet: Preview
) -> None:
    first = ledger.reserve(engine, vorbereitet, "a", HASH, "test")
    profile = vorbereitet.issuer.profile.model_copy(update={"name": "Neuer Beispielname"})
    with Session(engine) as session, session.begin():
        changed = update_issuer(session, vorbereitet.issuer.issuer_id, 1, profile, None)
    aktuell = prepare_preview(vorbereitet.request, changed, vorbereitet.issue_date)
    assert ledger.reserve(engine, vorbereitet, "a", HASH, "test") == first
    assert ledger.reserve(engine, aktuell, "a", HASH, "test") == first
    with pytest.raises(ledger.BillingConflict, match="Idempotency"):
        ledger.reserve(engine, aktuell, "a", "b" * 64, "test")
    with pytest.raises(ledger.BillingConflict, match="Issuer version"):
        ledger.reserve(engine, vorbereitet, "b", HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001"]
    ledger.reserve(engine, aktuell, "b", HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001", "RE-2026-000002"]


def test_fehler_nach_flush_rollt_nummer_und_beleg_zurueck(
    engine: Engine, vorbereitet: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    def abbrechen(session: Session, row: Invoice, action: str, actor: str) -> None:
        assert row.id is not None
        assert session.get(Counter, (vorbereitet.issuer.issuer_id, 2026)) is not None
        raise RuntimeError("Simulierter Abbruch")

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "record", abbrechen)
        with pytest.raises(RuntimeError, match="Simulierter Abbruch"):
            ledger.reserve(engine, vorbereitet, "a", HASH, "test")
    with Session(engine) as session:
        assert not session.scalars(select(Invoice)).all()
        assert not session.scalars(select(Counter)).all()
        assert not session.scalars(select(Event)).all()
    ledger.reserve(engine, vorbereitet, "a", HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001"]


@pytest.mark.parametrize("gleicher_schluessel", [True, False])
def test_gleichzeitige_reservierungen(
    engine: Engine, vorbereitet: Preview, gleicher_schluessel: bool
) -> None:
    barrier = Barrier(6, timeout=15)

    def reservieren(index: int) -> UUID:
        barrier.wait()
        key = "a" if gleicher_schluessel else str(index)
        return ledger.reserve(engine, vorbereitet, key, HASH, "test")

    with ThreadPoolExecutor(max_workers=6) as executor:
        ids = list(executor.map(reservieren, range(6)))
    anzahl = 1 if gleicher_schluessel else 6
    assert len(set(ids)) == anzahl
    assert _nummern(engine) == [f"RE-2026-{index:06d}" for index in range(1, anzahl + 1)]
    with Session(engine) as session:
        assert len(session.scalars(select(Event)).all()) == anzahl


def test_aussteller_reservieren_gleichzeitig_unabhaengig(
    engine: Engine, vorbereitet: Preview
) -> None:
    with Session(engine) as session, session.begin():
        anderer = create_issuer(session, vorbereitet.issuer.profile)
    andere_vorschau = prepare_preview(vorbereitet.request, anderer, vorbereitet.issue_date)
    barrier = Barrier(2, timeout=15)

    def reservieren(preview: Preview) -> UUID:
        barrier.wait()
        return ledger.reserve(engine, preview, "gleicher-schluessel", HASH, "test")

    with ThreadPoolExecutor(max_workers=2) as executor:
        ids = list(executor.map(reservieren, (vorbereitet, andere_vorschau)))
    assert len(set(ids)) == 2
    assert _nummern(engine) == ["RE-2026-000001", "RE-2026-000001"]
    with Session(engine) as session:
        counters = session.scalars(select(Counter)).all()
        assert {counter.issuer_id for counter in counters} == {
            vorbereitet.issuer.issuer_id,
            anderer.issuer_id,
        }
        assert all(counter.value == 1 for counter in counters)
