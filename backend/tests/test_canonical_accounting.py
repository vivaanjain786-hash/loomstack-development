"""Comprehensive unit tests for canonical accounting integration."""

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from app.domain.accounting import (
    ageing_bucket,
    credit_debit_note_journal,
    parse_money,
    payment_receipt_journal,
    supplier_invoice_journal,
    validate_itc_status,
    validate_note_amounts,
    validate_purchase_gst,
)
from app.domain.accounting_repository import (
    post_credit_debit_note,
    post_customer_payment,
    retry_pending_sources,
    try_generate_queued_source,
)

PAYMENT_MAPPING = {
    "bank": "1010",
    "receivables": "1200",
    "unapplied_receipts": "2150",
}

PURCHASE_MAPPING = {
    "payables": "2010",
    "purchase": "5010",
    "cgst_input_itc": "1310",
    "sgst_input_itc": "1320",
    "igst_input_itc": "1330",
    "ineligible_itc": "5210",
    "pending_itc_review": "1390",
    "rounding_gain": "4910",
    "rounding_loss": "5910",
}

NOTE_MAPPING = {
    "receivables": "1200",
    "credit_note_adjustment": "4110",
    "debit_note_adjustment": "4120",
    "cgst_payable": "2210",
    "sgst_payable": "2220",
    "igst_payable": "2230",
    "rounding_gain": "4910",
    "rounding_loss": "5910",
}


# ---------------------------------------------------------------------------
# Monetary & helper validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw,expected", [
    ("100", Decimal("100.00")),
    ("123.45", Decimal("123.45")),
    (0, Decimal("0.00")),
    (Decimal("0.01"), Decimal("0.01")),
])
def test_parse_money_valid(raw, expected):
    assert parse_money(raw) == expected


@pytest.mark.parametrize("raw", [None, True, False, "abc", "NaN", "Infinity", "-1.00", "1.234"])
def test_parse_money_rejects_invalid(raw):
    with pytest.raises(ValueError):
        parse_money(raw)


def test_parse_money_allows_negative_when_enabled():
    assert parse_money("-0.45", allow_negative=True) == Decimal("-0.45")


def test_validate_itc_status():
    assert validate_itc_status(None) == "PENDING_REVIEW"
    assert validate_itc_status("eligible") == "ELIGIBLE"
    assert validate_itc_status("INELIGIBLE") == "INELIGIBLE"
    with pytest.raises(ValueError):
        validate_itc_status("CLAIMED")


def test_ageing_buckets():
    as_of = date(2027, 4, 15)
    assert ageing_bucket(None, as_of) == "CURRENT"
    assert ageing_bucket(date(2027, 4, 15), as_of) == "CURRENT"
    assert ageing_bucket(date(2027, 4, 14), as_of) == "1_30"
    assert ageing_bucket(date(2027, 3, 16), as_of) == "1_30"
    assert ageing_bucket(date(2027, 3, 15), as_of) == "31_60"
    assert ageing_bucket(date(2027, 2, 13), as_of) == "61_90"
    assert ageing_bucket(date(2027, 1, 1), as_of) == "90_PLUS"


# ---------------------------------------------------------------------------
# Payment settlement domain journals
# ---------------------------------------------------------------------------


def test_payment_receipt_partial_and_unapplied_advance():
    journal = payment_receipt_journal(
        company_id=uuid4(),
        receipt_id=uuid4(),
        amount=Decimal("1000.00"),
        allocated_amount=Decimal("650.00"),
        account_mapping=PAYMENT_MAPPING,
    )
    assert journal.debit_total == Decimal("1000.00")
    assert journal.credit_total == Decimal("1000.00")
    assert len(journal.lines) == 3
    by_code = {line.account_code: (line.debit, line.credit) for line in journal.lines}
    assert by_code["1010"] == (Decimal("1000.00"), Decimal("0"))
    assert by_code["1200"] == (Decimal("0"), Decimal("650.00"))
    assert by_code["2150"] == (Decimal("0"), Decimal("350.00"))


