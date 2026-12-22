import re
from decimal import Decimal


def quantity_unit_label(unit: str, quantity: str) -> str:
    if unit == "LS":
        if not re.fullmatch(r"[1-9][0-9]{0,5}(?:[.]0{1,4})?", quantity):
            raise ValueError("Invalid lump sum quantity")
        return "Pauschale" if Decimal(quantity) == 1 else "Pauschalen"
    inflected = {
        "DAY": ("Tag", "Tage"),
        "WEE": ("Woche", "Wochen"),
        "MON": ("Monat", "Monate"),
        "ANN": ("Jahr", "Jahre"),
    }
    if unit in inflected:
        singular, plural = inflected[unit]
        return singular if Decimal(quantity) == 1 else plural
    try:
        return {"HUR": "Std.", "C62": "Stk.", "KMT": "km", "MIN": "Min."}[unit]
    except KeyError:
        raise ValueError("Unsupported invoice unit") from None


def display_quantity(unit: str, quantity: str) -> str:
    label = quantity_unit_label(unit, quantity)
    if unit == "LS":
        return label if Decimal(quantity) == 1 else f"{int(Decimal(quantity))} {label}"
    return f"{quantity.replace('.', ',')} {label}"
