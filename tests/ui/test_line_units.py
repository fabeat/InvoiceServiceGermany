"""Prüft die Einheiten in Formular und Belegansicht mit synthetischen Daten."""

import json
import shutil
import subprocess
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, IssuerSnapshot
from invoices.documents.units import quantity_unit_label
from invoices.domain.calculation import calculate
from invoices.ui import money

TEMPLATES = Path(__file__).resolve().parents[2] / "src/invoices/ui/templates"


class UnitOptions(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_unit = False
        self.options: list[tuple[str | None, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "select" and values.get("data-line") == "unit":
            self.in_unit = True
        if tag == "option" and self.in_unit:
            self.options.append((values.get("value"), ""))

    def handle_data(self, data: str) -> None:
        if self.in_unit and self.options:
            value, label = self.options[-1]
            self.options[-1] = (value, label + data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self.in_unit = False


def test_formular_bietet_alle_einheiten_und_rabatt_an() -> None:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined
    )
    page = env.get_template("new.html").render(
        issuer={"name": "Beispiel GmbH"},
        csrf="test",
        can_manage_issuer=False,
        can_manage_archive=False,
        can_manage_smtp=False,
        root="/ui",
        scope="test",
        default_tax_rate=None,
        casefold={},
        defaults={
            "lines": [{"tax_category": "standard"}],
            "service_period": {"start": "2026-12-01", "end": "2026-12-01"},
            "payment_terms_days": 14,
            "template": {"id": "classic"},
        },
    )
    markup = UnitOptions()
    markup.feed(page)
    assert markup.options == [
        ("HUR", "Stunden"),
        ("C62", "Stück"),
        ("DAY", "Tage"),
        ("WEE", "Wochen"),
        ("MON", "Monate"),
        ("ANN", "Jahre"),
        ("KMT", "Kilometer"),
        ("MIN", "Minuten"),
        ("LS", "Pauschale"),
    ]
    assert 'data-line="discount_percent"' in page
    assert 'data-line="quantity" required' in page


def test_detailansicht_bezeichnet_einen_tag_und_mehrere_tage(examples: Path) -> None:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    data = json.loads((examples / "invoice.json").read_text())
    original = data["lines"][0]
    quantities = ["1", "1.0", "1.0000", "0.5", "1.01", "2", "10"]
    data["lines"] = [
        {**original, "description": f"Position {index}", "quantity": quantity, "unit": "DAY"}
        for index, quantity in enumerate(quantities)
    ]
    data["lines"].append(
        {**original, "description": "Reisekosten", "quantity": "1.00", "unit": "LS"}
    )
    data["lines"].append(
        {**original, "description": "Reisekosten", "quantity": "2.00", "unit": "LS"}
    )
    data["lines"].extend(
        {**original, "description": "Weitere Leistung", "quantity": "1", "unit": unit}
        for unit in ("WEE", "MON", "ANN", "KMT", "MIN")
    )
    request = InvoiceRequest.model_validate(data)
    totals = calculate(request, profile)
    snapshot = IssuanceSnapshot(
        issuer=IssuerSnapshot(issuer_id=uuid4(), version=1, profile=profile),
        request=request,
        totals=totals,
        issue_date=date(2026, 12, 1),
        due_date=date(2026, 12, 15),
        number="RE-1",
    )
    invoice = SimpleNamespace(
        id=uuid4(),
        number="RE-1",
        status="issued",
        issue_date=snapshot.issue_date,
        original_id=None,
        cancellation_id=None,
        replaces_invoice_id=None,
        reference=None,
        error=None,
        net_cents=totals.net_cents,
        tax_cents=totals.tax_cents,
        gross_cents=totals.gross_cents,
    )
    env = Environment(
        loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined
    )
    env.globals["quantity_unit_label"] = quantity_unit_label
    env.filters.update(
        money=money,
        datum=lambda value: value.isoformat(),
        state=lambda value: value,
        mail_time=lambda value: str(value),
    )
    page = env.get_template("detail.html").render(
        invoice=invoice,
        snapshot=snapshot,
        issuer=profile,
        csrf="test",
        settings_page=None,
        can_issue=False,
        can_cancel=False,
        can_manage_issuer=False,
        can_manage_archive=False,
        can_manage_smtp=False,
        can_send_invoice=False,
        pending_cancellation_id=None,
    )
    assert page.count('data-label="Einheit">Tag</td>') == 3
    assert page.count('data-label="Einheit">Tage</td>') == 4
    assert page.count('data-label="Einheit">Pauschale</td>') == 1
    for label in ("Pauschalen", "Woche", "Monat", "Jahr", "km", "Min."):
        assert f'data-label="Einheit">{label}</td>' in page
    assert 'data-label="Menge">2,00</td>' in page
    assert 'data-label="Rabatt"' not in page


@pytest.mark.parametrize("storno", [False, True])
def test_detailansicht_zeigt_berechneten_rabatt_und_rabattfreie_position(
    examples: Path, storno: bool
) -> None:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    data = json.loads((examples / "invoice.json").read_text())
    original = data["lines"][0]
    data["lines"] = [
        {**original, "quantity": "2", "unit_net_cents": 1000, "discount_percent": "2.50"},
        {**original, "quantity": "1", "unit_net_cents": 1000},
    ]
    request = InvoiceRequest.model_validate(data)
    totals = calculate(request, profile)
    assert totals.line_discount_cents == (50, 0)
    snapshot = IssuanceSnapshot(
        issuer=IssuerSnapshot(issuer_id=uuid4(), version=1, profile=profile),
        request=request,
        totals=totals,
        issue_date=date(2026, 12, 1),
        due_date=date(2026, 12, 15),
        number="RE-1",
    )
    invoice = SimpleNamespace(
        id=uuid4(),
        number="RE-1",
        status="issued",
        issue_date=snapshot.issue_date,
        original_id=uuid4() if storno else None,
        cancellation_id=None,
        replaces_invoice_id=None,
        reference=None,
        error=None,
        net_cents=totals.net_cents,
        tax_cents=totals.tax_cents,
        gross_cents=totals.gross_cents,
    )
    env = Environment(
        loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined
    )
    env.globals["quantity_unit_label"] = quantity_unit_label
    env.filters.update(
        money=money,
        datum=lambda value: value.isoformat(),
        state=lambda value: value,
        mail_time=lambda value: str(value),
    )
    page = env.get_template("detail.html").render(
        invoice=invoice,
        snapshot=snapshot,
        issuer=profile,
        csrf="test",
        settings_page=None,
        can_issue=False,
        can_cancel=False,
        can_manage_issuer=False,
        can_manage_archive=False,
        can_manage_smtp=False,
        can_send_invoice=False,
        pending_cancellation_id=None,
    )
    assert 'data-label="Rabatt">2,50 % (' + money(50 if storno else -50) in page
    assert 'data-label="Rabatt">–</td>' in page
    assert money(-1950 if storno else 1950) in page


def test_einheiten_und_rabatte_im_browsermodul() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js ist für die optionale JavaScript-Prüfung nicht installiert.")
    script = Path(__file__).with_name("line-inputs.test.mjs")
    result = subprocess.run(
        [node, "--test", str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
