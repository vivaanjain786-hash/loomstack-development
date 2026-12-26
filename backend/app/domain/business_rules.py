from decimal import ROUND_CEILING, Decimal


def round_up(value: Decimal | str | int, places: int = 2) -> Decimal:
    quantum = Decimal("1").scaleb(-places)
    return Decimal(str(value)).quantize(quantum, rounding=ROUND_CEILING)


def financial_year(issue_date) -> str:
    year = issue_date.year
    if issue_date.month >= 4:
        return f"{str(year)[-2:]}-{str(year + 1)[-2:]}"
    return f"{str(year - 1)[-2:]}-{str(year)[-2:]}"


def invoice_prefix(company_code: str) -> str:
    normalized = company_code.strip().upper()
    return {"SOLO": "SF", "MEGHAJI": "MC"}.get(normalized, "")


def invoice_number(financial_year_value: str, prefix: str, sequence: int) -> str:
    if not prefix or sequence < 1:
        raise ValueError("An approved company prefix and positive sequence are required.")
    return f"{financial_year_value} {prefix} -{sequence:03d}"


def validate_credit_days(days: int) -> int:
    if days < 0:
        raise ValueError("Credit days cannot be negative.")
    return days


def gst_tax_split(
    taxable_value: Decimal | str | int,
    gst_rate_percent: Decimal | str | int,
    seller_state_code: str,
    place_of_supply_state_code: str,
) -> dict[str, str]:
    taxable = Decimal(str(taxable_value))
    rate = Decimal(str(gst_rate_percent))
    tax = round_up(taxable * rate / Decimal("100"))
    if seller_state_code == place_of_supply_state_code:
        split = tax / Decimal("2")
        cgst = round_up(split)
        sgst = round_up(split)
        return {"CGST": str(cgst), "SGST": str(sgst), "IGST": "0.00"}
    return {"CGST": "0.00", "SGST": "0.00", "IGST": str(round_up(tax))}
