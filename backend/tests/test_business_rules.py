from datetime import date
from decimal import Decimal

import pytest

from app.domain.business_rules import (
    financial_year,
    gst_tax_split,
    invoice_number,
    invoice_prefix,
    round_up,
)


def test_round_up_uses_ceiling_not_half_even():
    assert round_up(Decimal("10.001"), 2) == Decimal("10.01")
    assert round_up(Decimal("10.000"), 2) == Decimal("10.00")


@pytest.mark.parametrize(
    ("issue_date", "expected"),
    [
        (date(2026, 3, 31), "25-26"),
        (date(2026, 4, 1), "26-27"),
        (date(2027, 1, 15), "26-27"),
    ],
)
def test_indian_financial_year(issue_date, expected):
    assert financial_year(issue_date) == expected


@pytest.mark.parametrize(
    ("company_code", "prefix"),
    [
        ("SOLO", "SF"),
        ("MEGHAJI", "MC"),
        ("UNKNOWN", ""),
    ],
)
def test_company_invoice_prefix(company_code, prefix):
    assert invoice_prefix(company_code) == prefix


def test_invoice_number_has_company_prefix_financial_year_and_sequence():
    assert invoice_number("26-27", "MC", 1) == "26-27 MC -001"
    assert invoice_number("26-27", "SF", 42) == "26-27 SF -042"


def test_invoice_sequence_requires_approved_prefix_and_positive_number():
    with pytest.raises(ValueError):
        invoice_number("26-27", "", 1)


def test_gst_split_uses_cgst_sgst_within_state():
    assert gst_tax_split("100.00", "18", "27", "27") == {
        "CGST": "9.00",
        "SGST": "9.00",
        "IGST": "0.00",
    }


def test_gst_split_uses_igst_for_interstate_supply():
    assert gst_tax_split("100.00", "18", "27", "29") == {
        "CGST": "0.00",
        "SGST": "0.00",
        "IGST": "18.00",
    }
