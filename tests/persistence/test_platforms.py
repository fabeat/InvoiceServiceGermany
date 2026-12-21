"""Tests for platform-scoped company registration and lookup."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session

from invoices.database import engine_for
from invoices.persistence import Base, create_issuer, update_issuer
from invoices.persistence.models import IssuerRecord, IssuerVersionRecord
from invoices.persistence.platforms import (
    DuplicateCompany,
    PlatformIssuer,
    companies,
    create_platform,
    link_company,
    register_company,
    resolve_company,
)
from invoices.platform_contracts import Registration


@pytest.fixture
def anmeldung() -> Registration:
    return Registration(
        external_id="kanzlei_1",
        name="Musterkanzlei",
        street="Beispielweg 5",
        postal_code="10115",
        city="Berlin",
        country="DE",
        tax_number="123/456/78901",
        tax_category="standard",
    )


def test_kennungen_sind_je_plattform_getrennt_und_sortiert(
    engine: Engine, anmeldung: Registration
) -> None:
    with Session(engine) as session, session.begin():
        erste = create_platform(session, "Erste Plattform")
        zweite = create_platform(session, "Zweite Plattform")
        firma = register_company(session, erste, anmeldung)
        fremde = register_company(session, zweite, anmeldung)
        davor = register_company(session, erste, anmeldung.model_copy(update={"external_id": "a"}))
        assert firma.issuer_id != fremde.issuer_id
        assert companies(session, erste) == [davor, firma]
        assert companies(session, zweite) == [fremde]
        assert companies(session, uuid4()) == []
        assert resolve_company(session, erste, firma.external_id) == firma.issuer_id
        assert resolve_company(session, zweite, firma.external_id) == fremde.issuer_id
        with pytest.raises(LookupError):
            resolve_company(session, zweite, davor.external_id)
        with pytest.raises(LookupError):
            resolve_company(session, uuid4(), firma.external_id)
        update_issuer(
            session,
            firma.issuer_id,
            1,
            anmeldung.profile().model_copy(update={"name": "Neuer Name"}),
            None,
        )
        assert companies(session, erste)[1].name == "Neuer Name"
        assert companies(session, zweite)[0].name == anmeldung.name


def test_kollision_und_unbekannte_plattform_hinterlassen_keinen_aussteller(
    engine: Engine, anmeldung: Registration
) -> None:
    with Session(engine) as session, session.begin():
        plattform = create_platform(session, "Plattform")
        firma = register_company(session, plattform, anmeldung)
        with pytest.raises(DuplicateCompany):
            register_company(session, plattform, anmeldung)
        with pytest.raises(LookupError):
            register_company(session, uuid4(), anmeldung)
        assert companies(session, plattform) == [firma]
        assert session.scalar(select(func.count()).select_from(IssuerRecord)) == 1
        assert session.scalar(select(func.count()).select_from(IssuerVersionRecord)) == 1
    with Session(engine) as session:
        assert companies(session, plattform) == [firma]
        assert session.scalar(select(func.count()).select_from(IssuerRecord)) == 1


def test_bestand_kann_nur_einmal_und_ohne_verschiebung_zugeordnet_werden(
    engine: Engine, anmeldung: Registration
) -> None:
    with Session(engine) as session, session.begin():
        erste = create_platform(session, "Erste Plattform")
        zweite = create_platform(session, "Zweite Plattform")
        bestand = create_issuer(session, anmeldung.profile())
        andere = create_issuer(session, anmeldung.profile())
        firma = link_company(session, erste, bestand.issuer_id, "bestand")
        with pytest.raises(DuplicateCompany):
            link_company(session, erste, bestand.issuer_id, "bestand")
        with pytest.raises(DuplicateCompany):
            link_company(session, zweite, bestand.issuer_id, "neu")
        with pytest.raises(DuplicateCompany):
            link_company(session, erste, andere.issuer_id, "bestand")
        with pytest.raises(LookupError):
            link_company(session, uuid4(), andere.issuer_id, "neu")
        with pytest.raises(LookupError):
            link_company(session, uuid4(), bestand.issuer_id, "neu")
        with pytest.raises(LookupError):
            link_company(session, zweite, uuid4(), "neu")
        assert companies(session, erste) == [firma]
        assert companies(session, zweite) == []
        assert link_company(session, zweite, andere.issuer_id, "neu").issuer_id == andere.issuer_id
    with Session(engine) as session:
        assert resolve_company(session, erste, "bestand") == bestand.issuer_id
        assert resolve_company(session, zweite, "neu") == andere.issuer_id


@pytest.mark.parametrize("kennung", ["", " ABC", "abc ", "ABC", "a.b", "a\n", "_a", "a" * 65])
def test_ungueltige_kennungen_werden_unveraendert_abgelehnt(
    engine: Engine, anmeldung: Registration, kennung: str
) -> None:
    with Session(engine) as session, session.begin():
        plattform = create_platform(session, "Plattform")
        bestand = create_issuer(session, anmeldung.profile())
        with pytest.raises(ValueError):
            register_company(
                session, plattform, anmeldung.model_copy(update={"external_id": kennung})
            )
        with pytest.raises(ValueError):
            link_company(session, plattform, bestand.issuer_id, kennung)
        with pytest.raises(ValueError):
            resolve_company(session, plattform, kennung)
        assert companies(session, plattform) == []


def test_transaktion_des_aufrufers_entscheidet_ueber_speicherung(
    engine: Engine, anmeldung: Registration
) -> None:
    with Session(engine) as session, session.begin():
        plattform = create_platform(session, "Plattform")
        bestand = create_issuer(session, anmeldung.profile())
    with Session(engine) as session:
        register_company(session, plattform, anmeldung)
        link_company(session, plattform, bestand.issuer_id, "bestand")
        session.rollback()
    with Session(engine) as session:
        assert companies(session, plattform) == []
        assert session.scalar(select(func.count()).select_from(IssuerRecord)) == 1


def test_nur_eine_gleichzeitige_registrierung_gewinnt(
    engine: Engine, anmeldung: Registration
) -> None:
    with Session(engine) as session, session.begin():
        plattform = create_platform(session, "Plattform")
    start = Barrier(2, timeout=15)

    def registrieren(_: int) -> bool:
        with Session(engine) as session:
            start.wait()
            try:
                register_company(session, plattform, anmeldung)
                session.commit()
            except DuplicateCompany:
                session.commit()
                return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(registrieren, range(2))) == [False, True]
    with Session(engine) as session:
        assert len(companies(session, plattform)) == 1
        assert session.scalar(select(func.count()).select_from(IssuerRecord)) == 1
        assert session.scalar(select(func.count()).select_from(IssuerVersionRecord)) == 1


def test_gleichzeitige_zuordnung_verschiebt_keinen_aussteller(
    engine: Engine, anmeldung: Registration
) -> None:
    with Session(engine) as session, session.begin():
        plattformen = [create_platform(session, name) for name in ("Eins", "Zwei")]
        aussteller = create_issuer(session, anmeldung.profile()).issuer_id
    start = Barrier(2, timeout=15)

    def zuordnen(plattform: UUID) -> bool:
        with Session(engine) as session:
            start.wait()
            try:
                link_company(session, plattform, aussteller, "bestand")
                session.commit()
            except DuplicateCompany:
                session.commit()
                return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        ergebnis = list(pool.map(zuordnen, plattformen))
    assert sorted(ergebnis) == [False, True]
    with Session(engine) as session:
        for plattform, gewonnen in zip(plattformen, ergebnis, strict=True):
            assert len(companies(session, plattform)) == int(gewonnen)


def test_unternehmensliste_liest_profile_ohne_logos_mit_einer_abfrage(
    engine: Engine, anmeldung: Registration
) -> None:
    with Session(engine) as session, session.begin():
        plattform = create_platform(session, "Plattform")
        register_company(session, plattform, anmeldung)
        register_company(session, plattform, anmeldung.model_copy(update={"external_id": "zweite"}))
    abfragen: list[str] = []

    def erfassen(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        many: bool,
    ) -> None:
        abfragen.append(statement)

    event.listen(engine, "before_cursor_execute", erfassen)
    try:
        with Session(engine) as session:
            assert len(companies(session, plattform)) == 2
    finally:
        event.remove(engine, "before_cursor_execute", erfassen)
    assert len(abfragen) == 1
    assert "logo" not in abfragen[0].lower()


def test_datenbank_kollation_verwechselt_keine_kennungen(
    tmp_path: Path, anmeldung: Registration
) -> None:
    db = engine_for(f"sqlite:///{tmp_path / 'collation.db'}")
    try:
        Base.metadata.create_all(db)
        with db.begin() as connection:
            connection.exec_driver_sql("DROP TABLE platform_issuers")
            connection.exec_driver_sql(
                "CREATE TABLE platform_issuers ("
                "issuer_id CHAR(32) PRIMARY KEY REFERENCES issuers(id), "
                "platform_id CHAR(32) NOT NULL REFERENCES platforms(id), "
                "external_id VARCHAR(64) COLLATE NOCASE NOT NULL, "
                "CONSTRAINT uq_platform_external UNIQUE (platform_id, external_id))"
            )
        with Session(db) as session, session.begin():
            plattform = create_platform(session, "Plattform")
            aussteller = create_issuer(session, anmeldung.profile())
            session.add(
                PlatformIssuer(
                    issuer_id=aussteller.issuer_id, platform_id=plattform, external_id="FIRM"
                )
            )
            session.flush()
            with pytest.raises(LookupError):
                resolve_company(session, plattform, "firm")
    finally:
        db.dispose()


def test_plattformname_hat_datenbankgrenze(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        create_platform(session, "a" * 120)
        with pytest.raises(ValueError):
            create_platform(session, "a" * 121)
