"""Prüft die Darstellung des Rechnungspräfixes mit synthetischen Profilen."""

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from invoices.contracts import Issuer


class PrefixMarkup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.fields: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        identifier = values.get("id")
        if identifier:
            self.fields[identifier] = values


@pytest.mark.parametrize("locked", [False, True])
def test_rechnungspräfix_zeigt_beispiel_und_sperre(examples: Path, locked: bool) -> None:
    profile = Issuer.model_validate(
        json.loads((examples / "issuer.json").read_text()) | {"invoice_prefix": "FG-RE"}
    )
    directory = Path(__file__).resolve().parents[2] / "src/invoices/ui/templates"
    environment = Environment(
        loader=FileSystemLoader(directory), autoescape=True, undefined=StrictUndefined
    )
    page = environment.get_template("issuer.html").render(
        issuer=profile,
        version=1,
        invoice_year=2031,
        invoice_prefix_locked=locked,
        has_logo=False,
        csrf="synthetic",
        settings_page="issuer",
        can_manage_issuer=True,
        can_manage_archive=False,
        can_manage_smtp=False,
    )
    markup = PrefixMarkup()
    markup.feed(page)
    prefix = markup.fields["issuer-prefix"]
    assert prefix["name"] == "invoice_prefix"
    assert prefix["value"] == "FG-RE"
    assert prefix["maxlength"] == "12"
    assert ("readonly" in prefix) is locked
    assert ("hidden" not in markup.fields["issuer-prefix-lock"]) is locked
    assert markup.fields["issuer-prefix-number"]["data-year"] == "2031"
    assert "FG-RE-2031-000001" in page
    assert "Das Rechnungspräfix kann nach Vergabe der ersten Rechnungsnummer" in page

    pattern = re.compile(prefix["pattern"] or "")
    for value in ("A", "RE", "FG-RE", "A1-B2", "A12345678901"):
        assert pattern.fullmatch(value)
    for value in ("", "1A", "re", "Ä", "-RE", "RE-", "R--E", "A123456789012"):
        assert not pattern.fullmatch(value)


@pytest.mark.parametrize(
    "filename", ["invoice-prefix.test.mjs", "draft-files.test.mjs", "invoice-copy.test.mjs"]
)
def test_profil_und_entwuerfe_im_browsermodul(filename: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js ist für die optionale JavaScript-Prüfung nicht installiert.")
    script = Path(__file__).with_name(filename)
    result = subprocess.run(
        [node, "--test", str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
