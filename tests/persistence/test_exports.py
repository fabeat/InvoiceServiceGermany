"""Tests for accounting selection and issuer-scoped export history."""

from datetime import UTC, date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, event, select, update
from sqlalchemy.orm import Session

from invoices.contracts import (
    Attachment,
    InvoiceRequest,
    IssuanceSnapshot,
    Issuer,
    IssuerSnapshot,
    OriginalReference,
    ServicePeriod,
)
from invoices.domain.calculation import calculate
from invoices.persistence import Invoice, create_issuer
from invoices.persistence.exports import ExportRecord, history, record_export, select_entries
from invoices.service import prepare_preview

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
HASH = "a" * 64


@pytest.fixture
def aussteller(engine: Engine) -> tuple[IssuerSnapshot, IssuerSnapshot]:
    profil = Issuer.model_validate_json((EXAMPLES / "issuer.json").read_text())
    with Session(engine) as session, session.begin():
        return create_issuer(session, profil), create_issuer(session, profil)


def _beleg(
    session: Session,
    aussteller: IssuerSnapshot,
    datum: date,
    nummer: str,
    *,
    status: str = "issued",
    original: Invoice | None = None,
    ersetzt: Invoice | None = None,
    auftrag: InvoiceRequest | None = None,
) -> Invoice:
    if original:
        quelle = IssuanceSnapshot.model_validate_json(original.snapshot)
        bezug = OriginalReference(
            number=original.number, issue_date=original.issue_date, reason="Aufgehoben"
        )
        stand = quelle.model_copy(
            update={
                "number": nummer,
                "original": bezug,
                "issue_date": datum,
                "due_date": datum,
                "request": quelle.request.model_copy(update={"attachments": []}),
            }
        )
    else:
        auftrag = auftrag or InvoiceRequest.model_validate_json(
            (EXAMPLES / "invoice.json").read_text()
        )
        vorschau = prepare_preview(auftrag, aussteller, datum)
        stand = IssuanceSnapshot(**dict(vorschau), number=nummer)
    inhalt = b"Synthetisches PDF"
    zeile = Invoice(
        issuer_id=aussteller.issuer_id,
        id=uuid4(),
        issue_date=datum,
        number=nummer,
        reference=stand.request.external_reference,
        original_id=original.id if original else None,
        replaces_id=ersetzt.id if ersetzt else None,
        operation_key=str(uuid4()),
        request_hash=HASH,
        status=status,
        snapshot=stand.model_dump_json().encode(),
        logo=b"Synthetisches Logo",
        pdf=inhalt,
        digest=sha256(inhalt).hexdigest(),
        rules="synthetisch",
        link_active=None if status == "failed" else 1,
    )
    session.add(zeile)
    session.flush()
    return zeile


