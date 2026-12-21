"""Tests for issuer-scoped draft storage and transactional version checks."""

import json
import sqlite3
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices.contracts import AttachmentError
from invoices.database import engine_for
from invoices.draft_contracts import DraftInput, DraftUpdate
from invoices.persistence.drafts import (
    PAGE_SIZE,
    Draft,
    DraftConflict,
    MissingDraft,
    create,
    get,
    listing,
    remove,
    update_draft,
)
from invoices.persistence.models import Base, IssuerRecord

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


@pytest.fixture
def daten() -> DraftInput:
    invoice = json.loads((EXAMPLES / "invoice.json").read_text())
    del invoice["template"]
    del invoice["payment_terms_days"]
    del invoice["external_reference"]
    return DraftInput.model_validate_json(json.dumps({"invoice": invoice}))


@pytest.fixture
def aussteller(engine: Engine) -> tuple[UUID, UUID]:
    ids = uuid4(), uuid4()
    with Session(engine) as session, session.begin():
        session.add_all(IssuerRecord(id=id_, current_version=1) for id_ in ids)
    return ids


def _mit_anlagen(daten: DraftInput, files: dict[str, bytes]) -> DraftInput:
    invoice = json.loads(daten.invoice.model_dump_json(exclude_unset=True))
    invoice["attachments"] = [
        {"id": id_, "filename": f"{id_}.pdf", "description": "Musteranlage"} for id_ in files
    ]
    input_ = DraftInput.model_validate_json(json.dumps({"invoice": invoice}))
    attachments = [item.with_content(files[item.id]) for item in input_.invoice.attachments]
    return input_.model_copy(
        update={"invoice": input_.invoice.model_copy(update={"attachments": attachments})}
    )


def _kodiert(files: dict[str, bytes]) -> dict[str, str]:
    return {id_: b64encode(content).decode("ascii") for id_, content in files.items()}


def test_ausgelassene_felder_bleiben_beim_speichern_und_bearbeiten_ausgelassen(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], daten)
        assert saved.version == 1
    with Session(engine) as session:
        loaded = get(session, aussteller[0], saved.id)
        assert loaded == saved
        assert loaded.invoice.model_fields_set == daten.invoice.model_fields_set
        assert "template" not in loaded.invoice.model_fields_set
        assert "payment_terms_days" not in loaded.invoice.model_fields_set
        payload = session.scalar(select(Draft.payload).where(Draft.id == saved.id))
        assert payload is not None
        assert "template" not in json.loads(payload)
    with Session(engine) as session, session.begin():
        changed = update_draft(
            session, aussteller[0], saved.id, DraftUpdate(invoice=daten.invoice, version=1)
        )
        assert changed.version == 2
    with Session(engine) as session:
        assert get(session, aussteller[0], saved.id) == changed
        assert "template" not in get(session, aussteller[0], saved.id).invoice.model_fields_set


def test_fremde_und_fehlende_entwuerfe_sind_nicht_unterscheidbar(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], daten)
        other = create(session, aussteller[1], daten)
    with Session(engine) as session, session.begin():
        for id_ in (saved.id, uuid4()):
            with pytest.raises(MissingDraft):
                get(session, aussteller[1], id_)
            with pytest.raises(MissingDraft):
                update_draft(
                    session, aussteller[1], id_, DraftUpdate(invoice=daten.invoice, version=1)
                )
            with pytest.raises(MissingDraft):
                remove(session, aussteller[1], id_, 1)
        assert [item.id for item in listing(session, aussteller[1]).items] == [other.id]
        assert get(session, aussteller[0], saved.id) == saved


def test_veraltete_bearbeitung_und_loeschung_aendern_nichts(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], daten)
        changed = update_draft(
            session, aussteller[0], saved.id, DraftUpdate(invoice=daten.invoice, version=1)
        )
    with Session(engine) as session, session.begin():
        with pytest.raises(DraftConflict):
            update_draft(
                session, aussteller[0], saved.id, DraftUpdate(invoice=daten.invoice, version=1)
            )
        with pytest.raises(DraftConflict):
            remove(session, aussteller[0], saved.id, 1)
        assert get(session, aussteller[0], saved.id) == changed
        remove(session, aussteller[0], saved.id, 2)
        with pytest.raises(MissingDraft):
            get(session, aussteller[0], saved.id)
    with Session(engine) as session:
        assert listing(session, aussteller[0]).total == 0


