from __future__ import annotations

from decimal import Decimal

TAKA_METRES = Decimal("1.6")
ROLL_METRES = Decimal("2.5")


def unit_metres(unit_type: str) -> Decimal:
    if unit_type == "TAKA":
        return TAKA_METRES
    if unit_type == "ROLL":
        return ROLL_METRES
    raise ValueError("Inventory unit must be TAKA or ROLL.")


def movement_balance(movements: list[dict]) -> dict[str, Decimal | int]:
    takas = sum(int(row.get("taka_delta", 0)) for row in movements)
    rolls = sum(int(row.get("roll_delta", 0)) for row in movements)
    metres = sum((Decimal(str(row.get("quantity_metres") or 0)) for row in movements), Decimal("0"))
    return {"takas": takas, "rolls": rolls, "metres": metres}


def available_balance(*, on_hand: int, active_reserved: int) -> int:
    if on_hand < 0 or active_reserved < 0:
        raise ValueError("Inventory balances cannot be negative.")
    if active_reserved > on_hand:
        raise ValueError("Active reservations exceed ledger on-hand stock.")
    return on_hand - active_reserved
