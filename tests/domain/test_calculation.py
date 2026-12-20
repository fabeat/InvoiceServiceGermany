"""Tests for invoice amounts and tax grouping."""

from decimal import ROUND_DOWN, Inexact, localcontext
from pathlib import Path

import pytest

from invoices.contracts import CalculatedInvoice, InvoiceRequest, Issuer, ServicePeriod, TaxGroup
from invoices.domain import calculate
from invoices.domain.calculation import TAX_RULE_REVISION, InvalidLines, UnsupportedPeriod

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


@pytest.fixture
def auftrag() -> InvoiceRequest:
    return InvoiceRequest.model_validate_json((EXAMPLES / "invoice.json").read_text())


@pytest.fixture
def aussteller() -> Issuer:
    return Issuer.model_validate_json((EXAMPLES / "issuer.json").read_text())


def test_beispielauftrag(auftrag: InvoiceRequest, aussteller: Issuer) -> None:
    assert calculate(auftrag, aussteller) == CalculatedInvoice(
        line_net_cents=(320000,),
        net_cents=320000,
        tax_cents=60800,
        gross_cents=380800,
        tax_rate_percent=19,
    )


def test_kleinunternehmer(auftrag: InvoiceRequest, aussteller: Issuer) -> None:
    position = auftrag.lines[0].model_copy(update={"tax_category": "small_business"})
    auftrag = auftrag.model_copy(update={"lines": [position]})
    aussteller = aussteller.model_copy(update={"tax_category": "small_business"})
    assert calculate(auftrag, aussteller) == CalculatedInvoice(
        line_net_cents=(320000,),
        net_cents=320000,
        tax_cents=0,
        gross_cents=320000,
        tax_rate_percent=0,
    )


def test_mengen_und_steuer_werden_getrennt_gerundet(
    auftrag: InvoiceRequest, aussteller: Issuer
) -> None:
    position = auftrag.lines[0]
    positionen = [
        position.model_copy(update={"quantity": "0.5", "unit_net_cents": 101}),
        position.model_copy(update={"quantity": "0.5", "unit_net_cents": 5}),
        position.model_copy(update={"quantity": "0.5", "unit_net_cents": 5}),
    ]
    ergebnis = calculate(auftrag.model_copy(update={"lines": positionen}), aussteller)
    assert ergebnis.line_net_cents == (51, 3, 3)
    assert ergebnis.net_cents == 57
    assert ergebnis.tax_cents == 11
    assert ergebnis.gross_cents == 68


def test_steuer_wird_je_gruppe_gerundet(auftrag: InvoiceRequest, aussteller: Issuer) -> None:
    position = auftrag.lines[0].model_copy(update={"quantity": "1", "unit_net_cents": 3})
    ergebnis = calculate(auftrag.model_copy(update={"lines": [position, position]}), aussteller)
    assert ergebnis.net_cents == 6
    assert ergebnis.tax_cents == 1
    assert ergebnis.gross_cents == 7


def test_steuerhaelfte_wird_aufgerundet(auftrag: InvoiceRequest, aussteller: Issuer) -> None:
    position = auftrag.lines[0].model_copy(update={"quantity": "1", "unit_net_cents": 50})
    ergebnis = calculate(auftrag.model_copy(update={"lines": [position]}), aussteller)
    assert ergebnis.tax_cents == 10


@pytest.mark.parametrize(
    ("aussteller_kategorie", "positions_kategorie"),
    [("standard", "small_business"), ("small_business", "standard")],
)
def test_unpassende_steuerkategorie(
    auftrag: InvoiceRequest,
    aussteller: Issuer,
    aussteller_kategorie: str,
    positions_kategorie: str,
) -> None:
    aussteller = aussteller.model_copy(update={"tax_category": aussteller_kategorie})
    position = auftrag.lines[0].model_copy(update={"tax_category": positions_kategorie})
    with pytest.raises(ValueError, match="tax category"):
        calculate(auftrag.model_copy(update={"lines": [position]}), aussteller)


def test_auf_null_gerundete_position_ist_ungueltig(
    auftrag: InvoiceRequest, aussteller: Issuer
) -> None:
    position = auftrag.lines[0].model_copy(update={"quantity": "0.0001", "unit_net_cents": 1})
    with pytest.raises(ValueError, match="positive"):
        calculate(auftrag.model_copy(update={"lines": [position]}), aussteller)


def test_grosse_mengen_sind_exakt_auch_bei_fremdem_dezimalkontext(
    auftrag: InvoiceRequest, aussteller: Issuer
) -> None:
    position = auftrag.lines[0].model_copy(
        update={"quantity": "999999.9999", "unit_net_cents": 999999999}
    )
    with localcontext() as context:
        context.prec = 6
        ergebnis = calculate(auftrag.model_copy(update={"lines": [position] * 100}), aussteller)
    assert ergebnis.line_net_cents == (999999998900000,) * 100
    assert ergebnis.net_cents == 99999999890000000
    assert ergebnis.tax_cents == 18999999979100000
    assert ergebnis.gross_cents == 118999999869100000