def test_rollbacks_lassen_anlage_aenderung_und_loeschung_unveraendert(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    with Session(engine) as session:
        create(session, aussteller[0], daten)
        session.rollback()
        assert listing(session, aussteller[0]).total == 0
        session.rollback()
        with session.begin():
            saved = create(session, aussteller[0], daten)
        update_draft(
            session, aussteller[0], saved.id, DraftUpdate(invoice=daten.invoice, version=1)
        )
        session.rollback()
        assert get(session, aussteller[0], saved.id) == saved
        session.rollback()
        remove(session, aussteller[0], saved.id, 1)
        session.rollback()
        assert get(session, aussteller[0], saved.id) == saved


def test_seiten_sind_stabil_sortiert_und_zaehlen_nur_den_aussteller(
    engine: Engine,
    aussteller: tuple[UUID, UUID],
    daten: DraftInput,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "invoices.persistence.drafts._timestamp", lambda: "2026-01-01T00:00:00.000000+00:00"
    )
    with Session(engine) as session, session.begin():
        saved = [create(session, aussteller[0], daten) for _ in range(PAGE_SIZE + 3)]
        create(session, aussteller[1], daten)
    with Session(engine) as session:
        first = listing(session, aussteller[0])
        second = listing(session, aussteller[0], PAGE_SIZE)
        assert first.total == second.total == PAGE_SIZE + 3
        assert len(first.items) == PAGE_SIZE
        assert len(second.items) == 3
        assert [item.id for item in first.items + second.items] == sorted(
            (item.id for item in saved), key=lambda id_: id_.hex, reverse=True
        )
        assert all(item.customer == daten.invoice.customer.name for item in first.items)
        assert not listing(session, aussteller[0], PAGE_SIZE + 3).items
        with pytest.raises(ValueError):
            listing(session, aussteller[0], -1)


def test_parallele_bearbeitungen_haben_genau_einen_gewinner(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], daten)
    barrier = Barrier(2)

    def edit(inhalt: bytes) -> bytes | None:
        with Session(engine) as session:
            barrier.wait(timeout=10)
            try:
                with session.begin():
                    update_draft(
                        session,
                        aussteller[0],
                        saved.id,
                        DraftUpdate(
                            invoice=_mit_anlagen(daten, {"beleg": inhalt}).invoice, version=1
                        ),
                    )
                return inhalt
            except DraftConflict:
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(edit, content) for content in (b"%PDF-1.7 A", b"%PDF-1.7 B")]
        results = [future.result(timeout=15) for future in futures]
        assert results.count(None) == 1
        winner = next(result for result in results if result is not None)
    with Session(engine) as session:
        loaded = get(session, aussteller[0], saved.id)
        assert loaded.version == 2
        assert loaded.files == _kodiert({"beleg": winner})


def test_veralteter_sqlite_lesestand_erfordert_neue_transaktion(
    tmp_path: Path, daten: DraftInput
) -> None:
    path = tmp_path / "drafts.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
    engine = engine_for(f"sqlite:///{path}")
    try:
        Base.metadata.create_all(
            engine, tables=[Base.metadata.tables["issuers"], Base.metadata.tables["invoice_drafts"]]
        )
        issuer_id = uuid4()
        with Session(engine) as session, session.begin():
            session.add(IssuerRecord(id=issuer_id, current_version=1))
            session.flush()
            saved = create(session, issuer_id, daten)
        with Session(engine) as stale:
            assert get(stale, issuer_id, saved.id).version == 1
            with Session(engine) as writer, writer.begin():
                update_draft(
                    writer, issuer_id, saved.id, DraftUpdate(invoice=daten.invoice, version=1)
                )
            with pytest.raises(DraftConflict):
                update_draft(
                    stale, issuer_id, saved.id, DraftUpdate(invoice=daten.invoice, version=1)
                )
            stale.rollback()
            assert get(stale, issuer_id, saved.id).version == 2
    finally:
        engine.dispose()


def test_ausdrueckliche_vorlage_und_grosser_entwurf_bleiben_erhalten(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    invoice = json.loads(daten.invoice.model_dump_json(exclude_unset=True))
    invoice["template"] = {"id": "modern"}
    invoice["customer"]["name"] = "Neue Musterfirma"
    line = invoice["lines"][0] | {"details": "ä" * 500}
    invoice["lines"] = [line] * 100
    input_ = DraftInput.model_validate_json(json.dumps({"invoice": invoice}))
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], daten)
        changed = update_draft(
            session, aussteller[0], saved.id, DraftUpdate(invoice=input_.invoice, version=1)
        )
    with Session(engine) as session:
        loaded = get(session, aussteller[0], saved.id)
        assert loaded == changed
        assert loaded.invoice.template.id == "modern"
        assert "template" in loaded.invoice.model_fields_set
        assert loaded.invoice.lines[99].details == "ä" * 500
        assert listing(session, aussteller[0]).items[0].customer == "Neue Musterfirma"
        payload = session.scalar(select(Draft.payload).where(Draft.id == saved.id))
        assert payload is not None and len(payload) > 65535


