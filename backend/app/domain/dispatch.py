from decimal import Decimal, InvalidOperation


def dispatch_quantity_error(takas, rolls, metres) -> str | None:
    try:
        taka_count = int(takas)
        roll_count = int(rolls)
        metre_count = Decimal(str(metres or 0))
    except (TypeError, ValueError, InvalidOperation):
        return "Dispatch quantities must be numeric."
    if taka_count < 0 or roll_count < 0 or not metre_count.is_finite() or metre_count < 0:
        return "Dispatch quantities must not be negative or infinite."
    if taka_count == 0 and roll_count == 0 and metre_count == 0:
        return "A dispatch line requires a positive taka, roll or metre quantity."
    return None


def delivery_status_error(current: str, requested: str) -> str | None:
    allowed = {"IN_TRANSIT", "DELIVERED", "EXCEPTION"}
    if requested not in allowed:
        return "Delivery status is unsupported."
    if current != "FINAL":
        return "Only final dispatches can have delivery status."
    return None