def test_payment_receipt_full_advance_omits_receivables_line():
    journal = payment_receipt_journal(
        company_id=uuid4(),
        receipt_id=uuid4(),
        amount=Decimal("500.00"),
        allocated_amount=Decimal("0.00"),
        account_mapping=PAYMENT_MAPPING,
    )
    assert journal.debit_total == journal.credit_total == Decimal("500.00")
    assert {line.account_code for line in journal.lines} == {"1010", "2150"}


def test_payment_receipt_rejects_over_allocation_and_missing_mapping():
    with pytest.raises(ValueError, match="between 0 and receipt amount"):
        payment_receipt_journal(
            company_id=uuid4(),
            receipt_id=uuid4(),
            amount=Decimal("100.00"),
            allocated_amount=Decimal("100.01"),
            account_mapping=PAYMENT_MAPPING,
        )
    with pytest.raises(ValueError, match="unapplied_receipts"):
        payment_receipt_journal(
            company_id=uuid4(),
            receipt_id=uuid4(),
            amount=Decimal("100.00"),
            allocated_amount=Decimal("40.00"),
            account_mapping={"bank": "1010", "receivables": "1200"},
        )


# ---------------------------------------------------------------------------
# Credit and debit note domain journals (GST + rounding)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("note_type,rounding", [
    ("CREDIT", Decimal("0.00")),
    ("CREDIT", Decimal("0.20")),
    ("CREDIT", Decimal("-0.20")),
    ("DEBIT", Decimal("0.00")),
    ("DEBIT", Decimal("0.15")),
    ("DEBIT", Decimal("-0.15")),
])
def test_credit_debit_note_gst_and_rounding_balance(note_type, rounding):
    taxable = Decimal("100.00")
    cgst = Decimal("9.00")
    sgst = Decimal("9.00")
    igst = Decimal("0.00")
    total = taxable + cgst + sgst + igst + rounding
    journal = credit_debit_note_journal(
        company_id=uuid4(),
        note_id=uuid4(),
        note_type=note_type,
        amount=total,
        taxable=taxable,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        rounding=rounding,
        account_mapping=NOTE_MAPPING,
    )
    assert journal.validate() is None
    assert journal.debit_total == journal.credit_total


def test_note_amounts_mismatch_rejected():
    with pytest.raises(ValueError, match="must equal"):
        validate_note_amounts(
            taxable_value=Decimal("100.00"),
            cgst_amount=Decimal("9.00"),
            sgst_amount=Decimal("9.00"),
            igst_amount=Decimal("0.00"),
            rounding_adjustment=Decimal("0.00"),
            amount=Decimal("119.00"),
        )


def test_credit_note_requires_adjustment_role_not_implicit_revenue():
    with pytest.raises(ValueError, match="credit_note_adjustment"):
        credit_debit_note_journal(
            company_id=uuid4(),
            note_id=uuid4(),
            note_type="CREDIT",
            taxable=Decimal("100.00"),
            cgst=Decimal("0.00"),
            sgst=Decimal("0.00"),
            igst=Decimal("18.00"),
            account_mapping={"receivables": "1200", "igst_payable": "2230"},
        )


# ---------------------------------------------------------------------------
# Purchase GST & ITC domain journals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("itc_status,expected_account,rounding", [
    ("ELIGIBLE", "1310", Decimal("0.00")),
    ("ELIGIBLE", "1320", Decimal("0.10")),
    ("INELIGIBLE", "5210", Decimal("-0.10")),
    ("PENDING_REVIEW", "1390", Decimal("0.00")),
])
def test_supplier_invoice_itc_modes_balance(itc_status, expected_account, rounding):
    journal = supplier_invoice_journal(
        company_id=uuid4(),
        supplier_invoice_id=uuid4(),
        taxable=Decimal("1000.00"),
        cgst=Decimal("90.00"),
        sgst=Decimal("90.00"),
        igst=Decimal("0.00"),
        rounding=rounding,
        itc_status=itc_status,
        account_mapping=PURCHASE_MAPPING,
    )
    assert journal.validate() is None
    assert journal.debit_total == journal.credit_total
    assert expected_account in {line.account_code for line in journal.lines}


