"""Local document rendering for invoice previews."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import typst

from invoices.contracts import Preview

__all__ = ["DocumentRenderError", "render_preview"]

_CLASSIC_TEMPLATE = Path(__file__).with_name("classic.typ")


class DocumentRenderError(RuntimeError):
    """The local document renderer could not produce a preview."""


def _money(cents: int) -> str:
    euros, remainder = divmod(abs(cents), 100)
    sign = "−" if cents < 0 else ""
    return f"{sign}{euros:,}".replace(",", ".") + f",{remainder:02d} €"


def _date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _breakable(value: str) -> str:
    # Long unbroken labels need discretionary break points inside narrow columns.
    return re.sub(
        r"\S{31,}",
        lambda match: "\u200b".join(
            match.group()[offset : offset + 16] for offset in range(0, len(match.group()), 16)
        ),
        value,
    )


def _payload(preview: Preview) -> dict[str, Any]:
    issuer = preview.issuer.profile
    customer = preview.request.customer
    period = preview.request.service_period
    logo = preview.issuer.logo
    return {
        "issuer": {
            "name": _breakable(issuer.name),
            "street": _breakable(issuer.street),
            "city": f"{issuer.postal_code} {_breakable(issuer.city)}",
            "tax_number": issuer.tax_number,
            "iban": issuer.iban,
        },
        "customer": {
            "name": _breakable(customer.name),
            "street": _breakable(customer.street),
            "city": f"{customer.postal_code} {_breakable(customer.city)}",
        },
        "logo": list(logo) if logo is not None else None,
        "reference": _breakable(preview.request.external_reference)
        if preview.request.external_reference is not None
        else None,
        "issue_date": _date(preview.issue_date),
        "due_date": _date(preview.due_date),
        "period_start": _date(period.start),
        "period_end": _date(period.end),
        "lines": [
            {
                "description": _breakable(line.description),
                "quantity": line.quantity.replace(".", ",")
                + (" Std." if line.unit == "HUR" else " Stk."),
                "unit_price": _money(line.unit_net_cents),
                "net": _money(net),
            }
            for line, net in zip(preview.request.lines, preview.totals.line_net_cents, strict=True)
        ],
        "net": _money(preview.totals.net_cents),
        "tax": _money(preview.totals.tax_cents),
        "gross": _money(preview.totals.gross_cents),
        "tax_rate": preview.totals.tax_rate_percent,
        "small_business": issuer.tax_category == "small_business",
    }


def render_preview(preview: Preview) -> bytes:
    """Render a transient PDF using only the bundled, fixed Typst template."""
    payload = json.dumps(_payload(preview), ensure_ascii=False, separators=(",", ":"))
    try:
        return typst.compile(
            _CLASSIC_TEMPLATE,
            root=_CLASSIC_TEMPLATE.parent,
            sys_inputs={"payload": payload},
            ignore_system_fonts=True,
        )
    except Exception:
        # Typst diagnostics may include document data.
        raise DocumentRenderError("The invoice preview could not be rendered") from None
