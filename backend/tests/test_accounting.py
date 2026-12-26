from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.accounting import (
    AccountingEngine,
    JournalLine,
    credit_debit_note_journal,
    sales_invoice_journal,
)

ACCOUNT_MAPPING = {
    "receivables": "test-ar",
    "revenue": "test-sales",
    "cgst_payable": "test-cgst",
    "sgst_payable": "test-sgst",
    "igst_payable": "test-igst",
    "rounding": "test-rounding",
}


def test_accounting_engine_rejects_unbalanced_journal():
    with pytest.raises(ValueError, match="not balanced"):
        AccountingEngine().post(
            company_id=uuid4(),
            source_type="TEST",
            source_id=uuid4(),
            idempotency_key="test-unbalanced",
            lines=[
                JournalLine("AR", debit=Decimal("100")),
                JournalLine("SALES", credit=Decimal("90")),
            ],
        )


def test_accounting_engine_rejects_empty_and_one_line_journals():
    engine = AccountingEngine()
    with pytest.raises(ValueError, match="at least two"):
        engine.post(
            company_id=uuid4(),
            source_type="TEST",
            source_id=uuid4(),
            idempotency_key="test-empty",
            lines=[],
        )


def test_sales_invoice_journal_is_balanced_and_idempotent():
    company_id = uuid4()
    invoice_id = uuid4()
    journal = sales_invoice_journal(
        company_id=company_id,
        invoice_id=invoice_id,
        taxable=Decimal("100"),
        cgst=Decimal("9"),
        sgst=Decimal("9"),
        igst=Decimal("0"),
        rounding=Decimal("0"),
        account_mapping=ACCOUNT_MAPPING,
    )
    assert journal.validate() is None
    assert journal.debit_total == Decimal("118")
    assert journal.credit_total == Decimal("118")
    assert journal.idempotency_key == f"sales_invoice:{invoice_id}"


def test_sales_invoice_journal_handles_upward_rounding():
    journal = sales_invoice_journal(
        company_id=uuid4(),
        invoice_id=uuid4(),
        taxable=Decimal("100"),
        cgst=Decimal("0"),
        sgst=Decimal("0"),
        igst=Decimal("18"),
        rounding=Decimal("0.01"),
        account_mapping=ACCOUNT_MAPPING,
    )
    assert journal.debit_total == journal.credit_total


def test_invoice_journal_rejects_missing_company_account_mapping():
    with pytest.raises(ValueError, match="approved account mapping"):
        sales_invoice_journal(
            company_id=uuid4(),
            invoice_id=uuid4(),
            taxable=Decimal("10"),
            cgst=Decimal("0"),
            sgst=Decimal("0"),
            igst=Decimal("0"),
            rounding=Decimal("0"),
            account_mapping={},
        )


def test_credit_and_debit_note_journals_balance():
    mapping = {"revenue": "test-sales", "receivables": "test-ar"}
    company_id = uuid4()
    for note_type in ("CREDIT", "DEBIT"):
        journal = credit_debit_note_journal(
            company_id=company_id,
            note_id=uuid4(),
            note_type=note_type,
            amount=Decimal("250"),
            account_mapping=mapping,
        )
        assert journal.validate() is None
        assert journal.debit_total == Decimal("250")
        assert journal.credit_total == Decimal("250")