def test_supplier_invoice_blocks_missing_pending_itc_mapping():
    mapping = {k: v for k, v in PURCHASE_MAPPING.items() if k != "pending_itc_review"}
    with pytest.raises(ValueError, match="pending_itc_review"):
        supplier_invoice_journal(
            company_id=uuid4(),
            supplier_invoice_id=uuid4(),
            taxable=Decimal("100.00"),
            cgst=Decimal("0.00"),
            sgst=Decimal("0.00"),
            igst=Decimal("18.00"),
            rounding=Decimal("0.00"),
            itc_status="PENDING_REVIEW",
            account_mapping=mapping,
        )


def test_validate_purchase_gst_rejects_mismatch():
    with pytest.raises(ValueError, match="CGST \\+ SGST \\+ IGST"):
        validate_purchase_gst(
            taxable_total=Decimal("100.00"),
            cgst_total=Decimal("5.00"),
            sgst_total=Decimal("5.00"),
            igst_total=Decimal("0.00"),
            tax_total=Decimal("18.00"),
            rounding_adjustment=Decimal("0.00"),
            grand_total=Decimal("118.00"),
        )


# ---------------------------------------------------------------------------
# Repository adapter & retry mechanism tests
# ---------------------------------------------------------------------------


def test_payment_and_note_adapters_use_canonical_dispatcher():
    connection = MagicMock()
    company, source = uuid4(), uuid4()
    connection.execute.return_value.scalar_one.return_value = uuid4()

    assert post_customer_payment(connection, company, source) == "JOURNAL_GENERATED"
    stmt, params = connection.execute.call_args.args
    assert "accounting_generate_source_journal" in str(stmt)
    assert params == {"company": company, "kind": "PAYMENT_RECEIPT", "source": source}

    assert post_credit_debit_note(connection, company, source) == "JOURNAL_GENERATED"
    stmt, params = connection.execute.call_args.args
    assert "accounting_generate_source_journal" in str(stmt)
    assert params == {"company": company, "kind": "CREDIT_DEBIT_NOTE", "source": source}


def test_try_generate_queued_source_handles_failure_with_savepoint():
    connection = MagicMock()
    connection.execute.side_effect = DBAPIError("SELECT", {}, Exception("Mapping missing"))
    result = try_generate_queued_source(connection, uuid4(), "PAYMENT_RECEIPT", uuid4())
    assert result["status"] == "PENDING_ACCOUNTING"
    assert result["journal_id"] is None
    assert "Mapping missing" in (result["reason"] or "")
    connection.begin_nested.assert_called_once()
    connection.rollback.assert_not_called()


def test_retry_pending_sources_isolates_failures_per_row():
    company = uuid4()
    s1, s2 = uuid4(), uuid4()
    j2 = uuid4()
    connection = MagicMock()
    queue_result = MagicMock()
    queue_result.mappings.return_value.all.return_value = [
        {"source_type": "SUPPLIER_INVOICE", "source_id": s1},
        {"source_type": "PAYMENT_RECEIPT", "source_id": s2},
    ]
    call_result_ok = MagicMock()
    call_result_ok.scalar_one.return_value = j2
    connection.execute.side_effect = [
        queue_result,
        DBAPIError("SELECT", {}, Exception("Unverified GST")),
        call_result_ok,
    ]
    results = retry_pending_sources(connection, company)
    assert results[0]["status"] == "PENDING_ACCOUNTING"
    assert results[1]["status"] == "JOURNAL_GENERATED"
    assert results[1]["journal_id"] == str(j2)
    assert connection.begin_nested.call_count == 2


def test_retry_pending_sources_rejects_unknown_type():
    with pytest.raises(ValueError, match="Unsupported source type"):
        retry_pending_sources(MagicMock(), uuid4(), source_type="BAD_TYPE")


# ---------------------------------------------------------------------------
# Static safeguard: ensure zero legacy posting table references in backend SQL
# ---------------------------------------------------------------------------


def test_no_legacy_accounting_tables_referenced_in_app():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    forbidden = (
        "public.accounting_journal",
        "public.accounting_journal_line",
        "public.accounting_account",
        "public.accounting_policy",
    )
    hits = []
    for path in root.rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        for token in forbidden:
            if re.search(rf"{re.escape(token)}\b", content):
                hits.append(f"{path.name}: {token}")
    assert hits == []
