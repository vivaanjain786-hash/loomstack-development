from decimal import Decimal

import pytest

from app.domain.inventory import available_balance, movement_balance, unit_metres


@pytest.mark.parametrize(("kind", "metres"), [("TAKA", "1.6"), ("ROLL", "2.5")])
def test_inventory_unit_increment(kind, metres):
    assert unit_metres(kind) == Decimal(metres)


def test_inventory_movements_are_the_authoritative_balance():
    result = movement_balance(
        [
            {"taka_delta": 3, "roll_delta": 0, "quantity_metres": "4.8"},
            {"taka_delta": -1, "roll_delta": 0, "quantity_metres": "-1.6"},
            {"taka_delta": 0, "roll_delta": 1, "quantity_metres": "2.5"},
        ]
    )
    assert result == {"takas": 2, "rolls": 1, "metres": Decimal("5.7")}


def test_available_stock_deducts_only_active_reservations():
    assert available_balance(on_hand=8, active_reserved=3) == 5


@pytest.mark.parametrize("on_hand,reserved", [(2, 3), (-1, 0), (3, -1)])
def test_invalid_inventory_balances_are_rejected(on_hand, reserved):
    with pytest.raises(ValueError):
        available_balance(on_hand=on_hand, active_reserved=reserved)


def test_unknown_inventory_unit_has_no_silent_metre_fallback():
    with pytest.raises(ValueError):
        unit_metres("BALE")
