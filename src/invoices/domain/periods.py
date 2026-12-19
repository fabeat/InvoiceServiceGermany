"""Calendar periods for the accounting export."""

import re
from calendar import monthrange
from datetime import date

from invoices.export_contracts import PERIOD_PATTERN


def bounds(period: str, today: date) -> tuple[date, date, bool]:
    if not re.fullmatch(PERIOD_PATTERN, period):
        raise ValueError("Invalid calendar period")
    year = int(period[:4])
    if len(period) == 4:
        first, last = 1, 12
    elif period[5] == "Q":
        last = 3 * int(period[-1])
        first = last - 2
    else:
        first = last = int(period[-2:])
    start = date(year, first, 1)
    if start > today:
        raise ValueError("Future calendar period")
    end = date(year, last, monthrange(year, last)[1])
    return start, min(today, end), today <= end
