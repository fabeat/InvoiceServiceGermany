"""Tests for atomic issuance and idempotent retries."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from uuid import UUID

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, Preview
from invoices.documents.finalize import ValidationFailed
from invoices.persistence import Counter, Event, Invoice, create_issuer, update_issuer
from invoices.service import prepare_preview

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
HASH = "a" * 64


def _synthetisches_pdf(data: IssuanceSnapshot) -> bytes:
    return b"%PDF-1.7\n" + data.model_dump_json().encode()


@pytest.fixture(autouse=True)
def schneller_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ledger, "validated_pdf", _synthetisches_pdf)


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


def test_original_und_pruefsumme_werden_mit_ereignissen_gesichert(
    engine: Engine, vorbereitet: Preview
) -> None:
    invoice_id = ledger.issue(engine, vorbereitet, "a", HASH, "test")
    with Session(engine) as session:
        row = ledger.find(session, vorbereitet.issuer.issuer_id, invoice_id)
        frozen = ledger.snapshot(row)
        assert frozen.number == "RE-2026-000001"
        assert row.status == "archive_pending"
        assert row.pdf is not None
        assert row.pdf == _synthetisches_pdf(frozen)
        assert row.digest == sha256(row.pdf).hexdigest()
        events = session.scalars(
            select(Event).where(Event.invoice_sequence == row.sequence).order_by(Event.id)
        ).all()
        assert [event.action for event in events] == ["validated", "archive_pending"]
        assert all(event.actor == "test" and len(event.checksum) == 64 for event in events)


def test_veralteter_kandidat_wird_mit_unveraendertem_datenstand_neu_gerendert(
    engine: Engine, vorbereitet: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    versuche: list[IssuanceSnapshot] = []

    def konkurrierend(data: IssuanceSnapshot) -> bytes:
        versuche.append(data)
        if len(versuche) == 1:
            ledger.issue(engine, vorbereitet, "anderer-auftrag", HASH, "test")
        return _synthetisches_pdf(data)

    monkeypatch.setattr(ledger, "validated_pdf", konkurrierend)
    invoice_id = ledger.issue(engine, vorbereitet, "a", HASH, "test")
    assert [data.number for data in versuche] == [
        "RE-2026-000001",
        "RE-2026-000001",
        "RE-2026-000002",
    ]
    assert versuche[0].model_dump(exclude={"number"}) == versuche[2].model_dump(exclude={"number"})
    with Session(engine) as session:
        row = ledger.find(session, vorbereitet.issuer.issuer_id, invoice_id)
        assert ledger.snapshot(row) == versuche[2]
        assert row.pdf is not None
        assert row.pdf == _synthetisches_pdf(versuche[2])
        assert row.digest == sha256(row.pdf).hexdigest()
        assert len(session.scalars(select(Event)).all()) == 4
    assert _nummern(engine) == ["RE-2026-000001", "RE-2026-000002"]


@pytest.mark.parametrize("vorhanden", [False, True])
def test_ausstelleraenderung_waehrend_rendern_verbraucht_keine_nummer(
    engine: Engine, vorbereitet: Preview, monkeypatch: pytest.MonkeyPatch, vorhanden: bool
) -> None:
    if vorhanden:
        ledger.issue(engine, vorbereitet, "erster", HASH, "test")
    profile = vorbereitet.issuer.profile.model_copy(update={"name": "Neuer Beispielname"})

    def aussteller_aendern(data: IssuanceSnapshot) -> bytes:
        with Session(engine) as session, session.begin():
            update_issuer(session, data.issuer.issuer_id, data.issuer.version, profile, None)
        return _synthetisches_pdf(data)

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "validated_pdf", aussteller_aendern)
        with pytest.raises(ledger.BillingConflict, match="Issuer version"):
            ledger.issue(engine, vorbereitet, "a", HASH, "test")
    assert _nummern(engine) == (["RE-2026-000001"] if vorhanden else [])
    with Session(engine) as session:
        counter = session.get(Counter, (vorbereitet.issuer.issuer_id, 2026))
        assert (counter.value if counter else None) == (1 if vorhanden else None)
        assert len(session.scalars(select(Event)).all()) == (2 if vorhanden else 0)


def test_validierungsfehler_hinterlaesst_keinen_beleg(
    engine: Engine, vorbereitet: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fehler(data: IssuanceSnapshot) -> bytes:
        raise ValidationFailed("Simulierter Validierungsfehler")

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "validated_pdf", fehler)
        with pytest.raises(ValidationFailed, match="Simulierter Validierungsfehler"):
            ledger.issue(engine, vorbereitet, "a", HASH, "test")
    with Session(engine) as session:
        assert not session.scalars(select(Invoice)).all()
        assert not session.scalars(select(Counter)).all()
        assert not session.scalars(select(Event)).all()
    ledger.issue(engine, vorbereitet, "a", HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001"]


def test_jahreswechsel_beginnt_einen_neuen_nummernkreis(
    engine: Engine, vorbereitet: Preview
) -> None:
    folgejahr = prepare_preview(vorbereitet.request, vorbereitet.issuer, date(2027, 1, 1))
    for preview, key in ((vorbereitet, "a"), (vorbereitet, "b"), (folgejahr, "c")):
        ledger.issue(engine, preview, key, HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001", "RE-2026-000002", "RE-2027-000001"]
    with Session(engine) as session:
        counters = session.scalars(select(Counter).order_by(Counter.year)).all()
        assert [(counter.year, counter.value) for counter in counters] == [(2026, 2), (2027, 1)]


def test_wiederholung_bleibt_nach_ausstelleraenderung_gueltig(
    engine: Engine, vorbereitet: Preview
) -> None:
    first = ledger.issue(engine, vorbereitet, "a", HASH, "test")
    profile = vorbereitet.issuer.profile.model_copy(update={"name": "Neuer Beispielname"})
    with Session(engine) as session, session.begin():
        changed = update_issuer(session, vorbereitet.issuer.issuer_id, 1, profile, None)
    aktuell = prepare_preview(vorbereitet.request, changed, vorbereitet.issue_date)

    def nicht_rendern(data: IssuanceSnapshot) -> bytes:
        pytest.fail("Ein gesichertes Original darf nicht erneut gerendert werden")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ledger, "validated_pdf", nicht_rendern)
        assert ledger.issue(engine, vorbereitet, "a", HASH, "test") == first
        assert ledger.issue(engine, aktuell, "a", HASH, "test") == first
        with pytest.raises(ledger.BillingConflict, match="Idempotency"):
            ledger.issue(engine, aktuell, "a", "b" * 64, "test")
    with pytest.raises(ledger.BillingConflict, match="Issuer version"):
        ledger.issue(engine, vorbereitet, "b", HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001"]
    ledger.issue(engine, aktuell, "b", HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001", "RE-2026-000002"]


def test_fehler_nach_flush_rollt_nummer_und_beleg_zurueck(
    engine: Engine, vorbereitet: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_record = ledger.record

    def abbrechen(session: Session, row: Invoice, action: str, actor: str) -> None:
        assert row.id is not None
        assert row.pdf is not None
        assert row.digest == sha256(row.pdf).hexdigest()
        assert session.get(Counter, (vorbereitet.issuer.issuer_id, 2026)) is not None
        original_record(session, row, action, actor)
        if action == "archive_pending":
            raise RuntimeError("Simulierter Abbruch")

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "record", abbrechen)
        with pytest.raises(RuntimeError, match="Simulierter Abbruch"):
            ledger.issue(engine, vorbereitet, "a", HASH, "test")
    with Session(engine) as session:
        assert not session.scalars(select(Invoice)).all()
        assert not session.scalars(select(Counter)).all()
        assert not session.scalars(select(Event)).all()
    ledger.issue(engine, vorbereitet, "a", HASH, "test")
    assert _nummern(engine) == ["RE-2026-000001"]


@pytest.mark.parametrize("gleicher_schluessel", [True, False])
def test_gleichzeitige_ausstellungen(
    engine: Engine, vorbereitet: Preview, gleicher_schluessel: bool
) -> None:
    barrier = Barrier(6, timeout=15)

    def ausstellen(index: int) -> UUID:
        barrier.wait()
        key = "a" if gleicher_schluessel else str(index)
        return ledger.issue(engine, vorbereitet, key, HASH, "test")

    with ThreadPoolExecutor(max_workers=6) as executor:
        ids = list(executor.map(ausstellen, range(6)))
    anzahl = 1 if gleicher_schluessel else 6
    assert len(set(ids)) == anzahl
    assert _nummern(engine) == [f"RE-2026-{index:06d}" for index in range(1, anzahl + 1)]
    with Session(engine) as session:
        assert len(session.scalars(select(Event)).all()) == 2 * anzahl


def test_unabhaengige_gleichzeitige_ausstellung(engine: Engine, vorbereitet: Preview) -> None:
    with Session(engine) as session, session.begin():
        anderer = create_issuer(session, vorbereitet.issuer.profile)
    andere_vorschau = prepare_preview(vorbereitet.request, anderer, vorbereitet.issue_date)
    barrier = Barrier(2, timeout=15)

    def ausstellen(preview: Preview) -> UUID:
        barrier.wait()
        return ledger.issue(engine, preview, "gleicher-schluessel", HASH, "test")

    with ThreadPoolExecutor(max_workers=2) as executor:
        ids = list(executor.map(ausstellen, (vorbereitet, andere_vorschau)))
    assert len(set(ids)) == 2
    assert _nummern(engine) == ["RE-2026-000001", "RE-2026-000001"]
    with Session(engine) as session:
        counters = session.scalars(select(Counter)).all()
        assert {counter.issuer_id for counter in counters} == {
            vorbereitet.issuer.issuer_id,
            anderer.issuer_id,
        }
        assert all(counter.value == 1 for counter in counters)
