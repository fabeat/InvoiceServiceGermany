"""Prüft die Duplizieren-Auswahl und die Übergabe an den Rechnungseditor."""

import json
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from invoices.ui import money

TEMPLATES = Path(__file__).resolve().parents[2] / "src/invoices/ui/templates"


def environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES), autoescape=True, undefined=StrictUndefined
    )
    env.filters.update(money=money, datum=str, state=str, mail_time=str)
    return env


def detail(status: str, original: bool, cancelled: bool, can_issue: bool) -> str:
    invoice = SimpleNamespace(
        id="beispiel-id",
        number="RE-1",
        status=status,
        issue_date="2026-12-01",
        original_id="original-id" if original else None,
        cancellation_id="storno-id" if cancelled else None,
        replaces_invoice_id=None,
        reference=None,
        error=None,
        net_cents=100,
        tax_cents=19,
        gross_cents=119,
    )
    snapshot = {
        "request": {
            "customer": {
                "name": "Beispiel",
                "street": "Weg 1",
                "postal_code": "10115",
                "city": "Berlin",
                "contact": None,
            },
            "service_period": {"start": "2026-12-01", "end": "2026-12-01"},
            "lines": [],
            "attachments": [{"id": "a1", "filename": "Anlage.pdf", "description": None}],
        },
        "seller_contact": None,
        "due_date": None,
        "original": None,
        "totals": {"groups": []},
    }
    return (
        environment()
        .get_template("detail.html")
        .render(
            invoice=invoice,
            snapshot=snapshot,
            issuer=SimpleNamespace(name="Beispiel"),
            csrf="test",
            can_manage_issuer=False,
            can_manage_archive=False,
            can_manage_smtp=False,
            can_send_invoice=False,
            can_cancel=True,
            can_issue=can_issue,
            pending_cancellation_id=None,
        )
    )


@pytest.mark.parametrize(
    ("status", "original", "cancelled", "can_issue", "visible"),
    [
        ("issued", False, False, True, True),
        ("issued", False, True, True, True),
        ("issued", True, False, True, False),
        ("issued", False, False, False, False),
        ("archive_pending", False, False, True, False),
    ],
)
def test_duplizieren_steht_nur_fuer_ausgestellte_originale_zur_verfuegung(
    status: str, original: bool, cancelled: bool, can_issue: bool, visible: bool
) -> None:
    page = detail(status, original, cancelled, can_issue)
    assert ('data-open-dialog="copy-dialog"' in page) is visible
    assert ('id="copy-dialog"' in page) is visible
    if visible:
        assert "/ui/new?source_id=beispiel-id&amp;copy_mode=customer" in page
        assert "/ui/new?source_id=beispiel-id&amp;copy_mode=full" in page
        assert "Die vorhandenen Anlagen werden übernommen" in page


class FormData(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.form: dict[str, str | None] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "form" and values.get("id") == "invoice-form":
            self.form = values


def test_quelle_ist_als_daten_escaped_und_kein_gespeicherter_entwurf() -> None:
    source = {
        "number": "RE-<1>",
        "mode": "customer",
        "invoice": {"customer": {"name": "A' & B"}},
        "files": {},
    }
    page = (
        environment()
        .get_template("new.html")
        .render(
            issuer=SimpleNamespace(name="Beispiel", contact=None, founding_mode=False),
            csrf="test",
            can_manage_issuer=False,
            can_manage_archive=False,
            can_manage_smtp=False,
            scope="test",
            default_tax_rate=None,
            casefold={},
            copy_source=source,
            defaults={
                "lines": [{"tax_category": "standard"}],
                "service_period": {"start": "2026-12-01", "end": "2026-12-01"},
                "payment_terms_days": 14,
                "template": {"id": "classic"},
            },
        )
    )
    markup = FormData()
    markup.feed(page)
    assert json.loads(markup.form["data-copy-source"] or "null") == source
    assert json.loads(markup.form["data-draft"] or "null") is None
    assert "inert" in markup.form
    assert 'id="copy-load-error"' in page
    assert 'id="copy-source-notice"' in page
