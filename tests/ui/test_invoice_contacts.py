"""Prüft Kontaktangaben im Rechnungseditor und in der Belegansicht."""

import json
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


class ContactMarkup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: dict[str, dict[str, str | None]] = {}
        self.labels: dict[str, str] = {}
        self.label_for: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.elements[values["id"] or ""] = values
        if tag == "label":
            self.label_for = values.get("for")
            if self.label_for:
                self.labels[self.label_for] = ""

    def handle_data(self, data: str) -> None:
        if self.label_for:
            self.labels[self.label_for] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "label":
            self.label_for = None


def environment() -> Environment:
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
    return env


def profile_with_contact(examples: Path) -> Issuer:
    data = json.loads((examples / "issuer.json").read_text())
    data["contact"] = {"name": "Rita <Profil>", "email": "rita@example.org", "phone": "+49 30 123"}
    return Issuer.model_validate(data)


def test_editor_zeigt_profilkontakt_und_optionale_felder(examples: Path) -> None:
    page = (
        environment()
        .get_template("new.html")
        .render(
            issuer=profile_with_contact(examples),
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
    )
    markup = ContactMarkup()
    markup.feed(page)
    profile = json.loads(markup.elements["invoice-form"]["data-profile-contact"] or "null")
    assert profile == {"name": "Rita <Profil>", "email": "rita@example.org", "phone": "+49 30 123"}
    assert "Rita &lt;Profil&gt;" in page
    for side in ("customer", "seller"):
        for field in ("name", "email", "phone"):
            assert markup.elements[f"{side}-contact-{field}"]["data-contact"] == f"{side}.{field}"
        assert "data-mailbox" in markup.elements[f"{side}-contact-email"]
    assert "disabled" in markup.elements["seller-contact-email"]
    assert "hidden" in markup.elements["seller-contact-fields"]
    assert markup.labels["line-details"] == "Beschreibung optional"
    assert markup.elements["line-details"]["data-line"] == "details"


@pytest.mark.parametrize(
    ("seller", "expected"),
    [(None, "Rita &lt;Profil&gt;"), ("none", None), ({"phone": "+49 89 456"}, "+49 89 456")],
)
def test_detailansicht_zeigt_aufgeloesten_kontakt(
    examples: Path, seller: str | dict[str, str] | None, expected: str | None
) -> None:
    profile = profile_with_contact(examples)
    data = json.loads((examples / "invoice.json").read_text())
    data["customer"]["contact"] = {"email": "kunde@example.org"}
    if seller is not None:
        data["seller_contact"] = seller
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
    page = (
        environment()
        .get_template("detail.html")
        .render(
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
    )
    assert 'id="customer-contact"' in page and "kunde@example.org" in page
    assert ('id="seller-contact"' in page) == (expected is not None)
    if expected:
        assert expected in page
    if seller is not None:
        assert "Rita &lt;Profil&gt;" not in page