def test_auswahl_ist_einschliesslich_sortiert_und_ausstellergebunden(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, zweiter = aussteller
    with Session(engine) as session, session.begin():
        _beleg(session, erster, date(2026, 3, 31), "RE-2026-000001")
        _beleg(session, erster, date(2026, 3, 1), "RE-2026-000002")
        _beleg(session, erster, date(2026, 3, 1), "RE-2026-000003")
        _beleg(session, erster, date(2026, 2, 28), "RE-2026-000004")
        _beleg(session, erster, date(2026, 4, 1), "RE-2026-000005")
        _beleg(session, zweiter, date(2026, 3, 1), "RE-2026-000001")
        _beleg(session, erster, date(2026, 3, 2), "RE-2026-000006", status="failed")
    abfragen: list[str] = []

    def erfassen(conn, cursor, statement, parameters, context, executemany) -> None:
        abfragen.append(statement)

    event.listen(engine, "before_cursor_execute", erfassen)
    try:
        auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    finally:
        event.remove(engine, "before_cursor_execute", erfassen)
    assert len(abfragen) == 1
    assert ".pdf" not in abfragen[0].lower()
    assert ".logo" not in abfragen[0].lower()
    assert not auswahl.issues
    assert [eintrag.info.number for eintrag in auswahl.entries] == [
        "RE-2026-000002",
        "RE-2026-000003",
        "RE-2026-000001",
    ]
    assert all(eintrag.customer for eintrag in auswahl.entries)
    assert all(eintrag.totals.tax_rate_percent == 19 for eintrag in auswahl.entries)
    assert all(eintrag.service_start <= eintrag.service_end for eintrag in auswahl.entries)
    assert (
        len(select_entries(engine, zweiter.issuer_id, date(2026, 3, 1), date(2026, 3, 31)).entries)
        == 1
    )
    assert not select_entries(
        engine, erster.issuer_id, date(2025, 1, 1), date(2025, 12, 31)
    ).entries
    with pytest.raises(ValueError):
        select_entries(engine, erster.issuer_id, date(2026, 4, 1), date(2026, 3, 1))


def test_export_prueft_praefix_gegen_gespeicherten_aussteller(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, _ = aussteller
    profil = erster.profile.model_copy(update={"invoice_prefix": "FG-RE"})
    with Session(engine) as session, session.begin():
        eigener = create_issuer(session, profil)
        _beleg(session, eigener, date(2026, 3, 1), "FG-RE-2026-000001")
        fremd = _beleg(session, eigener, date(2026, 3, 2), "ANDER-2026-000002")
        _beleg(session, eigener, date(2026, 3, 3), "FG-RE-2026-000003", original=fremd)
    auswahl = select_entries(engine, eigener.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert [eintrag.info.number for eintrag in auswahl.entries] == ["FG-RE-2026-000001"]
    assert [problem.number for problem in auswahl.issues] == [
        "ANDER-2026-000002",
        "FG-RE-2026-000003",
    ]
    assert "Rechnungspräfix" in auswahl.issues[0].reason
    assert "Originalbelegs" in auswahl.issues[1].reason


def test_storno_und_neuausstellung_behalten_betraege_und_uebergreifende_bezuege(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, _ = aussteller
    with Session(engine) as session, session.begin():
        original = _beleg(session, erster, date(2026, 3, 15), "RE-2026-000001")
        storno = _beleg(session, erster, date(2026, 4, 1), "RE-2026-000002", original=original)
        neu = _beleg(session, erster, date(2026, 4, 2), "RE-2026-000003", ersetzt=original)
        ids = original.id, storno.id, neu.id
    maerz = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    april = select_entries(engine, erster.issuer_id, date(2026, 4, 1), date(2026, 4, 30))
    assert not maerz.issues and not april.issues
    assert maerz.entries[0].info.id == ids[0]
    rechnung, (storno_eintrag, neu_eintrag) = maerz.entries[0], april.entries
    assert (storno_eintrag.info.id, neu_eintrag.info.id) == ids[1:]
    assert storno_eintrag.related_number == neu_eintrag.related_number == rechnung.info.number
    assert storno_eintrag.info.net_cents == -rechnung.info.net_cents
    assert storno_eintrag.info.tax_cents == -rechnung.info.tax_cents
    assert storno_eintrag.info.gross_cents == -rechnung.info.gross_cents
    assert neu_eintrag.info.gross_cents == rechnung.info.gross_cents
    assert rechnung.related_number is None


@pytest.mark.parametrize(
    ("rules", "period", "default", "expected"),
    [
        ("Factur-X 1.09.2 EN16931", "2020-07-01", None, "16"),
        ("classic / tax de-1", "2020-07-01", None, "16"),
        ("classic / tax de-2", "2020-07-01", "reduced", "5"),
        ("classic / tax de-2", "2021-01-01", "reduced", "7"),
        ("classic / tax de-3", "2020-07-01", "reduced", "7"),
    ],
)
def test_archivpruefung_verwendet_die_regeln_des_originals(
    engine, aussteller, rules, period, default, expected
):
    issuer, _ = aussteller
    issuer = issuer.model_copy(
        update={"profile": issuer.profile.model_copy(update={"default_tax_rate": default})}
    )
    data = InvoiceRequest.model_validate_json((EXAMPLES / "invoice.json").read_text())
    line = data.lines[0]
    request = data.model_copy(
        update={
            "service_period": ServicePeriod.model_validate({"start": period, "end": period}),
            "lines": [line, line.model_copy(update={"tax_rate": "8.25"})],
        }
    )
    fixed = request.model_copy(
        update={"lines": [line.model_copy(update={"tax_rate": expected}), request.lines[1]]}
    )
    with Session(engine) as session, session.begin():
        row = _beleg(session, issuer, date(2026, 3, 1), "RE-2026-000001", auftrag=request)
        row.rules = rules
        saved = IssuanceSnapshot.model_validate_json(row.snapshot)
        row.snapshot = (
            saved.model_copy(update={"totals": calculate(fixed, issuer.profile)})
            .model_dump_json()
            .encode()
        )
        credit = _beleg(session, issuer, date(2026, 3, 2), "RE-2026-000002", original=row)
        credit.rules = "classic / tax de-3"
    result = select_entries(engine, issuer.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert not result.issues
    original, reversal = result.entries
    assert original.totals.rates == (expected, "8.25")
    assert reversal.info.tax_cents == -original.info.tax_cents


def test_steuer_und_positionen_werden_aus_dem_belegstand_berechnet(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, _ = aussteller
    auftrag = InvoiceRequest.model_validate_json((EXAMPLES / "invoice.json").read_text())
    position = auftrag.lines[0]
    auftrag = auftrag.model_copy(
        update={
            "lines": [
                position.model_copy(update={"quantity": "1", "unit_net_cents": 100}),
                position.model_copy(update={"quantity": "1", "unit_net_cents": 200}),
            ]
        }
    )
    alt = auftrag.model_copy(
        update={"lines": [line.model_copy(update={"tax_rate": "16"}) for line in auftrag.lines]}
    )
    with Session(engine) as session, session.begin():
        _beleg(session, erster, date(2026, 3, 1), "RE-2026-000001", auftrag=alt)
        _beleg(session, erster, date(2026, 3, 2), "RE-2026-000002", auftrag=auftrag)
        steuer = _beleg(session, erster, date(2026, 3, 3), "RE-2026-000003", auftrag=alt)
        stand = IssuanceSnapshot.model_validate_json(steuer.snapshot)
        steuer.snapshot = (
            stand.model_copy(update={"totals": calculate(auftrag, erster.profile)})
            .model_dump_json()
            .encode()
        )
        summen = _beleg(session, erster, date(2026, 3, 4), "RE-2026-000004", auftrag=auftrag)
        stand = IssuanceSnapshot.model_validate_json(summen.snapshot)
        summen.snapshot = (
            stand.model_copy(
                update={"totals": stand.totals.model_copy(update={"line_net_cents": (200, 100)})}
            )
            .model_dump_json()
            .encode()
        )
        grenze = _beleg(session, erster, date(2026, 3, 5), "RE-2026-000005", auftrag=auftrag)
        stand = IssuanceSnapshot.model_validate_json(grenze.snapshot)
        grenze.rules = "classic-1 / tax de-2"
        unklar = ServicePeriod(start=date(2020, 6, 30), end=date(2020, 7, 1))
        grenze.snapshot = (
            stand.model_copy(
                update={"request": stand.request.model_copy(update={"service_period": unklar})}
            )
            .model_dump_json()
            .encode()
        )
        kategorie = _beleg(session, erster, date(2026, 3, 6), "RE-2026-000006", auftrag=auftrag)
        stand = IssuanceSnapshot.model_validate_json(kategorie.snapshot)
        falsche_position = stand.request.lines[0].model_copy(
            update={"tax_category": "small_business"}
        )
        kategorie.snapshot = (
            stand.model_copy(
                update={"request": stand.request.model_copy(update={"lines": [falsche_position]})}
            )
            .model_dump_json()
            .encode()
        )
    auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert [eintrag.totals.tax_rate_percent for eintrag in auswahl.entries] == [16, 19]
    assert [problem.number for problem in auswahl.issues] == [
        "RE-2026-000003",
        "RE-2026-000004",
        "RE-2026-000005",
        "RE-2026-000006",
    ]
    assert all("Beträge" in problem.reason for problem in auswahl.issues)


@pytest.mark.parametrize("fehler", ["halb", "beschreibung", "aussteller", "anlage", "faelligkeit"])
def test_storno_muss_das_vollstaendige_original_umkehren(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot], fehler: str
) -> None:
    erster, _ = aussteller
    with Session(engine) as session, session.begin():
        original = _beleg(session, erster, date(2026, 2, 1), "RE-2026-000001")
        storno = _beleg(session, erster, date(2026, 3, 1), "RE-2026-000002", original=original)
        stand = IssuanceSnapshot.model_validate_json(storno.snapshot)
        if fehler == "halb":
            position = stand.request.lines[0].model_copy(update={"quantity": "16"})
            auftrag = stand.request.model_copy(update={"lines": [position]})
            stand = stand.model_copy(
                update={"request": auftrag, "totals": calculate(auftrag, stand.issuer.profile)}
            )
        elif fehler == "beschreibung":
            position = stand.request.lines[0].model_copy(update={"description": "Andere Leistung"})
            stand = stand.model_copy(
                update={"request": stand.request.model_copy(update={"lines": [position]})}
            )
        elif fehler == "aussteller":
            stand = stand.model_copy(
                update={"issuer": stand.issuer.model_copy(update={"version": 2})}
            )
        elif fehler == "anlage":
            anlage = Attachment(id="beleg", filename="Beleg.pdf")
            stand = stand.model_copy(
                update={"request": stand.request.model_copy(update={"attachments": [anlage]})}
            )
        else:
            stand = stand.model_copy(update={"due_date": date(2026, 3, 15)})
        storno.snapshot = stand.model_dump_json().encode()
    auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert not auswahl.entries
    assert len(auswahl.issues) == 1
    assert "Storno" in auswahl.issues[0].reason
    assert [beleg.number for beleg in auswahl.invalid_originals] == ["RE-2026-000002"]


@pytest.mark.parametrize("fehler", ["json", "nummer", "aussteller", "steuer", "referenz"])
def test_original_ausserhalb_des_zeitraums_wird_geprueft(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot], fehler: str
) -> None:
    erster, zweiter = aussteller
    with Session(engine) as session, session.begin():
        original = _beleg(session, erster, date(2026, 2, 1), "RE-2026-000001")
        _beleg(session, erster, date(2026, 3, 1), "RE-2026-000002", original=original)
        stand = IssuanceSnapshot.model_validate_json(original.snapshot)
        if fehler == "json":
            original.snapshot = b"{"
        else:
            if fehler == "nummer":
                stand = stand.model_copy(update={"number": "RE-2026-000099"})
            elif fehler == "aussteller":
                stand = stand.model_copy(update={"issuer": zweiter})
            elif fehler == "steuer":
                stand = stand.model_copy(
                    update={"totals": stand.totals.model_copy(update={"tax_rate_percent": 16})}
                )
            else:
                original.reference = "Falsch"
            original.snapshot = stand.model_dump_json().encode()
    auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert not auswahl.entries
    assert len(auswahl.issues) == 1
    assert "Originalbeleg" in auswahl.issues[0].reason


def test_neuausstellung_darf_andere_betraege_haben_und_storno_ohne_anlagen(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, _ = aussteller
    auftrag = InvoiceRequest.model_validate_json((EXAMPLES / "invoice.json").read_text())
    auftrag = auftrag.model_copy(
        update={"attachments": [Attachment(id="beleg", filename="Beleg.pdf")]}
    )
    position = auftrag.lines[0].model_copy(update={"quantity": "10"})
    neuer_auftrag = auftrag.model_copy(update={"lines": [position]})
    with Session(engine) as session, session.begin():
        original = _beleg(session, erster, date(2026, 2, 1), "RE-2026-000001", auftrag=auftrag)
        _beleg(session, erster, date(2026, 3, 1), "RE-2026-000002", original=original)
        _beleg(
            session,
            erster,
            date(2026, 3, 2),
            "RE-2026-000003",
            ersetzt=original,
            auftrag=neuer_auftrag,
        )
    abfragen: list[str] = []

    def erfassen(conn, cursor, statement, parameters, context, executemany) -> None:
        abfragen.append(statement)

    event.listen(engine, "before_cursor_execute", erfassen)
    try:
        auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    finally:
        event.remove(engine, "before_cursor_execute", erfassen)
    assert len(abfragen) == 1
    assert ".pdf" not in abfragen[0].lower() and ".logo" not in abfragen[0].lower()
    assert not auswahl.issues
    storno, neu = auswahl.entries
    assert storno.info.net_cents == -320000
    assert not storno.info.attachments
    assert neu.info.net_cents == 100000
    assert storno.related_number == neu.related_number == "RE-2026-000001"


def test_offene_und_beschaedigte_belege_werden_gemeinsam_gemeldet(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, zweiter = aussteller
    with Session(engine) as session, session.begin():
        _beleg(session, erster, date(2026, 3, 1), "RE-2026-000001", status="archive_pending")
        _beleg(session, erster, date(2026, 3, 2), "RE-2026-000002", status="reserved")
        kaputt = _beleg(session, erster, date(2026, 3, 3), "RE-2026-000003")
        kaputt.snapshot = b"{"
        hash_fehlt = _beleg(session, erster, date(2026, 3, 4), "RE-2026-000004")
        hash_fehlt.digest = None
        fremd = _beleg(session, erster, date(2026, 3, 5), "RE-2026-000005")
        stand = IssuanceSnapshot.model_validate_json(fremd.snapshot)
        fremd.snapshot = (
            stand.model_copy(
                update={"issuer": stand.issuer.model_copy(update={"issuer_id": zweiter.issuer_id})}
            )
            .model_dump_json()
            .encode()
        )
        abweichend = _beleg(session, erster, date(2026, 3, 6), "RE-2026-000006")
        abweichend.issue_date = date(2026, 3, 7)
        ungueltig = _beleg(session, erster, date(2026, 3, 8), "RE-2026-000007")
        ungueltig.number = "falsch"
        _beleg(session, erster, date(2026, 3, 9), "RE-2026-000008", status="failed")
    auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert not auswahl.entries
    assert len(auswahl.issues) == 7
    assert [problem.reason for problem in auswahl.issues[:2]] == [
        "Die Archivierung läuft noch.",
        "Die Ausstellung ist noch nicht abgeschlossen.",
    ]
    assert all(problem.number and problem.reason for problem in auswahl.issues)
    assert [beleg.number for beleg in auswahl.invalid_originals] == [
        "RE-2026-000003",
        "RE-2026-000005",
        "RE-2026-000006",
        "falsch",
    ]


def test_verworfene_originale_bleiben_einzeln_pruefbar_und_ausstellergebunden(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, zweiter = aussteller
    with Session(engine) as session, session.begin():
        _beleg(session, erster, date(2026, 3, 1), "RE-2026-000001")
        kaputt = _beleg(session, erster, date(2026, 3, 2), "RE-2026-000002")
        kaputt.snapshot = b"{"
        nummer = _beleg(session, erster, date(2026, 3, 3), "RE-2026-000003")
        nummer.number = ""
        referenz = _beleg(session, erster, date(2026, 3, 4), "RE-2026-000004")
        referenz.reference = "Abweichend"
        fremder_stand = _beleg(session, erster, date(2026, 3, 5), "RE-2026-000005")
        stand = IssuanceSnapshot.model_validate_json(fremder_stand.snapshot)
        fremder_stand.snapshot = (
            stand.model_copy(
                update={"issuer": stand.issuer.model_copy(update={"issuer_id": zweiter.issuer_id})}
            )
            .model_dump_json()
            .encode()
        )
        ohne_hash = _beleg(session, erster, date(2026, 3, 6), "RE-2026-000006")
        ohne_hash.digest = None
        falscher_hash = _beleg(session, erster, date(2026, 3, 7), "RE-2026-000007")
        falscher_hash.digest = "falsch"
        _beleg(session, erster, date(2026, 3, 8), "RE-2026-000008", status="reserved")
        _beleg(session, erster, date(2026, 3, 9), "RE-2026-000009", status="archive_pending")
        _beleg(session, erster, date(2026, 3, 10), "RE-2026-000010", status="failed")
        fremder_beleg = _beleg(session, zweiter, date(2026, 3, 2), "RE-2026-000002")
        fremder_beleg.snapshot = b"{"
        erwartete_ids = [kaputt.id, nummer.id, referenz.id, fremder_stand.id]

    abfragen: list[str] = []

    def erfassen(conn, cursor, statement, parameters, context, executemany) -> None:
        abfragen.append(statement)

    event.listen(engine, "before_cursor_execute", erfassen)
    try:
        auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    finally:
        event.remove(engine, "before_cursor_execute", erfassen)
    assert len(abfragen) == 1
    assert len(auswahl.entries) == 1
    assert len(auswahl.issues) == 8
    assert [beleg.id for beleg in auswahl.invalid_originals] == erwartete_ids
    assert [beleg.number for beleg in auswahl.invalid_originals] == [
        problem.number for problem in auswahl.issues[:4]
    ]
    assert auswahl.invalid_originals[1].number.startswith("Unbekannt (Beleg ")
    assert [beleg.issue_date for beleg in auswahl.invalid_originals] == [
        date(2026, 3, tag) for tag in (2, 3, 4, 5)
    ]
    assert all(
        beleg.sha256 == sha256(b"Synthetisches PDF").hexdigest()
        for beleg in auswahl.invalid_originals
    )


def test_beschaedigte_belegstaende_behalten_belegart_und_ausstellergrenze(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, zweiter = aussteller
    with Session(engine) as session, session.begin():
        original = _beleg(session, erster, date(2026, 2, 1), "RE-2026-000001")
        rechnung = _beleg(session, erster, date(2026, 3, 1), "RE-2026-000002")
        storno = _beleg(session, erster, date(2026, 3, 2), "RE-2026-000003", original=original)
        neu = _beleg(session, erster, date(2026, 3, 3), "RE-2026-000004", ersetzt=original)
        fremdes_original = _beleg(session, zweiter, date(2026, 2, 1), "RE-2026-000001")
        fremdes_storno = _beleg(
            session, zweiter, date(2026, 3, 2), "RE-2026-000003", original=fremdes_original
        )
        for beleg in (rechnung, storno, neu, fremdes_storno):
            beleg.snapshot = b"{"
        eigene_bezuege = [(rechnung.id, None), (storno.id, original.id), (neu.id, None)]
        fremder_bezug = (fremdes_storno.id, fremdes_original.id)

    for aussteller_id, erwartet in (
        (erster.issuer_id, eigene_bezuege),
        (zweiter.issuer_id, [fremder_bezug]),
    ):
        auswahl = select_entries(engine, aussteller_id, date(2026, 3, 1), date(2026, 3, 31))
        assert not auswahl.entries
        assert len(auswahl.issues) == len(erwartet)
        assert [(beleg.id, beleg.original_id) for beleg in auswahl.invalid_originals] == erwartet


def test_verlauf_ist_pseudonym_paginierbar_und_ausstellergebunden(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, zweiter = aussteller
    zeit = datetime(2026, 3, 31, 14, 30, tzinfo=timezone(timedelta(hours=2)))
    for issuer_id, checksum in (
        (erster.issuer_id, HASH),
        (zweiter.issuer_id, HASH),
        (erster.issuer_id, None),
        (erster.issuer_id, HASH),
    ):
        record_export(
            engine,
            issuer_id,
            created_at=zeit,
            actor="api:beispiel",
            period="2026-03",
            include_xml=True,
            count=2,
            sha256=checksum,
        )
    seite = history(engine, erster.issuer_id, limit=2)
    assert [item.result for item in seite.items] == ["created", "failed"]
    assert seite.items[0].created_at == zeit
    assert seite.items[1].sha256 is None
    assert seite.next_cursor is not None
    rest = history(engine, erster.issuer_id, cursor=seite.next_cursor, limit=2)
    assert len(rest.items) == 1 and rest.next_cursor is None
    assert len(history(engine, zweiter.issuer_id).items) == 1
    assert not history(engine, uuid4()).items
    with Session(engine) as session:
        assert len(session.scalars(select(ExportRecord)).all()) == 4
    with pytest.raises(ValueError):
        history(engine, erster.issuer_id, limit=0)


@pytest.mark.parametrize(
    ("zeit", "akteur", "zeitraum", "anzahl", "pruefsumme"),
    [
        (datetime(2026, 3, 1, tzinfo=UTC).replace(tzinfo=None), "api", "2026", 0, None),
        (datetime(2026, 3, 1, tzinfo=UTC), "", "2026", 0, None),
        (datetime(2026, 3, 1, tzinfo=UTC), "a" * 81, "2026", 0, None),
        (datetime(2026, 3, 1, tzinfo=UTC), "api", "2026-13", 0, None),
        (datetime(2026, 3, 1, tzinfo=UTC), "api", "2026", -1, None),
        (datetime(2026, 3, 1, tzinfo=UTC), "api", "2026", 0, "falsch"),
    ],
)
def test_ungueltiger_verlauf_wird_nicht_gespeichert(
    engine: Engine,
    aussteller: tuple[IssuerSnapshot, IssuerSnapshot],
    zeit: datetime,
    akteur: str,
    zeitraum: str,
    anzahl: int,
    pruefsumme: str | None,
) -> None:
    issuer_id: UUID = aussteller[0].issuer_id
    with pytest.raises(ValueError):
        record_export(
            engine,
            issuer_id,
            created_at=zeit,
            actor=akteur,
            period=zeitraum,
            include_xml=False,
            count=anzahl,
            sha256=pruefsumme,
        )
    assert not history(engine, issuer_id).items


def test_widerspruechliche_belegstaende_und_bezuege_werden_abgewiesen(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, _ = aussteller
    with Session(engine) as session, session.begin():
        original = _beleg(session, erster, date(2026, 2, 1), "RE-2026-000001")
        offen = _beleg(
            session, erster, date(2026, 2, 2), "RE-2026-000002", status="archive_pending"
        )
        nummer = _beleg(session, erster, date(2026, 3, 1), "RE-2026-000003")
        stand = IssuanceSnapshot.model_validate_json(nummer.snapshot)
        nummer.snapshot = (
            stand.model_copy(update={"number": "RE-2026-000099"}).model_dump_json().encode()
        )
        referenz = _beleg(session, erster, date(2026, 3, 2), "RE-2026-000004")
        referenz.reference = "Abweichend"
        betrag = _beleg(session, erster, date(2026, 3, 3), "RE-2026-000005")
        stand = IssuanceSnapshot.model_validate_json(betrag.snapshot)
        betrag.snapshot = (
            stand.model_copy(update={"totals": stand.totals.model_copy(update={"gross_cents": 1})})
            .model_dump_json()
            .encode()
        )
        ohne_bezug = _beleg(session, erster, date(2026, 3, 4), "RE-2026-000006", original=original)
        stand = IssuanceSnapshot.model_validate_json(ohne_bezug.snapshot)
        ohne_bezug.snapshot = stand.model_copy(update={"original": None}).model_dump_json().encode()
        offen_bezogen = _beleg(session, erster, date(2026, 3, 5), "RE-2026-000007", original=offen)
        stand = IssuanceSnapshot.model_validate_json(offen_bezogen.snapshot)
        assert stand.original is not None
        falsch = stand.original.model_copy(update={"number": "RE-2026-000098"})
        offen_bezogen.snapshot = (
            stand.model_copy(update={"original": falsch}).model_dump_json().encode()
        )
        beide = _beleg(session, erster, date(2026, 3, 6), "RE-2026-000008")
        # A conflicting link is invalid even when each referenced invoice exists.
        beide.original_id = beide.id
        beide.replaces_id = beide.id
        frei = _beleg(session, erster, date(2026, 3, 7), "RE-2026-000009")
        stand = IssuanceSnapshot.model_validate_json(frei.snapshot)
        bezug = OriginalReference(
            number=original.number, issue_date=original.issue_date, reason="Aufgehoben"
        )
        frei.snapshot = stand.model_copy(update={"original": bezug}).model_dump_json().encode()
        ersatz = _beleg(session, erster, date(2026, 3, 8), "RE-2026-000010", ersetzt=original)
        stand = IssuanceSnapshot.model_validate_json(ersatz.snapshot)
        ersatz.snapshot = stand.model_copy(update={"original": bezug}).model_dump_json().encode()
    auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert not auswahl.entries
    assert len(auswahl.issues) == 8
    assert "Beträge" in auswahl.issues[2].reason
    assert "Originalbeleg" in auswahl.issues[4].reason
    assert "widersprüchliche Bezüge" in auswahl.issues[5].reason
    assert "Ersetzungsbezug" in auswahl.issues[7].reason


def test_beschaedigter_verlauf_wird_nicht_als_erfolg_ausgegeben(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    issuer_id = aussteller[0].issuer_id
    record_export(
        engine,
        issuer_id,
        created_at=datetime(2026, 3, 1, tzinfo=UTC),
        actor="api",
        period="2026",
        include_xml=False,
        count=0,
        sha256=None,
    )
    with engine.begin() as connection:
        connection.execute(update(ExportRecord).values(result="unknown"))
    with pytest.raises(ValueError, match="Invalid stored export result"):
        history(engine, issuer_id)


def test_falscher_originalbezug_wird_gemeldet(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    erster, _ = aussteller
    with Session(engine) as session, session.begin():
        original = _beleg(session, erster, date(2026, 2, 1), "RE-2026-000001")
        storno = _beleg(session, erster, date(2026, 3, 1), "RE-2026-000002", original=original)
        stand = IssuanceSnapshot.model_validate_json(storno.snapshot)
        assert stand.original is not None
        falsch = stand.original.model_copy(update={"issue_date": date(2026, 2, 2)})
        storno.snapshot = stand.model_copy(update={"original": falsch}).model_dump_json().encode()
    auswahl = select_entries(engine, erster.issuer_id, date(2026, 3, 1), date(2026, 3, 31))
    assert not auswahl.entries
    assert len(auswahl.issues) == 1
    assert "Originalbezug" in auswahl.issues[0].reason


def test_gleichzeitige_versuche_bleiben_eigenstaendig(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    erster, zweiter = aussteller
    barrier = Barrier(8, timeout=15)

    def schreiben(index: int) -> None:
        barrier.wait()
        record_export(
            engine,
            erster.issuer_id if index % 2 else zweiter.issuer_id,
            created_at=datetime(2026, 3, 1, tzinfo=UTC),
            actor="api",
            period="2026-03",
            include_xml=False,
            count=index,
            sha256=HASH if index % 2 else None,
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(schreiben, range(8)))
    assert sorted(item.count for item in history(engine, erster.issuer_id).items) == [1, 3, 5, 7]
    assert sorted(item.count for item in history(engine, zweiter.issuer_id).items) == [0, 2, 4, 6]


def test_fehlgeschlagener_schreibzugriff_hinterlaesst_keinen_verlauf(
    engine: Engine, aussteller: tuple[IssuerSnapshot, IssuerSnapshot]
) -> None:
    issuer_id = aussteller[0].issuer_id

    def abbrechen(conn, cursor, statement, parameters, context, executemany) -> None:
        if statement.lower().startswith("insert into accounting_exports"):
            raise RuntimeError("Simulierter Abbruch")

    event.listen(engine, "after_cursor_execute", abbrechen)
    try:
        with pytest.raises(RuntimeError, match="Simulierter Abbruch"):
            record_export(
                engine,
                issuer_id,
                created_at=datetime(2026, 3, 1, tzinfo=UTC),
                actor="api",
                period="2026",
                include_xml=False,
                count=0,
                sha256=None,
            )
    finally:
        event.remove(engine, "after_cursor_execute", abbrechen)
    assert not history(engine, issuer_id).items
