from decimal import Decimal

from app.domain.business_rules import round_up
from app.routes.operations import _simple_pdf


def test_invoice_grand_total_can_round_up_to_next_rupee():
    assert round_up(Decimal("100.01"), 0) == Decimal("101")
    assert round_up(Decimal("100.00"), 0) == Decimal("100")


def test_generated_invoice_pdf_has_valid_header_and_escaped_content():
    pdf = _simple_pdf(["Invoice (test)", "Grand total: 101"])
    assert pdf.startswith(b"%PDF-1.4")
    assert b"xref" in pdf
    assert b"Invoice \\(test\\)" in pdf
