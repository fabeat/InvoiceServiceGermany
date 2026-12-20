"""Prüft die Unternehmensverwaltung mit synthetischen Konten."""

import shutil
import subprocess
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from uuid import UUID

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from invoices.platform_contracts import Company

ISSUER_ID = UUID("f0a2da45-12dd-43c5-9182-5f6b8ebd265a")
ROOT = f"/ui/c/{ISSUER_ID}"
SCOPES = ["issuer:create", "issuer:read", "invoice:issue", "archive:manage"]


@dataclass
class Key:
    kind: str
    digest: str
    scopes: list[str]


class AdminMarkup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.forms: dict[str, dict[str, str | None]] = {}
        self.options: dict[str, list[str]] = {}
        self.links: list[str] = []
        self.current_form = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "form":
            self.current_form = values.get("id") or ""
            self.forms[self.current_form] = values
            self.options[self.current_form] = []
        if tag == "input" and values.get("name") == "scopes":
            self.options[self.current_form].append(values.get("value") or "")
        if tag == "a":
            self.links.append(values.get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.current_form = ""


def render(template: str, **context: object) -> tuple[str, AdminMarkup]:
    directory = Path(__file__).resolve().parents[2] / "src/invoices/ui/templates"
    environment = Environment(
        loader=FileSystemLoader(directory), autoescape=True, undefined=StrictUndefined
    )
    page = environment.get_template(template).render(csrf="synthetic", **context)
    markup = AdminMarkup()
    markup.feed(page)
    return page, markup


def test_erste_firma_ohne_auswahl_anlegen() -> None:
    page, markup = render(
        "admin.html",
        is_admin=True,
        platform_name="Testplattform",
        companies=[],
        selected=None,
        keys=[],
        scopes=SCOPES,
    )
    assert "Noch kein Unternehmen vorhanden" in page
    assert '<details class="admin-details" open>' in page
    assert "admin-company-form" in markup.forms
    assert "admin-company-key-form" not in markup.forms
    assert markup.forms["admin-company-form"]["action"] == "/ui/admin/companies"
    assert markup.options["admin-platform-key-form"] == SCOPES
    assert "/ui/admin" in markup.links
    assert 'name="country" value="DE"' in page


def test_firma_und_plattformrechte_sind_getrennt() -> None:
    company = Company(external_id="firma_1", issuer_id=ISSUER_ID, name="Firma <Test>")
    page, markup = render(
        "admin.html",
        is_admin=True,
        ui_root=ROOT,
        platform_name="Testplattform",
        companies=[company],
        selected=company,
        scopes=SCOPES,
        keys=[
            Key("platform", "a" * 64, ["issuer:create"]),
            Key("company", "b" * 64, ["invoice:issue"]),
        ],
    )
    assert "Firma &lt;Test&gt;" in page
    assert f"{ROOT}/admin/keys" == markup.forms["admin-company-key-form"]["action"]
    assert markup.options["admin-company-key-form"] == SCOPES[1:]
    assert f"/ui/c/{ISSUER_ID}/" in markup.links
    assert 'data-revoke-kind="platform"' in page
    assert 'data-revoke-kind="company"' in page
    assert "Unternehmen anlegen" in page
    assert "Rechnungen ausstellen" in page
    assert 'id="admin-key-secret" readonly' in page


def test_normale_navigation_und_administration() -> None:
    context = {
        "issuer": {"name": "Testfirma"},
        "ui_root": ROOT,
        "settings_page": "issuer",
        "can_manage_issuer": True,
        "can_manage_archive": True,
        "can_manage_smtp": False,
    }
    normal, normal_markup = render("base.html", **context)
    admin, admin_markup = render("base.html", is_admin=True, **context)
    assert f"{ROOT}/issuer" in normal_markup.links
    assert f"{ROOT}/archive" in normal_markup.links
    assert f"{ROOT}/admin" not in normal_markup.links
    assert "Unternehmen wechseln" not in normal
    assert f"{ROOT}/admin" in admin_markup.links
    assert "Unternehmen wechseln" in admin


def test_verwaltung_im_browsermodul() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js ist für die optionale JavaScript-Prüfung nicht installiert.")
    script = Path(__file__).with_name("admin.test.mjs")
    result = subprocess.run(
        [node, "--test", str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
