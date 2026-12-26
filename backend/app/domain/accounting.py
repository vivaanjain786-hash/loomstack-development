from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID, uuid4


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
        if not self.lines:
            raise ValueError("A journal must contain at least two lines.")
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


def credit_debit_note_journal(
    *,
    company_id: UUID,
    note_id: UUID,
    note_type: str,
    amount: Decimal,
    account_mapping: Mapping[str, str],
) -> BalancedJournal:
    if amount <= 0:
        raise ValueError("Credit/debit note amount must be positive.")
    if note_type not in {"CREDIT", "DEBIT"}:
        raise ValueError("Note type must be CREDIT or DEBIT.")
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
    return AccountingEngine().post(
        company_id=company_id,
        source_type="CREDIT_DEBIT_NOTE",
        source_id=note_id,
        idempotency_key=f"credit_debit_note:{note_id}",
        lines=lines,
    )
