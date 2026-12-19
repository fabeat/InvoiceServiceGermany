"""Tests for transactional, issuer-scoped archive settings."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.persistence import create_issuer
from invoices.persistence.archiving import (
    ArchiveChanged,
    ArchiveLocked,
    ArchiveSetting,
    change_setting,
    freeze_setting,
    lock_issuer,
    read_setting,
)


@pytest.fixture
def issuer_ids(engine: Engine):
    profile = Issuer(
        name="Musterkanzlei",
        street="Beispielweg 5",
        postal_code="10115",
        city="Berlin",
        country="DE",
        tax_number="123/456/78901",
        tax_category="standard",
    )
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile)
    return first.issuer_id, second.issuer_id


def test_standard_ist_fluechtig_und_aussteller_sind_getrennt(engine: Engine, issuer_ids) -> None:
    first, second = issuer_ids
    with Session(engine) as session:
        default = read_setting(session, first)
        assert (default.issuer_id, default.mode, default.version, default.target) == (
            first,
            "local",
            1,
            None,
        )
        assert session.scalar(select(func.count()).select_from(ArchiveSetting)) == 0
    with Session(engine) as session, session.begin():
        changed = change_setting(session, first, "s3", 1)
        assert (changed.mode, changed.version, changed.target) == ("s3", 2, None)
    with Session(engine) as session:
        assert read_setting(session, first).mode == "s3"
        assert read_setting(session, second).mode == "local"
        assert read_setting(session, second).version == 1
        assert session.scalar(select(func.count()).select_from(ArchiveSetting)) == 1
        with pytest.raises(LookupError):
            read_setting(session, uuid4())
        with pytest.raises(LookupError):
            lock_issuer(session, uuid4())
        with pytest.raises(LookupError):
            change_setting(session, uuid4(), "disabled", 1)


def test_veraltete_version_aendert_nichts(engine: Engine, issuer_ids) -> None:
    first, _ = issuer_ids
    with Session(engine) as session, session.begin():
        with pytest.raises(ArchiveChanged):
            change_setting(session, first, "disabled", 0)
        changed = change_setting(session, first, "disabled", 1)
        assert changed.version == 2
        with pytest.raises(ArchiveChanged):
            change_setting(session, first, "s3", 1)
        assert read_setting(session, first).mode == "disabled"
        assert read_setting(session, first).version == 2
        assert change_setting(session, first, "local", 2).version == 3


@pytest.mark.parametrize("target", ["disabled", "", "local:/archiv"])
def test_festgeschriebenes_ziel_ist_unveraenderlich(
    engine: Engine, issuer_ids, target: str
) -> None:
    first, second = issuer_ids
    with Session(engine) as session, session.begin():
        lock_issuer(session, first)
        frozen = freeze_setting(session, first, target)
        assert (frozen.mode, frozen.version, frozen.target) == ("local", 2, target)
        assert freeze_setting(session, first, target).version == 2
        with pytest.raises(ArchiveLocked):
            freeze_setting(session, first, target + "-anders")
        with pytest.raises(ArchiveLocked):
            change_setting(session, first, "disabled", 1)
        assert read_setting(session, second).target is None
    with Session(engine) as session:
        assert read_setting(session, first).target == target
        assert read_setting(session, second).target is None


def test_aenderung_und_festschreibung_folgen_dem_rollback(engine: Engine, issuer_ids) -> None:
    first, _ = issuer_ids
    with Session(engine) as session:
        change_setting(session, first, "s3", 1)
        lock_issuer(session, first)
        freeze_setting(session, first, "s3:beispiel")
        session.rollback()
    with Session(engine) as session, session.begin():
        current = read_setting(session, first)
        assert (current.mode, current.version, current.target) == ("local", 1, None)
        change_setting(session, first, "disabled", 1)
    with Session(engine) as session:
        lock_issuer(session, first)
        freeze_setting(session, first, "disabled")
        session.rollback()
    with Session(engine) as session:
        current = read_setting(session, first)
        assert (current.mode, current.version, current.target) == ("disabled", 2, None)


def test_gleichzeitige_aenderungen_erkennen_konflikt(engine: Engine, issuer_ids) -> None:
    first, _ = issuer_ids
    barrier = Barrier(2, timeout=15)

    def change(mode: str) -> bool:
        with Session(engine) as session:
            barrier.wait()
            try:
                change_setting(session, first, mode, 1)
                session.commit()
            except ArchiveChanged:
                session.rollback()
                return False
            return True

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(change, ("s3", "disabled")))
    assert sorted(results) == [False, True]
    with Session(engine) as session:
        setting = read_setting(session, first)
        assert (setting.mode, setting.version) == (("s3" if results[0] else "disabled"), 2)


def test_gleichzeitige_erstanlage_verschiedener_konten(engine: Engine, issuer_ids) -> None:
    first, second = issuer_ids
    barrier = Barrier(2, timeout=15)

    def change(issuer_id) -> None:
        with Session(engine) as session, session.begin():
            barrier.wait()
            change_setting(session, issuer_id, "s3", 1)

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(change, (first, second)))
    with Session(engine) as session:
        for issuer_id in (first, second):
            setting = read_setting(session, issuer_id)
            assert (setting.issuer_id, setting.mode, setting.version) == (issuer_id, "s3", 2)


def test_gleichzeitige_festschreibung_erhaelt_ein_ziel(engine: Engine, issuer_ids) -> None:
    first, _ = issuer_ids
    barrier = Barrier(2, timeout=15)

    def freeze(target: str) -> bool:
        with Session(engine) as session:
            barrier.wait()
            try:
                lock_issuer(session, first)
                freeze_setting(session, first, target)
                session.commit()
            except ArchiveLocked:
                session.rollback()
                return False
            return True

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(freeze, ("lokal:a", "lokal:b")))
    assert sorted(results) == [False, True]
    with Session(engine) as session:
        setting = read_setting(session, first)
        assert (setting.target, setting.version) == (("lokal:a" if results[0] else "lokal:b"), 2)


def test_geladenes_objekt_verdeckt_keine_neuere_fassung(engine: Engine, issuer_ids) -> None:
    first, _ = issuer_ids
    with Session(engine, expire_on_commit=False) as session:
        change_setting(session, first, "s3", 1)
        session.commit()
        old = read_setting(session, first)
        session.commit()
        with Session(engine) as other, other.begin():
            change_setting(other, first, "disabled", 2)
        assert old.version == 2
        with pytest.raises(ArchiveChanged):
            change_setting(session, first, "local", 2)
        assert (old.mode, old.version) == ("disabled", 3)
        session.rollback()


@pytest.mark.parametrize("target", [None, 42, b"synthetic"])
def test_ziel_muss_ein_string_sein(engine: Engine, issuer_ids, target: object) -> None:
    first, _ = issuer_ids
    with Session(engine) as session, session.begin():
        lock_issuer(session, first)
        with pytest.raises(ValueError):
            freeze_setting(session, first, cast(str, target))
        assert read_setting(session, first).target is None