def test_unerwarteter_datenbankfehler_bleibt_sichtbar(tmp_path: Path, daten: DraftInput) -> None:
    from sqlalchemy.exc import OperationalError

    engine = engine_for(f"sqlite:///{tmp_path / 'empty.db'}")
    try:
        with Session(engine) as session, pytest.raises(OperationalError):
            update_draft(session, uuid4(), uuid4(), DraftUpdate(invoice=daten.invoice, version=1))
    finally:
        engine.dispose()


def test_anlagen_werden_ersetzt_und_entfernt_wie_der_entwurf(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    erste = {"beleg": b"%PDF-1.7\nErster Beleg", "zweite": b"%PDF-1.7\nZweiter Beleg"}
    neue = {"beleg": b"%PDF-1.7\nErsetzter Beleg"}
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], _mit_anlagen(daten, erste))
        assert saved.files == _kodiert(erste)
        assert [item.id for item in saved.invoice.attachments] == list(erste)
        assert all(not item.content for item in saved.invoice.attachments)
        payload = session.scalar(select(Draft.payload).where(Draft.id == saved.id))
        assert payload is not None
        envelope = json.loads(payload)
        assert set(envelope) == {"invoice", "files"}
        assert envelope["files"] == _kodiert(erste)
        assert envelope["invoice"]["attachments"][0]["description"] == "Musteranlage"
    with Session(engine) as session, session.begin():
        assert get(session, aussteller[0], saved.id) == saved
        with pytest.raises(MissingDraft):
            get(session, aussteller[1], saved.id)
        with pytest.raises(MissingDraft):
            update_draft(
                session,
                aussteller[1],
                saved.id,
                DraftUpdate(invoice=_mit_anlagen(daten, neue).invoice, version=1),
            )
        changed = update_draft(
            session,
            aussteller[0],
            saved.id,
            DraftUpdate(invoice=_mit_anlagen(daten, neue).invoice, version=1),
        )
        assert changed.version == 2
        assert changed.files == _kodiert(neue)
        with pytest.raises(DraftConflict):
            update_draft(
                session,
                aussteller[0],
                saved.id,
                DraftUpdate(invoice=_mit_anlagen(daten, erste).invoice, version=1),
            )
        assert get(session, aussteller[0], saved.id) == changed
        ohne = update_draft(
            session, aussteller[0], saved.id, DraftUpdate(invoice=daten.invoice, version=2)
        )
        assert ohne.version == 3
        assert not ohne.files and not ohne.invoice.attachments
        payload = session.scalar(select(Draft.payload).where(Draft.id == saved.id))
        assert payload == daten.invoice.model_dump_json(exclude_unset=True).encode()
    with Session(engine) as session:
        assert get(session, aussteller[0], saved.id) == ohne


def test_fehlender_anlageninhalt_verhindert_speichern_und_bearbeiten(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput
) -> None:
    gebunden = _mit_anlagen(daten, {"beleg": b""})
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], daten)
        with pytest.raises(AttachmentError):
            create(session, aussteller[0], gebunden)
        with pytest.raises(AttachmentError):
            update_draft(
                session, aussteller[0], saved.id, DraftUpdate(invoice=gebunden.invoice, version=1)
            )
        assert get(session, aussteller[0], saved.id) == saved
        assert listing(session, aussteller[0]).total == 1


@pytest.mark.parametrize(
    "files", [[], {}, {"falsch": "YWJj"}, {"beleg": ""}, {"beleg": "???"}, {"beleg": 1}]
)
def test_beschaedigte_anlagenzuordnung_wird_nicht_gelesen(
    engine: Engine, aussteller: tuple[UUID, UUID], daten: DraftInput, files: object
) -> None:
    with Session(engine) as session, session.begin():
        saved = create(session, aussteller[0], _mit_anlagen(daten, {"beleg": b"%PDF-1.7"}))
        record = session.get(Draft, saved.id)
        assert record is not None
        envelope = json.loads(record.payload)
        envelope["files"] = files
        record.payload = json.dumps(envelope).encode()
    with Session(engine) as session, pytest.raises(ValueError):
        get(session, aussteller[0], saved.id)
