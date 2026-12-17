"""Calculate invoice amounts from validated quantities and issuer tax settings."""

from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from typing import Literal

from invoices.contracts import CalculatedInvoice, InvoiceRequest, Issuer


def calculate(request: InvoiceRequest, issuer: Issuer) -> CalculatedInvoice:
    """Round line amounts and then tax once per supported issuer tax group."""
    if issuer.tax_category == "standard":
        rate: Literal[0, 19] = 19
    elif issuer.tax_category == "small_business":
        rate = 0
    else:
        raise ValueError("Unsupported issuer tax category")

    line_amounts: list[int] = []
    # The validated quantity, price and line-count limits fit comfortably in 40 digits.
    # An explicit context keeps callers' decimal settings from changing invoice amounts.
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        for line in request.lines:
            if line.tax_category != issuer.tax_category:
                raise ValueError("Line tax category does not match issuer tax category")
            amount = (Decimal(line.quantity) * line.unit_net_cents).quantize(Decimal(1))
            if amount <= 0:
                raise ValueError("Rounded line net amount must be positive")
            line_amounts.append(int(amount))

        net = sum(line_amounts)
        tax = int((Decimal(net) * rate / 100).quantize(Decimal(1)))

    return CalculatedInvoice(
        line_net_cents=tuple(line_amounts),
        net_cents=net,
        tax_cents=tax,
        gross_cents=net + tax,
        tax_rate_percent=rate,
    )
