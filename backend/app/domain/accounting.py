from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

VALID_ITC_STATUSES = frozenset({"ELIGIBLE", "INELIGIBLE", "PENDING_REVIEW"})
VALID_SOURCE_TYPES = frozenset(
    {"SALES_INVOICE", "SUPPLIER_INVOICE", "PAYMENT_RECEIPT", "CREDIT_DEBIT_NOTE"}
)
VALID_ACCOUNT_CLASSIFICATIONS = frozenset(
    {"ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE", "CONTRA_ASSET"}
)
TWO_DP = Decimal("0.01")


def parse_money(value: object, *, field: str = "amount", allow_negative: bool = False) -> Decimal:
    """Parse a finite Decimal monetary value with at most 2 decimal places."""
    if value is None or isinstance(value, bool):
        raise ValueError(f"{field} must be a valid decimal amount.")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{field} must be a valid decimal amount.") from exc
    if not dec.is_finite():
        raise ValueError(f"{field} must be finite.")
    if not allow_negative and dec < 0:
        raise ValueError(f"{field} cannot be negative.")
    quantized = dec.quantize(TWO_DP)
    if dec != quantized:
        raise ValueError(f"{field} must have at most 2 decimal places.")
    return quantized


def validate_itc_status(value: object, *, default: str = "PENDING_REVIEW") -> str:
    raw = str(value).strip().upper() if value is not None and str(value).strip() else default
    if raw not in VALID_ITC_STATUSES:
        raise ValueError("itc_status must be ELIGIBLE, INELIGIBLE, or PENDING_REVIEW.")
    return raw


def validate_purchase_gst(
    *,
    taxable_total: Decimal,
    cgst_total: Decimal,
    sgst_total: Decimal,
    igst_total: Decimal,
    tax_total: Decimal,
    rounding_adjustment: Decimal,
    grand_total: Decimal,
    itc_status: str = "PENDING_REVIEW",
) -> None:
    if taxable_total < 0 or cgst_total < 0 or sgst_total < 0 or igst_total < 0 or tax_total < 0:
        raise ValueError("Purchase taxable and GST values cannot be negative.")
    if cgst_total + sgst_total + igst_total != tax_total:
        raise ValueError("CGST + SGST + IGST must equal tax_total.")
    if taxable_total + tax_total + rounding_adjustment != grand_total:
        raise ValueError("taxable_total + tax_total + rounding_adjustment must equal grand_total.")
    if grand_total <= 0:
        raise ValueError("grand_total must be positive.")
    if itc_status not in VALID_ITC_STATUSES:
        raise ValueError("Invalid itc_status.")


def validate_note_amounts(
    *,
    taxable_value: Decimal,
    cgst_amount: Decimal,
    sgst_amount: Decimal,
    igst_amount: Decimal,
    rounding_adjustment: Decimal,
    amount: Decimal | None = None,
) -> tuple[Decimal, Decimal]:
    if taxable_value < 0 or cgst_amount < 0 or sgst_amount < 0 or igst_amount < 0:
        raise ValueError("Note taxable and GST values cannot be negative.")
    tax_total = cgst_amount + sgst_amount + igst_amount
    computed_total = taxable_value + tax_total + rounding_adjustment
    if computed_total <= 0:
        raise ValueError("Credit/debit note total must be positive.")
    if amount is not None and amount != computed_total:
        raise ValueError("Note amount must equal taxable_value + GST + rounding_adjustment.")
    return tax_total, computed_total


def ageing_bucket(due_date: date | None, as_of: date) -> str:
    if due_date is None or due_date >= as_of:
        return "CURRENT"
    days = (as_of - due_date).days
    if days <= 30:
        return "1_30"
    if days <= 60:
        return "31_60"
    if days <= 90:
        return "61_90"
    return "90_PLUS"


@dataclass(frozen=True)
class JournalLine:
    account_code: str
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        if self.debit < 0 or self.credit < 0:
            raise ValueError("Journal amounts cannot be negative.")
        if (self.debit > 0) == (self.credit > 0):
            raise ValueError("A journal line must have debit or credit, not both or neither.")


@dataclass(frozen=True)
class BalancedJournal:
    journal_id: UUID
    company_id: UUID
    source_type: str
    source_id: UUID
    idempotency_key: str
    lines: tuple[JournalLine, ...]

    @property
    def debit_total(self) -> Decimal:
        return sum((line.debit for line in self.lines), Decimal("0"))

    @property
    def credit_total(self) -> Decimal:
        return sum((line.credit for line in self.lines), Decimal("0"))

    def validate(self) -> None:
        if len(self.lines) < 2:
            raise ValueError("A journal must contain at least two lines.")
        if self.debit_total != self.credit_total:
            raise ValueError("Journal debits and credits are not balanced.")


