"""Tests for immutable, destination-bound S3 archive receipts."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from hashlib import sha256
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from invoices.archive.local import ArchiveError
from invoices.archive.s3 import S3Receipt
from invoices.persistence.billing import Invoice
from invoices.persistence.models import IssuerRecord
from invoices.persistence.receipts import ArchiveReceipt, load_receipt, save_receipt

ZIEL = "s3://synthetic-bucket/invoices"
FRIST = datetime(2035, 1, 1, tzinfo=UTC)


@pytest.fixture
def belege(engine: Engine) -> tuple[tuple, tuple]:
    keys = []
    with Session(engine) as session, session.begin():
        for index in range(2):
            issuer_id, invoice_id = uuid4(), uuid4()
            session.add(IssuerRecord(id=issuer_id, current_version=1))
            session.flush()
            pdf = f"Synthetisches Original {index}".encode()
            invoice = Invoice(
                issuer_id=issuer_id,
                id=invoice_id,
                issue_date=date(2026, 12, 18),
                number="RE-2026-000001",
                operation_key="a" * 64,
                request_hash="b" * 64,
                status="archive_pending",
                snapshot=b"synthetisch",
                pdf=pdf,
                digest=sha256(pdf).hexdigest(),
                link_active=1,
                rules="synthetisch",
            )
            session.add(invoice)
            keys.append((issuer_id, invoice_id))
    return keys[0], keys[1]


def _beleg(session: Session, key: tuple) -> Invoice:
    issuer_id, invoice_id = key
    return session.scalars(
        select(Invoice).where(Invoice.issuer_id == issuer_id, Invoice.id == invoice_id)
    ).one()


def _quittung(invoice: Invoice) -> S3Receipt:
    assert invoice.digest is not None
    return S3Receipt("version-1", invoice.digest, FRIST, True)


def test_quittung_ist_unveraenderlich_und_an_ziel_gebunden(engine: Engine, belege) -> None:
    erster, zweiter = belege
    with Session(engine) as session, session.begin():
        invoice = _beleg(session, erster)
        receipt = _quittung(invoice)
        stored = save_receipt(session, invoice, receipt, ZIEL)
        assert stored.invoice_sequence == invoice.sequence
        assert stored.target_hash == sha256(ZIEL.encode()).hexdigest()
        assert stored.retain_until == int(FRIST.timestamp())
        assert save_receipt(session, invoice, receipt, ZIEL) is stored
        assert load_receipt(session, invoice, ZIEL) == receipt
        with pytest.raises(ArchiveError):
            load_receipt(session, _beleg(session, zweiter), ZIEL)
        with pytest.raises(ArchiveError):
            save_receipt(session, _beleg(session, zweiter), receipt, ZIEL)
        with pytest.raises(ArchiveError):
            load_receipt(session, invoice, ZIEL + "-anders")
        with pytest.raises(ArchiveError):
            save_receipt(session, invoice, receipt, ZIEL + "-anders")
        for changed in (
            replace(receipt, version_id="version-2"),
            replace(receipt, retain_until=FRIST + timedelta(seconds=1)),
            replace(receipt, legal_hold=False),
        ):
            with pytest.raises(ArchiveError):
                save_receipt(session, invoice, changed, ZIEL)
    with Session(engine) as session:
        assert load_receipt(session, _beleg(session, erster), ZIEL) == receipt
        assert session.scalar(select(func.count()).select_from(ArchiveReceipt)) == 1


def test_quittung_folgt_dem_rollback(engine: Engine, belege) -> None:
    with Session(engine) as session:
        invoice = _beleg(session, belege[0])
        save_receipt(session, invoice, _quittung(invoice), ZIEL)
        session.rollback()
    with Session(engine) as session:
        with pytest.raises(ArchiveError):
            load_receipt(session, _beleg(session, belege[0]), ZIEL)
        assert session.scalar(select(func.count()).select_from(ArchiveReceipt)) == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("version_id", ""),
        ("version_id", "  "),
        ("version_id", "null"),
        ("version_id", None),
        ("digest", "a" * 63),
        ("digest", "A" * 64),
        ("digest", "f" * 64),
        ("retain_until", FRIST.replace(tzinfo=None)),
        ("retain_until", datetime(2035, 1, 1, tzinfo=timezone(timedelta(hours=1)))),
        ("retain_until", FRIST.replace(microsecond=1)),
        ("retain_until", datetime(1970, 1, 1, tzinfo=UTC)),
        ("retain_until", None),
        ("ciphertext_digest", "wrong"),
        ("ciphertext_digest", "A" * 64),
        ("legal_hold", 1),
        ("legal_hold", None),
    ],
)
def test_ungueltige_quittung_wird_nicht_gespeichert(
    engine: Engine, belege, field: str, value
) -> None:
    with Session(engine) as session, session.begin():
        invoice = _beleg(session, belege[0])
        receipt = replace(_quittung(invoice), **{field: value})
        with pytest.raises(ArchiveError):
            save_receipt(session, invoice, receipt, ZIEL)
        assert session.scalar(select(func.count()).select_from(ArchiveReceipt)) == 0


@pytest.mark.parametrize("field", ["version_id", "digest", "retain_until", "target_hash"])
def test_beschaedigte_quittung_wird_auch_beim_lesen_abgelehnt(
    engine: Engine, belege, field: str
) -> None:
    with Session(engine) as session, session.begin():
        invoice = _beleg(session, belege[0])
        stored = save_receipt(session, invoice, _quittung(invoice), ZIEL)
        setattr(
            stored,
            field,
            {
                "version_id": "null",
                "digest": "f" * 64,
                "retain_until": 2**62,
                "target_hash": "f" * 64,
            }[field],
        )
    with Session(engine) as session:
        with pytest.raises(ArchiveError):
            load_receipt(session, _beleg(session, belege[0]), ZIEL)


@pytest.mark.parametrize("target", ["", None, "\ud800"])
def test_ungueltiges_ziel_wird_abgelehnt(engine: Engine, belege, target) -> None:
    with Session(engine) as session:
        invoice = _beleg(session, belege[0])
        with pytest.raises(ArchiveError):
            save_receipt(session, invoice, _quittung(invoice), target)
        with pytest.raises(ArchiveError):
            load_receipt(session, invoice, target)


@pytest.mark.parametrize("receipt", [None, "synthetic", 42])
def test_ungueltiger_quittungstyp_wird_abgelehnt(engine: Engine, belege, receipt: object) -> None:
    with Session(engine) as session:
        invoice = _beleg(session, belege[0])
        with pytest.raises(ArchiveError):
            save_receipt(session, invoice, cast(S3Receipt, receipt), ZIEL)


def test_fehlende_referenz_wird_abgelehnt(engine: Engine, belege) -> None:
    with Session(engine) as session:
        invoice = _beleg(session, belege[0])
        invoice.digest = None
        with pytest.raises(ArchiveError):
            load_receipt(session, invoice, ZIEL)


def test_nicht_gespeicherter_beleg_wird_abgelehnt(engine: Engine) -> None:
    invoice = Invoice(sequence=0, digest="a" * 64)
    with Session(engine) as session:
        with pytest.raises(ArchiveError):
            save_receipt(session, invoice, _quittung(invoice), ZIEL)
        with pytest.raises(ArchiveError):
            load_receipt(session, invoice, ZIEL)
