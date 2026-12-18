"""Prüft die gemeinsame Gestaltungsauswahl mit synthetischen Vorgaben."""

import json
from html.parser import HTMLParser
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined


class DesignMarkup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.design = None
        self.inputs: dict[str, dict[str, str | None]] = {}
        self.buttons: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if "data-design" in values:
            self.design = json.loads(values["data-design"] or "null")
        if tag in {"input", "button"} and values.get("id"):
            identifier = values["id"]
            assert identifier is not None
            (self.inputs if tag == "input" else self.buttons)[identifier] = values


@pytest.mark.parametrize("prefix", ["issuer-template", "template"])
@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        (None, {"id": "classic"}),
        ({"id": "modern", "accent": "teal"}, {"id": "modern", "accent": "teal"}),
        ({"id": "plain", "accent": "#aB12Cd"}, {"id": "plain", "accent": "#aB12Cd"}),
    ],
)
def test_gestaltung_zeigt_vorgabe_und_bietet_zugaengliche_felder(prefix, selected, expected):
    directory = Path(__file__).resolve().parents[2] / "src/invoices/ui/templates"
    environment = Environment(
        loader=FileSystemLoader(directory), autoescape=True, undefined=StrictUndefined
    )
    markup = DesignMarkup()
    page = environment.from_string(
        '{% from "design.html" import design %}{{ design(prefix, selected) }}'
    )
    markup.feed(page.render(prefix=prefix, selected=selected))

    assert markup.design == expected
    radios = [
        markup.inputs[f"{prefix}-{name}"] for name in ("classic", "modern", "minimal", "plain")
    ]
    assert [radio["value"] for radio in radios if "checked" in radio] == [expected["id"]]
    assert markup.inputs[f"{prefix}-color"]["type"] == "color"
    assert markup.inputs[f"{prefix}-accent"]["pattern"] == "#[0-9A-Fa-f]{6}"
    assert "maxlength" not in markup.inputs[f"{prefix}-accent"]
    assert markup.buttons[f"{prefix}-reset"]["type"] == "button"