class AccountingEngine:
    def post(
        self,
        *,
        company_id: UUID,
        source_type: str,
        source_id: UUID,
        idempotency_key: str,
        lines: Iterable[JournalLine],
    ) -> BalancedJournal:
        journal = BalancedJournal(
            journal_id=uuid4(),
            company_id=company_id,
            source_type=source_type,
            source_id=source_id,
            idempotency_key=idempotency_key,
            lines=tuple(lines),
        )
        journal.validate()
        return journal


def _require_role(account_mapping: Mapping[str, str], role: str, context: str) -> str:
    code = str(account_mapping.get(role, "")).strip()
    if not code:
        raise ValueError(f"An approved account mapping is required for {context} ({role}).")
    return code


def sales_invoice_journal(
    *,
    company_id: UUID,
    invoice_id: UUID,
    taxable: Decimal,
    cgst: Decimal,
    sgst: Decimal,
    igst: Decimal,
    rounding: Decimal,
    account_mapping: Mapping[str, str],
) -> BalancedJournal:
    roles = {"receivables", "revenue", "cgst_payable", "sgst_payable", "igst_payable", "rounding"}
    if any(not str(account_mapping.get(role, "")).strip() for role in roles):
        raise ValueError("An approved account mapping is required for every invoice journal role.")
    gross = taxable + cgst + sgst + igst + rounding
    engine = AccountingEngine()
    lines = [
        JournalLine(account_mapping["receivables"], debit=gross),
        JournalLine(account_mapping["revenue"], credit=taxable),
    ]
    if cgst:
        lines.append(JournalLine(account_mapping["cgst_payable"], credit=cgst))
    if sgst:
        lines.append(JournalLine(account_mapping["sgst_payable"], credit=sgst))
    if igst:
        lines.append(JournalLine(account_mapping["igst_payable"], credit=igst))
    if rounding:
        if rounding > 0:
            lines.append(JournalLine(account_mapping["rounding"], credit=rounding))
        else:
            lines.append(JournalLine(account_mapping["rounding"], debit=-rounding))
    return engine.post(
        company_id=company_id,
        source_type="SALES_INVOICE",
        source_id=invoice_id,
        idempotency_key=f"sales_invoice:{invoice_id}",
        lines=lines,
    )


def payment_receipt_journal(
    *,
    company_id: UUID,
    receipt_id: UUID,
    amount: Decimal,
    allocated_amount: Decimal,
    account_mapping: Mapping[str, str],
) -> BalancedJournal:
    if amount <= 0:
        raise ValueError("Payment receipt amount must be positive.")
    if allocated_amount < 0 or allocated_amount > amount:
        raise ValueError("Allocated amount must be between 0 and receipt amount.")
    unapplied = amount - allocated_amount
    lines = [JournalLine(_require_role(account_mapping, "bank", "payment receipt"), debit=amount)]
    if allocated_amount > 0:
        lines.append(
            JournalLine(
                _require_role(account_mapping, "receivables", "payment receipt"),
                credit=allocated_amount,
            )
        )
    if unapplied > 0:
        lines.append(
            JournalLine(
                _require_role(account_mapping, "unapplied_receipts", "payment receipt"),
                credit=unapplied,
            )
        )
    return AccountingEngine().post(
        company_id=company_id,
        source_type="PAYMENT_RECEIPT",
        source_id=receipt_id,
        idempotency_key=f"payment_receipt:{receipt_id}",
        lines=lines,
    )


