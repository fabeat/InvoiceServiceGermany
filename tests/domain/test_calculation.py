"""Tests for invoice amounts and tax grouping."""

from decimal import localcontext
from pathlib import Path

import pytest

from invoices.contracts import CalculatedInvoice, InvoiceRequest, Issuer
from invoices.domain import calculate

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
    from invoices.contracts import ServicePeriod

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
    from invoices.contracts import ServicePeriod

    period = ServicePeriod.model_validate({"start": start, "end": end})
    with pytest.raises(ValueError):
        calculate(auftrag.model_copy(update={"service_period": period}), aussteller)
