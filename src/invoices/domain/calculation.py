import re
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from typing import Literal

from invoices.contracts import CalculatedInvoice, InvoiceRequest, Issuer, TaxGroup

# Bump when tax rates or rounding rules change materially.
TAX_RULE_REVISION = "de-3"


class InvalidLines(ValueError):
    def __init__(
        self,
        message: str,
        *,
        line_index: int | None = None,
        field: Literal["tax_category", "tax_rate", "discount_percent"] | None = None,
    ):
        super().__init__(message)
        self.line_index = line_index
        self.field = field


def _resolve_rate(value: str, index: int) -> Decimal:
    if value == "standard":
        return Decimal(19)
    if value == "reduced":
        return Decimal(7)
    # Reject invalid values even when a model was constructed without validation.
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})(?:\.[0-9]{1,2})?", value):
        raise InvalidLines("Unsupported tax rate", line_index=index, field="tax_rate")
    rate = Decimal(value)
    if not 0 < rate <= 100:
        raise InvalidLines("Unsupported tax rate", line_index=index, field="tax_rate")
    return rate


def _rate_text(rate: Decimal) -> str:
    text = format(rate, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _discount_cents(value: str, amount: int, index: int) -> int:
    # Validate here too because callers can construct models without validation.
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:[1-9][0-9]?(?:\.[0-9]{1,2})?|0\.(?:[1-9][0-9]?|0[1-9]))", value
    ):
        raise InvalidLines(
            "Unsupported discount percentage", line_index=index, field="discount_percent"
        )
    discount = int((Decimal(amount) * Decimal(value) / 100).quantize(Decimal(1)))
    if discount < 1 or discount >= amount:
        raise InvalidLines(
            "Discount and remaining line amount must be positive",
            line_index=index,
            field="discount_percent",
        )
    return discount


def calculate(request: InvoiceRequest, issuer: Issuer) -> CalculatedInvoice:
    """Round each line and discount, then round tax once per distinct rate."""
    if issuer.tax_category not in ("standard", "small_business"):
        raise InvalidLines("Unsupported issuer tax category")
    if issuer.tax_category == "small_business" and issuer.default_tax_rate is not None:
        raise InvalidLines("Small businesses cannot set a VAT rate")

    line_amounts: list[int] = []
    line_discounts: list[int] = []
    line_rates: list[Decimal] = []
    group_nets: dict[Decimal, int] = {}
    # An explicit context keeps callers' decimal settings from changing invoice amounts.
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        for index, line in enumerate(request.lines):
            if issuer.tax_category == "small_business":
                if line.tax_rate is not None:
                    raise InvalidLines(
                        "Small businesses cannot set a VAT rate",
                        line_index=index,
                        field="tax_rate",
                    )
                rate = Decimal(0)
            else:
                value = line.tax_rate if line.tax_rate is not None else issuer.default_tax_rate
                rate = _resolve_rate(value if value is not None else "standard", index)

            if line.tax_category != issuer.tax_category:
                raise InvalidLines(
                    "Line tax category does not match issuer tax category",
                    line_index=index,
                    field="tax_category",
                )
            amount = (Decimal(line.quantity) * line.unit_net_cents).quantize(Decimal(1))
            if amount <= 0:
                raise InvalidLines("Rounded line net amount must be positive", line_index=index)
            cents = int(amount)
            discount = (
                _discount_cents(line.discount_percent, cents, index)
                if line.discount_percent is not None
                else 0
            )
            cents -= discount
            line_amounts.append(cents)
            line_discounts.append(discount)
            line_rates.append(rate)
            group_nets[rate] = group_nets.get(rate, 0) + cents

        groups = tuple(
            TaxGroup(
                rate_percent=_rate_text(rate),
                net_cents=net,
                tax_cents=int((Decimal(net) * rate / 100).quantize(Decimal(1))),
            )
            for rate, net in group_nets.items()
        )
        net = sum(line_amounts)
        tax = sum(group.tax_cents for group in groups)

    if not groups:
        raise InvalidLines("At least one invoice line is required")
    discounts = tuple(line_discounts) if any(line_discounts) else None
    if len(groups) == 1:
        rate = next(iter(group_nets))
        single_rate: int | str = int(rate) if rate == rate.to_integral_value() else _rate_text(rate)
        return CalculatedInvoice(
            line_net_cents=tuple(line_amounts),
            net_cents=net,
            tax_cents=tax,
            gross_cents=net + tax,
            tax_rate_percent=single_rate,
            line_discount_cents=discounts,
        )
    return CalculatedInvoice(
        line_net_cents=tuple(line_amounts),
        net_cents=net,
        tax_cents=tax,
        gross_cents=net + tax,
        tax_rate_percent=None,
        line_tax_rates=tuple(_rate_text(rate) for rate in line_rates),
        tax_groups=groups,
        line_discount_cents=discounts,
    )
