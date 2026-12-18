from datetime import date
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from typing import Literal

from invoices.contracts import CalculatedInvoice, InvoiceRequest, Issuer

# Bump when tax rates or rounding rules change materially.
TAX_RULE_REVISION = "de-1"


class InvalidLines(ValueError):
    def __init__(
        self,
        message: str,
        *,
        line_index: int | None = None,
        field: Literal["tax_category"] | None = None,
    ):
        super().__init__(message)
        self.line_index = line_index
        self.field = field


class UnsupportedPeriod(ValueError):
    pass


def _standard_rate(request: InvoiceRequest) -> Literal[16, 19]:
    period = request.service_period
    if period.start < date(2007, 1, 1):
        raise UnsupportedPeriod("No rate configured before 2007")
    for boundary in (date(2020, 7, 1), date(2021, 1, 1)):
        if period.start < boundary <= period.end:
            raise UnsupportedPeriod("Check the performance date across VAT changes")
    return 16 if date(2020, 7, 1) <= period.start < date(2021, 1, 1) else 19


def calculate(request: InvoiceRequest, issuer: Issuer) -> CalculatedInvoice:
    """Round line amounts and then tax once per supported issuer tax group."""
    if issuer.tax_category == "standard":
        rate: Literal[0, 16, 19] = _standard_rate(request)
    elif issuer.tax_category == "small_business":
        rate = 0
    else:
        raise InvalidLines("Unsupported issuer tax category")

    line_amounts: list[int] = []
    # An explicit context keeps callers' decimal settings from changing invoice amounts.
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        for index, line in enumerate(request.lines):
            if line.tax_category != issuer.tax_category:
                raise InvalidLines(
                    "Line tax category does not match issuer tax category",
                    line_index=index,
                    field="tax_category",
                )
            amount = (Decimal(line.quantity) * line.unit_net_cents).quantize(Decimal(1))
            if amount <= 0:
                raise InvalidLines("Rounded line net amount must be positive", line_index=index)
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