@pytest.mark.parametrize(
    ("start", "end", "tax"),
    [
        ("2020-06-30", "2020-06-30", 60800),
        ("2020-07-01", "2020-12-31", 51200),
        ("2021-01-01", "2021-01-31", 60800),
    ],
)
def test_period_rate(auftrag, aussteller, start, end, tax):
    period = ServicePeriod.model_validate({"start": start, "end": end})
    assert (
        calculate(auftrag.model_copy(update={"service_period": period}), aussteller).tax_cents
        == tax
    )


@pytest.mark.parametrize(
    ("start", "end"),
    [("2020-06-30", "2020-07-02"), ("2020-12-31", "2021-01-01"), ("2000-01-01", "2000-01-31")],
)
def test_unresolved_tax_period(auftrag, aussteller, start, end):
    period = ServicePeriod.model_validate({"start": start, "end": end})
    with pytest.raises(ValueError):
        calculate(auftrag.model_copy(update={"service_period": period}), aussteller)


@pytest.mark.parametrize(
    ("start", "end", "standard", "reduced"),
    [
        ("2007-01-01", "2007-01-01", 19, 7),
        ("2020-06-30", "2020-06-30", 19, 7),
        ("2020-07-01", "2020-12-31", 16, 5),
        ("2020-12-31", "2020-12-31", 16, 5),
        ("2021-01-01", "2021-01-01", 19, 7),
    ],
)
def test_automatische_saetze_folgen_dem_leistungszeitraum(
    auftrag, aussteller, start, end, standard, reduced
):
    periode = ServicePeriod.model_validate({"start": start, "end": end})
    for name, erwartet in (("standard", standard), ("reduced", reduced)):
        position = auftrag.lines[0].model_copy(update={"tax_rate": name})
        ergebnis = calculate(
            auftrag.model_copy(update={"service_period": periode, "lines": [position]}), aussteller
        )
        assert ergebnis.tax_rate_percent == erwartet
        assert ergebnis.tax_cents == 320000 * erwartet // 100
        assert ergebnis.rates == (str(erwartet),)
        assert ergebnis.groups == (
            TaxGroup(rate_percent=str(erwartet), net_cents=320000, tax_cents=ergebnis.tax_cents),
        )


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2006-12-31", "2007-01-01"),
        ("2020-06-30", "2020-07-01"),
        ("2020-12-31", "2021-01-01"),
    ],
)
def test_automatische_saetze_lassen_zeitraumgrenzen_nicht_zu(auftrag, aussteller, start, end):
    periode = ServicePeriod.model_validate({"start": start, "end": end})
    position = auftrag.lines[0].model_copy(update={"tax_rate": "reduced"})
    with pytest.raises(UnsupportedPeriod):
        calculate(
            auftrag.model_copy(update={"service_period": periode, "lines": [position]}), aussteller
        )


def test_fester_satz_benoetigt_keine_automatische_zeitraumwahl(auftrag, aussteller):
    periode = ServicePeriod.model_validate({"start": "2020-06-30", "end": "2020-07-01"})
    position = auftrag.lines[0].model_copy(update={"tax_rate": "8.25"})
    ergebnis = calculate(
        auftrag.model_copy(update={"service_period": periode, "lines": [position]}), aussteller
    )
    assert ergebnis.tax_rate_percent == "8.25"
    assert ergebnis.tax_cents == 26400


def test_positionssatz_hat_vorrang_vor_profil_und_standard(auftrag, aussteller):
    aussteller = aussteller.model_copy(update={"default_tax_rate": "reduced"})
    position = auftrag.lines[0]
    positionen = [
        position,
        position.model_copy(update={"tax_rate": "7.8"}),
        position.model_copy(update={"tax_rate": "standard"}),
    ]
    ergebnis = calculate(auftrag.model_copy(update={"lines": positionen}), aussteller)
    assert ergebnis.rates == ("7", "7.8", "19")
    assert ergebnis.tax_rate_percent is None
    assert ergebnis.tax_groups == (
        TaxGroup(rate_percent="7", net_cents=320000, tax_cents=22400),
        TaxGroup(rate_percent="7.8", net_cents=320000, tax_cents=24960),
        TaxGroup(rate_percent="19", net_cents=320000, tax_cents=60800),
    )
    assert ergebnis.tax_cents == 108160
    assert ergebnis.gross_cents == 1068160


