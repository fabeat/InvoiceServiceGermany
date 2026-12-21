from decimal import Decimal


def quantity_unit_label(unit: str, quantity: str) -> str:
    if unit == "DAY":
        return "Tag" if Decimal(quantity) == 1 else "Tage"
    if unit == "LS":
        if Decimal(quantity) != 1:
            raise ValueError("Invalid lump sum quantity")
        return "Pauschale"
    try:
        return {"HUR": "Std.", "C62": "Stk."}[unit]
    except KeyError:
        raise ValueError("Unsupported invoice unit") from None


def display_quantity(unit: str, quantity: str) -> str:
    return "1" if unit == "LS" else quantity.replace(".", ",")
