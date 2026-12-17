"""Tests for issuer versioning and transaction isolation."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.persistence import Conflict, create_issuer, get_issuer, update_issuer
from invoices.persistence.models import MAX_LOGO_BYTES


@pytest.fixture
def issuer_profile() -> Issuer:
    return Issuer(
        name="Musterkanzlei",
        street="Beispielweg 5",
        postal_code="10115",
        city="Berlin",
        country="DE",
        tax_number="123/456/78901",
        tax_category="standard",
    )


def test_fassungen_und_logos_bleiben_abrufbar(engine: Engine, issuer_profile: Issuer) -> None:
    with Session(engine) as session, session.begin():
        first = create_issuer(session, issuer_profile)
        second = update_issuer(session, first.issuer_id, 1, issuer_profile, b"logo-a")
        changed = issuer_profile.model_copy(update={"name": "Neue Musterkanzlei"})
        third = update_issuer(session, first.issuer_id, 2, changed, None)
        assert (first.version, second.version, third.version) == (1, 2, 3)
    with Session(engine) as session:
        assert get_issuer(session, first.issuer_id, 1) == first
        assert get_issuer(session, first.issuer_id, 2) == second
        assert get_issuer(session, first.issuer_id) == third
        assert get_issuer(session, first.issuer_id).logo is None


def test_aussteller_sind_getrennt(engine: Engine, issuer_profile: Issuer) -> None:
    with Session(engine) as session, session.begin():
        first = create_issuer(session, issuer_profile)
        other = create_issuer(session, issuer_profile)
        update_issuer(session, first.issuer_id, 1, issuer_profile, b"nur-a")
    with Session(engine) as session:
        assert get_issuer(session, other.issuer_id) == other
        with pytest.raises(LookupError):
            get_issuer(session, other.issuer_id, 2)
        with pytest.raises(LookupError):
            get_issuer(session, uuid4())
        with pytest.raises(LookupError):
            update_issuer(session, uuid4(), 1, issuer_profile, None)


def test_zurueckgerollte_aenderung_bleibt_unsichtbar(
    engine: Engine, issuer_profile: Issuer
) -> None:
    with Session(engine) as session, session.begin():
        first = create_issuer(session, issuer_profile)
    with Session(engine) as session:
        update_issuer(session, first.issuer_id, 1, issuer_profile, b"verworfen")
        session.rollback()
    with Session(engine) as session:
        assert get_issuer(session, first.issuer_id) == first
        with pytest.raises(LookupError):
            get_issuer(session, first.issuer_id, 2)


def test_nur_eine_gleichzeitige_aenderung_gewinnt(engine: Engine, issuer_profile: Issuer) -> None:
    with Session(engine) as session, session.begin():
        first = create_issuer(session, issuer_profile)
    barrier = Barrier(2, timeout=15)

    def change(logo: bytes) -> bool:
        with Session(engine) as session:
            barrier.wait()
            try:
                update_issuer(session, first.issuer_id, 1, issuer_profile, logo)
                session.commit()
            except Conflict:
                session.rollback()
                return False
            return True

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(change, (b"eins", b"zwei")))
    assert sorted(results) == [False, True]
    with Session(engine) as session:
        latest = get_issuer(session, first.issuer_id)
        assert latest.version == 2
        assert latest.logo == (b"eins" if results[0] else b"zwei")
        with pytest.raises(LookupError):
            get_issuer(session, first.issuer_id, 3)


def test_logo_groessengrenze_vor_schreibzugriff(engine: Engine, issuer_profile: Issuer) -> None:
    with Session(engine) as session, session.begin():
        first = create_issuer(session, issuer_profile)
        with pytest.raises(ValueError):
            update_issuer(session, first.issuer_id, 1, issuer_profile, b"x" * (MAX_LOGO_BYTES + 1))
        second = update_issuer(session, first.issuer_id, 1, issuer_profile, b"x" * MAX_LOGO_BYTES)
    with Session(engine) as session:
        assert get_issuer(session, first.issuer_id) == second


def test_ungueltige_erwartete_fassung_schreibt_nichts(
    engine: Engine, issuer_profile: Issuer
) -> None:
    with Session(engine) as session, session.begin():
        first = create_issuer(session, issuer_profile)
        with pytest.raises(ValueError):
            update_issuer(session, first.issuer_id, 0, issuer_profile, None)
        assert get_issuer(session, first.issuer_id) == first