def test_steuergruppen_fassen_gleiche_saetze_in_erster_reihenfolge_zusammen(auftrag, aussteller):
    position = auftrag.lines[0].model_copy(update={"quantity": "1", "unit_net_cents": 10})
    positionen = [
        position.model_copy(update={"tax_rate": "5.50"}),
        position.model_copy(update={"tax_rate": "7.8"}),
        position.model_copy(update={"tax_rate": "5.5"}),
        position.model_copy(update={"tax_rate": "7.80"}),
    ]
    ergebnis = calculate(auftrag.model_copy(update={"lines": positionen}), aussteller)
    assert ergebnis.line_net_cents == (10, 10, 10, 10)
    assert ergebnis.line_tax_rates == ("5.5", "7.8", "5.5", "7.8")
    assert ergebnis.groups == (
        TaxGroup(rate_percent="5.5", net_cents=20, tax_cents=1),
        TaxGroup(rate_percent="7.8", net_cents=20, tax_cents=2),
    )
    assert ergebnis.tax_cents == 3
    assert ergebnis.gross_cents == 43


@pytest.mark.parametrize(
    ("satz", "erwartet"), [("19.00", 19), ("7.80", "7.8"), ("0.01", "0.01"), ("100.00", 100)]
)
def test_einheitlicher_satz_behaelt_das_alte_summenformat(auftrag, aussteller, satz, erwartet):
    position = auftrag.lines[0].model_copy(update={"tax_rate": satz})
    ergebnis = calculate(auftrag.model_copy(update={"lines": [position]}), aussteller)
    assert ergebnis.tax_rate_percent == erwartet
    assert type(ergebnis.tax_rate_percent) is type(erwartet)
    assert ergebnis.line_tax_rates is None
    assert ergebnis.tax_groups is None
    assert "line_tax_rates" not in ergebnis.model_dump()
    assert "tax_groups" not in ergebnis.model_dump()


def test_kleinunternehmer_duerfen_keinen_positionssatz_setzen(auftrag, aussteller):
    aussteller = aussteller.model_copy(update={"tax_category": "small_business"})
    position = auftrag.lines[0].model_copy(
        update={"tax_category": "small_business", "tax_rate": "5.5"}
    )
    with pytest.raises(InvalidLines) as fehler:
        calculate(auftrag.model_copy(update={"lines": [position]}), aussteller)
    assert fehler.value.line_index == 0
    assert fehler.value.field == "tax_rate"


@pytest.mark.parametrize("satz", ["unknown", "0", "0.00", "100.01", "7.801", "NaN", "1e2"])
def test_unbekannte_saetze_werden_zurueckgewiesen(auftrag, aussteller, satz):
    position = auftrag.lines[0].model_copy(update={"tax_rate": satz})
    with pytest.raises(InvalidLines) as fehler:
        calculate(auftrag.model_copy(update={"lines": [position]}), aussteller)
    assert fehler.value.line_index == 0
    assert fehler.value.field == "tax_rate"


def test_gruppenrundung_ist_unabhaengig_vom_dezimalkontext(auftrag, aussteller):
    position = auftrag.lines[0].model_copy(update={"quantity": "0.5", "unit_net_cents": 21})
    positionen = [
        position.model_copy(update={"tax_rate": "5.5"}),
        position.model_copy(update={"tax_rate": "7.8"}),
        position.model_copy(update={"tax_rate": "5.50"}),
    ]
    with localcontext() as kontext:
        kontext.prec = 2
        kontext.rounding = ROUND_DOWN
        kontext.traps[Inexact] = True
        ergebnis = calculate(auftrag.model_copy(update={"lines": positionen}), aussteller)
    assert ergebnis.line_net_cents == (11, 11, 11)
    assert ergebnis.groups == (
        TaxGroup(rate_percent="5.5", net_cents=22, tax_cents=1),
        TaxGroup(rate_percent="7.8", net_cents=11, tax_cents=1),
    )
    assert ergebnis.tax_cents == 2
    assert TAX_RULE_REVISION == "de-2"


@pytest.mark.parametrize(
    ("aenderung", "meldung"),
    [
        ({"tax_category": "unknown"}, "Unsupported issuer"),
        ({"tax_category": "small_business", "default_tax_rate": "7"}, "Small businesses"),
    ],
)
def test_ungueltiges_ausstellerprofil_wird_zurueckgewiesen(auftrag, aussteller, aenderung, meldung):
    with pytest.raises(InvalidLines, match=meldung):
        calculate(auftrag, aussteller.model_copy(update=aenderung))


def test_leere_rechnung_wird_zurueckgewiesen(auftrag, aussteller):
    with pytest.raises(InvalidLines, match="At least one"):
        calculate(auftrag.model_copy(update={"lines": []}), aussteller)


@pytest.mark.parametrize("satz", ["standard", "reduced", "19"])
def test_kleinunternehmer_duerfen_keine_steuerangabe_setzen(auftrag, aussteller, satz):
    aussteller = aussteller.model_copy(update={"tax_category": "small_business"})
    position = auftrag.lines[0].model_copy(
        update={"tax_category": "small_business", "tax_rate": satz}
    )
    with pytest.raises(InvalidLines) as fehler:
        calculate(auftrag.model_copy(update={"lines": [position]}), aussteller)
    assert fehler.value.line_index == 0
    assert fehler.value.field == "tax_rate"
