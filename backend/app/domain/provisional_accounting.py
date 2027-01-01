"""Provisional accounting policies and domain calculators (PENDING CA REVIEW).

IMPORTANT: Every default policy and ledger code in this module is PROVISIONAL
for validation only and MUST NOT be treated as CA-approved production policy.
Never invents opening balances, bank details, or historical transactions.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from app.domain.accounting import AccountingEngine, BalancedJournal, JournalLine, parse_money

FOUR_DP = Decimal("0.0001")
TWO_DP = Decimal("0.01")

PROVISIONAL_POLICY_DEFAULTS = {
    "policy_status": "PROVISIONAL_PENDING_CA_REVIEW",
    "ca_approved": False,
    "accounting_basis": "ACCRUAL",
    "inventory_valuation_method": "WEIGHTED_AVERAGE",
    "financial_year_start_month": 4,  # April–March
    "gst_rounding_policy": "EXPLICIT_ROUNDING_COMPONENT",
    "payment_fallback_role": "RECEIPT_CLEARING",
    "excess_credit_note_account_code": "2310",
    "receipt_clearing_account_code": "1110",
    "cash_account_code": "1120",
    "bank_control_account_code": "1130",
    "inventory_account_code": "1300",
    "cogs_account_code": "5100",
    "pending_itc_account_code": "1204",
    "ineligible_itc_account_code": "5110",
    "warning": (
        "Provisional validation defaults only. Requires formal Chartered Accountant "
        "review and approval before production cutover."
    ),
}

# Verified provisional ledger codes matching docs/database/seeds/provisional_company_ledgers.sql
PROVISIONAL_LEDGER_EXPECTATIONS: dict[str, tuple[str, str]] = {
    "1100": ("ASSET", "DEBIT"),
    "1110": ("ASSET", "DEBIT"),
    "1120": ("ASSET", "DEBIT"),
    "1130": ("ASSET", "DEBIT"),
    "1201": ("ASSET", "DEBIT"),
    "1202": ("ASSET", "DEBIT"),
    "1203": ("ASSET", "DEBIT"),
    "1204": ("ASSET", "DEBIT"),
    "1300": ("ASSET", "DEBIT"),
    "2100": ("LIABILITY", "CREDIT"),
    "2201": ("LIABILITY", "CREDIT"),
    "2202": ("LIABILITY", "CREDIT"),
    "2203": ("LIABILITY", "CREDIT"),
    "2300": ("LIABILITY", "CREDIT"),
    "2310": ("LIABILITY", "CREDIT"),
    "3100": ("EQUITY", "CREDIT"),
    "4100": ("INCOME", "CREDIT"),
    "4110": ("INCOME", "DEBIT"),
    "4120": ("INCOME", "CREDIT"),
    "4190": ("INCOME", "CREDIT"),
    "5100": ("EXPENSE", "DEBIT"),
    "5110": ("EXPENSE", "DEBIT"),
    "5190": ("EXPENSE", "DEBIT"),
}

CASH_PAYMENT_MODES = frozenset({"CASH"})
BANK_PAYMENT_MODES = frozenset({"BANK", "NEFT", "RTGS", "IMPS", "UPI", "CHEQUE", "DD", "CARD"})


def select_payment_ledger_code(payment_mode: str | None) -> tuple[str, str]:
    """Select payment-mode-specific ledger code with receipt clearing fallback.

    Returns (account_code, classification_label).
    """
    mode = str(payment_mode or "").strip().upper()
    if mode in CASH_PAYMENT_MODES:
        return "1120", "CASH"
    if mode in BANK_PAYMENT_MODES:
        return "1130", "BANK"
    return "1110", "RECEIPT_CLEARING"


def generate_indian_financial_year_periods(start_year: int) -> tuple[date, date, list[dict]]:
    """Generate April–March financial year bounds and 12 monthly accounting periods."""
    if not (2000 <= int(start_year) <= 2100):
        raise ValueError("start_year must be between 2000 and 2100")
    fy_start = date(start_year, 4, 1)
    fy_end = date(start_year + 1, 3, 31)
    periods: list[dict] = []
    for offset in range(12):
        month_total = 3 + offset
        yr = start_year + (month_total // 12)
        mo = (month_total % 12) + 1
        last_day = monthrange(yr, mo)[1]
        periods.append(
            {
                "label": f"{yr}-{mo:02d}",
                "starts_on": date(yr, mo, 1),
                "ends_on": date(yr, mo, last_day),
            }
        )
    return fy_start, fy_end, periods


@dataclass(frozen=True)
class WeightedAverageValuation:
    total_qty: Decimal
    total_value: Decimal
    average_unit_cost: Decimal


def compute_weighted_average_cost(
    lots: Iterable[tuple[Decimal, Decimal]],
) -> WeightedAverageValuation:
    """Compute weighted-average inventory cost from explicit (qty, unit_cost) lots.

    Does NOT infer individual taka or roll lengths from aggregate metre totals.
    """
    total_qty = Decimal("0")
    total_value = Decimal("0")
    for qty, unit_cost in lots:
        q = Decimal(str(qty))
        c = Decimal(str(unit_cost))
        if q < 0 or c < 0:
            raise ValueError("Lot quantity and unit cost cannot be negative.")
        total_qty += q
        total_value += q * c
    if total_qty == 0:
        return WeightedAverageValuation(
            total_qty=Decimal("0"),
            total_value=Decimal("0.00"),
            average_unit_cost=Decimal("0.0000"),
        )
    avg = (total_value / total_qty).quantize(FOUR_DP, rounding=ROUND_HALF_UP)
    return WeightedAverageValuation(
        total_qty=total_qty,
        total_value=total_value.quantize(TWO_DP, rounding=ROUND_HALF_UP),
        average_unit_cost=avg,
    )


def build_itc_reclassification_journal(
    *,
    company_id: UUID,
    supplier_invoice_id: UUID,
    target_status: str,
    cgst: Decimal,
    sgst: Decimal,
    igst: Decimal,
    account_mapping: Mapping[str, str],
) -> BalancedJournal:
    """Reclassify pending-review ITC into ELIGIBLE input credit or INELIGIBLE expense."""
    norm = target_status.strip().upper()
    if norm not in {"ELIGIBLE", "INELIGIBLE"}:
        raise ValueError("target_status must be ELIGIBLE or INELIGIBLE.")
    cgst_d = parse_money(cgst, field="cgst")
    sgst_d = parse_money(sgst, field="sgst")
    igst_d = parse_money(igst, field="igst")
    total = cgst_d + sgst_d + igst_d
    if total <= 0:
        raise ValueError("Total ITC to reclassify must be positive.")

    pending_code = account_mapping.get("pending_itc_review", "1204")
    lines: list[JournalLine] = [JournalLine(pending_code, credit=total)]
    if norm == "ELIGIBLE":
        if cgst_d > 0:
            lines.append(JournalLine(account_mapping.get("cgst_input_itc", "1201"), debit=cgst_d))
        if sgst_d > 0:
            lines.append(JournalLine(account_mapping.get("sgst_input_itc", "1202"), debit=sgst_d))
        if igst_d > 0:
            lines.append(JournalLine(account_mapping.get("igst_input_itc", "1203"), debit=igst_d))
    else:
        lines.append(JournalLine(account_mapping.get("ineligible_itc", "5110"), debit=total))

    return AccountingEngine().post(
        company_id=company_id,
        source_type="ITC_RECLASSIFICATION",
        source_id=supplier_invoice_id,
        idempotency_key=f"itc_reclass:{supplier_invoice_id}:{norm}",
        lines=lines,
    )


def build_excess_credit_note_refund_journal(
    *,
    company_id: UUID,
    note_id: UUID,
    excess_amount: Decimal,
    receivables_code: str = "1100",
    refund_liability_code: str = "2310",
) -> BalancedJournal:
    """Move excess credit note balance above receivable into Customer Refund Liability."""
    amt = parse_money(excess_amount, field="excess_amount")
    if amt <= 0:
        raise ValueError("excess_amount must be positive.")
    return AccountingEngine().post(
        company_id=company_id,
        source_type="CUSTOMER_REFUND_LIABILITY",
        source_id=note_id,
        idempotency_key=f"refund_liability:{note_id}",
        lines=[
            JournalLine(receivables_code, debit=amt),
            JournalLine(refund_liability_code, credit=amt),
        ],
    )


def build_supplier_payment_journal(
    *,
    company_id: UUID,
    payment_id: UUID,
    amount: Decimal,
    payment_mode: str | None = None,
    payables_code: str = "2100",
) -> BalancedJournal:
    """Settle supplier payable using payment-mode-specific cash/bank/clearing ledger."""
    amt = parse_money(amount, field="amount")
    if amt <= 0:
        raise ValueError("Supplier payment amount must be positive.")
    credit_code, _ = select_payment_ledger_code(payment_mode)
    return AccountingEngine().post(
        company_id=company_id,
        source_type="SUPPLIER_PAYMENT",
        source_id=payment_id,
        idempotency_key=f"supplier_payment:{payment_id}",
        lines=[
            JournalLine(payables_code, debit=amt),
            JournalLine(credit_code, credit=amt),
        ],
    )


def build_cogs_journal(
    *,
    company_id: UUID,
    dispatch_or_invoice_id: UUID,
    cost_amount: Decimal,
    is_return: bool = False,
    cogs_code: str = "5100",
    inventory_code: str = "1300",
) -> BalancedJournal:
    """Recognize weighted-average COGS on dispatch/sale or reverse on sales return."""
    amt = parse_money(cost_amount, field="cost_amount")
    if amt <= 0:
        raise ValueError("cost_amount must be positive.")
    if is_return:
        lines = [JournalLine(inventory_code, debit=amt), JournalLine(cogs_code, credit=amt)]
    else:
        lines = [JournalLine(cogs_code, debit=amt), JournalLine(inventory_code, credit=amt)]
    return AccountingEngine().post(
        company_id=company_id,
        source_type="COGS_RETURN" if is_return else "COGS_RECOGNITION",
        source_id=dispatch_or_invoice_id,
        idempotency_key=f"cogs:{'ret' if is_return else 'out'}:{dispatch_or_invoice_id}",
        lines=lines,
    )
