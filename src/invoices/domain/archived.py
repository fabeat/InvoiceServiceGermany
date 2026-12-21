"""Reproduce pre-de-3 amounts only for verification of frozen originals."""

from datetime import date

from invoices.contracts import CalculatedInvoice, InvoiceLine, IssuanceSnapshot
from invoices.domain.calculation import calculate


def archived_totals(snapshot: IssuanceSnapshot, rules: str) -> CalculatedInvoice:
    request = snapshot.request
    issuer = snapshot.issuer.profile
    # Early originals did not include a tax revision in their rule string.
    if issuer.tax_category == "standard" and rules.endswith(
        (" / tax de-1", " / tax de-2", " EN16931")
    ):
        period = request.service_period
        start, end = date(2020, 7, 1), date(2021, 1, 1)

        def frozen_line(line: InvoiceLine) -> InvoiceLine:
            rate = line.tax_rate or issuer.default_tax_rate or "standard"
            if rate not in {"standard", "reduced"}:
                return line
            if period.start < date(2007, 1, 1) or any(
                period.start < boundary <= period.end for boundary in (start, end)
            ):
                raise ValueError("Invalid period for archived rate")
            standard, reduced = ("16", "5") if start <= period.start < end else ("19", "7")
            return line.model_copy(update={"tax_rate": standard if rate == "standard" else reduced})

        request = request.model_copy(
            update={"lines": [frozen_line(line) for line in request.lines]}
        )
    return calculate(request, issuer)