def supplier_invoice_journal(
    *,
    company_id: UUID,
    supplier_invoice_id: UUID,
    taxable: Decimal,
    cgst: Decimal,
    sgst: Decimal,
    igst: Decimal,
    rounding: Decimal,
    itc_status: str,
    account_mapping: Mapping[str, str],
) -> BalancedJournal:
    tax_total = cgst + sgst + igst
    grand_total = taxable + tax_total + rounding
    validate_purchase_gst(
        taxable_total=taxable,
        cgst_total=cgst,
        sgst_total=sgst,
        igst_total=igst,
        tax_total=tax_total,
        rounding_adjustment=rounding,
        grand_total=grand_total,
        itc_status=itc_status,
    )
    lines = [
        JournalLine(_require_role(account_mapping, "payables", "supplier invoice"),
                    credit=grand_total),
    ]
    if taxable > 0:
        lines.append(
            JournalLine(_require_role(account_mapping, "purchase", "supplier invoice"),
                        debit=taxable)
        )
    if tax_total > 0:
        if itc_status == "ELIGIBLE":
            if cgst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "cgst_input_itc", "supplier invoice"),
                        debit=cgst,
                    )
                )
            if sgst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "sgst_input_itc", "supplier invoice"),
                        debit=sgst,
                    )
                )
            if igst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "igst_input_itc", "supplier invoice"),
                        debit=igst,
                    )
                )
        elif itc_status == "INELIGIBLE":
            lines.append(
                JournalLine(
                    _require_role(account_mapping, "ineligible_itc", "supplier invoice"),
                    debit=tax_total,
                )
            )
        else:
            lines.append(
                JournalLine(
                    _require_role(account_mapping, "pending_itc_review", "supplier invoice"),
                    debit=tax_total,
                )
            )
    if rounding > 0:
        lines.append(
            JournalLine(
                _require_role(account_mapping, "rounding_loss", "supplier invoice"),
                debit=rounding,
            )
        )
    elif rounding < 0:
        lines.append(
            JournalLine(
                _require_role(account_mapping, "rounding_gain", "supplier invoice"),
                credit=-rounding,
            )
        )
    return AccountingEngine().post(
        company_id=company_id,
        source_type="SUPPLIER_INVOICE",
        source_id=supplier_invoice_id,
        idempotency_key=f"supplier_invoice:{supplier_invoice_id}",
        lines=lines,
    )


def credit_debit_note_journal(
    *,
    company_id: UUID,
    note_id: UUID,
    note_type: str,
    amount: Decimal | None = None,
    taxable: Decimal | None = None,
    cgst: Decimal = Decimal("0"),
    sgst: Decimal = Decimal("0"),
    igst: Decimal = Decimal("0"),
    rounding: Decimal = Decimal("0"),
    account_mapping: Mapping[str, str],
) -> BalancedJournal:
    if note_type not in {"CREDIT", "DEBIT"}:
        raise ValueError("Note type must be CREDIT or DEBIT.")

    if taxable is None:
        if amount is None or amount <= 0:
            raise ValueError("Credit/debit note amount must be positive.")
        roles = {"revenue", "receivables"}
        if any(not str(account_mapping.get(role, "")).strip() for role in roles):
            raise ValueError("An approved account mapping is required for credit/debit notes.")
        if note_type == "CREDIT":
            lines = [
                JournalLine(account_mapping["revenue"], debit=amount),
                JournalLine(account_mapping["receivables"], credit=amount),
            ]
        else:
            lines = [
                JournalLine(account_mapping["receivables"], debit=amount),
                JournalLine(account_mapping["revenue"], credit=amount),
            ]
    else:
        _, total = validate_note_amounts(
            taxable_value=taxable,
            cgst_amount=cgst,
            sgst_amount=sgst,
            igst_amount=igst,
            rounding_adjustment=rounding,
            amount=amount,
        )
        if note_type == "CREDIT":
            lines = [
                JournalLine(
                    _require_role(account_mapping, "receivables", "credit note"), credit=total
                ),
            ]
            if taxable > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "credit_note_adjustment", "credit note"),
                        debit=taxable,
                    )
                )
            if cgst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "cgst_payable", "credit note"), debit=cgst
                    )
                )
            if sgst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "sgst_payable", "credit note"), debit=sgst
                    )
                )
            if igst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "igst_payable", "credit note"), debit=igst
                    )
                )
            if rounding > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "rounding_loss", "credit note"),
                        debit=rounding,
                    )
                )
            elif rounding < 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "rounding_gain", "credit note"),
                        credit=-rounding,
                    )
                )
        else:
            lines = [
                JournalLine(
                    _require_role(account_mapping, "receivables", "debit note"), debit=total
                ),
            ]
            if taxable > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "debit_note_adjustment", "debit note"),
                        credit=taxable,
                    )
                )
            if cgst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "cgst_payable", "debit note"), credit=cgst
                    )
                )
            if sgst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "sgst_payable", "debit note"), credit=sgst
                    )
                )
            if igst > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "igst_payable", "debit note"), credit=igst
                    )
                )
            if rounding > 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "rounding_gain", "debit note"),
                        credit=rounding,
                    )
                )
            elif rounding < 0:
                lines.append(
                    JournalLine(
                        _require_role(account_mapping, "rounding_loss", "debit note"),
                        debit=-rounding,
                    )
                )
    return AccountingEngine().post(
        company_id=company_id,
        source_type="CREDIT_DEBIT_NOTE",
        source_id=note_id,
        idempotency_key=f"credit_debit_note:{note_id}",
        lines=lines,
    )
