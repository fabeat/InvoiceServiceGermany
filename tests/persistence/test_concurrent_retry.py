"""Tests for retries that race with a committed issuance."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Event as ThreadEvent
from threading import get_ident

import pytest
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, Preview
from invoices.documents import UnsupportedGlyph
from invoices.documents.finalize import ValidationFailed, ValidatorUnavailable
from invoices.persistence import Counter, Event, Invoice, create_issuer
from invoices.service import prepare_preview

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
HASH = "a" * 64
OTHER_HASH = "b" * 64


@pytest.fixture
def preview(engine: Engine) -> Preview:
    profile = Issuer.model_validate_json((EXAMPLES / "issuer.json").read_text())
    request = InvoiceRequest.model_validate_json((EXAMPLES / "invoice.json").read_text())
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
    return prepare_preview(request, issuer, date(2026, 12, 31))


def _pdf(data: IssuanceSnapshot) -> bytes:
    return b"%PDF-1.7\n" + data.model_dump_json().encode()


@pytest.mark.parametrize(
    ("failure", "template_read"),
    [
        (ValidatorUnavailable, False),
        (ValidationFailed, False),
        (UnsupportedGlyph, False),
        (OSError, True),
        (OSError, False),
    ],
)
@pytest.mark.parametrize("changed_hash", [False, True])
def test_fehler_nach_paralleler_bestaetigung_liefert_gewinner_oder_konflikt(
    engine: Engine,
    preview: Preview,
    monkeypatch: pytest.MonkeyPatch,
    failure: type[Exception],
    template_read: bool,
    changed_hash: bool,
) -> None:
    entered, release = ThreadEvent(), ThreadEvent()
    main_thread = get_ident()
    original_version = ledger.rule_version
    renders: list[int] = []
    writes: list[str] = []

    def fail() -> None:
        entered.set()
        assert release.wait(15)
        raise failure("Simulierter Fehler")

    def version(data: Preview) -> str:
        if template_read and get_ident() != main_thread:
            fail()
        return original_version(data)

    def render(data: IssuanceSnapshot) -> bytes:
        renders.append(get_ident())
        if not template_read and get_ident() != main_thread:
            fail()
        return _pdf(data)

    def capture_writes(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        many: bool,
    ) -> None:
        if get_ident() != main_thread and statement.lstrip().split()[0].upper() in {
            "INSERT",
            "UPDATE",
            "DELETE",
        }:
            writes.append(statement)

    monkeypatch.setattr(ledger, "rule_version", version)
    monkeypatch.setattr(ledger, "validated_pdf", render)
    event.listen(engine, "before_cursor_execute", capture_writes)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(ledger.issue, engine, preview, "a", HASH, "test")
            try:
                assert entered.wait(15)
                winner_hash = OTHER_HASH if changed_hash else HASH
                winner = ledger.issue(engine, preview, "a", winner_hash, "test")
            finally:
                release.set()
            if changed_hash:
                with pytest.raises(ledger.BillingConflict, match="Idempotency"):
                    pending.result(timeout=15)
            else:
                assert pending.result(timeout=15) == winner
    finally:
        event.remove(engine, "before_cursor_execute", capture_writes)

    assert not writes
    assert len(renders) == (1 if template_read else 2)

    def unexpected_render(data: IssuanceSnapshot) -> bytes:
        pytest.fail("Ein gesichertes Original darf nicht erneut gerendert werden")

    monkeypatch.setattr(ledger, "validated_pdf", unexpected_render)
    assert ledger.issue(engine, preview, "a", winner_hash, "test") == winner
    with Session(engine) as session:
        rows = session.scalars(select(Invoice)).all()
        assert len(rows) == 1
        assert rows[0].id == winner
        assert rows[0].pdf == _pdf(ledger.snapshot(rows[0]))
        assert session.get_one(Counter, (preview.issuer.issuer_id, 2026)).value == 1
        assert len(session.scalars(select(Event)).all()) == 2


@pytest.mark.parametrize(
    ("failure", "expected", "template_read"),
    [
        (ValidatorUnavailable, ValidatorUnavailable, False),
        (ValidationFailed, ValidationFailed, False),
        (UnsupportedGlyph, UnsupportedGlyph, False),
        (OSError, ValidatorUnavailable, True),
        (OSError, ValidatorUnavailable, False),
    ],
)
def test_fehler_ohne_gewinner_hinterlaesst_keinen_beleg(
    engine: Engine,
    preview: Preview,
    monkeypatch: pytest.MonkeyPatch,
    failure: type[Exception],
    expected: type[Exception],
    template_read: bool,
) -> None:
    def fail(data: Preview | IssuanceSnapshot) -> bytes:
        raise failure("Simulierter Fehler")

    if template_read:
        monkeypatch.setattr(ledger, "rule_version", fail)
    else:
        monkeypatch.setattr(ledger, "validated_pdf", fail)
    with pytest.raises(expected) as error:
        ledger.issue(engine, preview, "a", HASH, "test")
    if failure is OSError:
        assert error.value.__suppress_context__
        assert "Simulierter Fehler" not in str(error.value)
    with Session(engine) as session:
        assert not session.scalars(select(Invoice)).all()
        assert not session.scalars(select(Counter)).all()
        assert not session.scalars(select(Event)).all()


@pytest.mark.parametrize("changed_hash", [False, True])
def test_letzter_versuch_prueft_parallelen_gewinner(
    engine: Engine, preview: Preview, monkeypatch: pytest.MonkeyPatch, changed_hash: bool
) -> None:
    entered, release = ThreadEvent(), ThreadEvent()
    main_thread = get_ident()
    calls = 0

    def version(data: Preview) -> str:
        nonlocal calls
        if get_ident() == main_thread:
            return "stabil"
        calls += 1
        if calls == 16:
            entered.set()
            assert release.wait(15)
        return "a" if calls % 2 else "b"

    monkeypatch.setattr(ledger, "rule_version", version)
    monkeypatch.setattr(ledger, "validated_pdf", _pdf)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(ledger.issue, engine, preview, "a", HASH, "test")
        try:
            assert entered.wait(15)
            winner = ledger.issue(
                engine, preview, "a", OTHER_HASH if changed_hash else HASH, "test"
            )
        finally:
            release.set()
        if changed_hash:
            with pytest.raises(ledger.BillingConflict, match="Idempotency"):
                pending.result(timeout=15)
        else:
            assert pending.result(timeout=15) == winner
    assert calls == 16
    with Session(engine) as session:
        assert len(session.scalars(select(Invoice)).all()) == 1
        assert session.get_one(Counter, (preview.issuer.issuer_id, 2026)).value == 1
        assert len(session.scalars(select(Event)).all()) == 2


def test_acht_fehlgeschlagene_versuche_bleiben_wiederholbar(
    engine: Engine, preview: Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def version(data: Preview) -> str:
        nonlocal calls
        calls += 1
        return str(calls % 2)

    monkeypatch.setattr(ledger, "rule_version", version)
    monkeypatch.setattr(ledger, "validated_pdf", _pdf)
    with pytest.raises(ledger.IssuanceBusy):
        ledger.issue(engine, preview, "a", HASH, "test")
    assert calls == 16
    with Session(engine) as session:
        assert not session.scalars(select(Invoice)).all()
        assert not session.scalars(select(Counter)).all()
        assert not session.scalars(select(Event)).all()
