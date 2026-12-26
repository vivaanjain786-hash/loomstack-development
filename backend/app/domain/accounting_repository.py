from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.accounting import AccountingEngine, JournalLine


def _policy(connection: Connection, company_id: UUID, event_type: str):
    return connection.execute(
        text("""
            SELECT account_mapping FROM public.accounting_policy
            WHERE company_id=:company_id AND event_type=:event_type
        """),
        {"company_id": company_id, "event_type": event_type},
    ).scalar_one_or_none()


def _journal(connection: Connection, company_id: UUID, source_type: str, source_id: UUID):
    key = f"{source_type.lower()}:{source_id}"
    connection.execute(
        text("""
            INSERT INTO public.accounting_journal
              (journal_id, company_id, source_type, source_id, status, idempotency_key)
            VALUES (:id, :company_id, :source_type, :source_id, 'PENDING_POLICY', :key)
            ON CONFLICT (company_id, idempotency_key) DO NOTHING
        """),
        {
            "id": uuid4(),
            "company_id": company_id,
            "source_type": source_type,
            "source_id": source_id,
            "key": key,
        },
    )
    return (
        connection.execute(
            text("""
            SELECT journal_id, status FROM public.accounting_journal
            WHERE company_id=:company_id AND idempotency_key=:key FOR UPDATE
        """),
            {"company_id": company_id, "key": key},
        )
        .mappings()
        .one()
    )


def _post(
    connection: Connection,
    company_id: UUID,
    source_type: str,
    source_id: UUID,
    event_type: str,
    lines: list[tuple[str, Decimal, Decimal]],
):
    journal = _journal(connection, company_id, source_type, source_id)
    if journal["status"] == "POSTED":
        return "POSTED"
    account_mapping = _policy(connection, company_id, event_type)
    if not isinstance(account_mapping, dict):
        return "PENDING_POLICY"
    journal_lines = []
    for account_role, debit, credit in lines:
        amount = debit or credit
        if amount == 0:
            continue
        account_code = str(account_mapping.get(account_role, "")).strip()
        if not account_code:
            return "PENDING_POLICY"
        journal_lines.append(JournalLine(account_code, debit=debit, credit=credit))
    balanced = AccountingEngine().post(
        company_id=company_id,
        source_type=source_type,
        source_id=source_id,
        idempotency_key=f"{source_type.lower()}:{source_id}",
        lines=journal_lines,
    )
    for line_no, line in enumerate(balanced.lines, start=1):
        connection.execute(
            text("""
                INSERT INTO public.accounting_journal_line
                  (journal_line_id, company_id, journal_id, line_no, account_code, debit, credit)
                VALUES (:id, :company_id, :journal_id, :line_no, :account_code, :debit, :credit)
                ON CONFLICT (journal_id, line_no) DO NOTHING
            """),
            {
                "id": uuid4(),
                "company_id": company_id,
                "journal_id": journal["journal_id"],
                "line_no": line_no,
                "account_code": line.account_code,
                "debit": line.debit,
                "credit": line.credit,
            },
        )
    connection.execute(
        text("""
            UPDATE public.accounting_journal
            SET status='POSTED', debit_total=:debit, credit_total=:credit, posted_at=now()
            WHERE journal_id=:id AND company_id=:company_id AND status='PENDING_POLICY'
        """),
        {
            "debit": balanced.debit_total,
            "credit": balanced.credit_total,
            "id": journal["journal_id"],
            "company_id": company_id,
        },
    )
    return "POSTED"


def post_sales_invoice(connection: Connection, company_id: UUID, invoice_id: UUID):
    invoice = (
        connection.execute(
            text("""
            SELECT grand_total, taxable_total, tax_total, rounding_adjustment
            FROM public.sales_invoice WHERE invoice_id=:id AND company_id=:company_id
        """),
            {"id": invoice_id, "company_id": company_id},
        )
        .mappings()
        .one()
    )
    taxes = (
        connection.execute(
            text("""
            SELECT COALESCE(SUM((tax_components->>'CGST')::numeric), 0) AS cgst,
                   COALESCE(SUM((tax_components->>'SGST')::numeric), 0) AS sgst,
                   COALESCE(SUM((tax_components->>'IGST')::numeric), 0) AS igst
            FROM public.sales_invoice_line WHERE invoice_id=:id
        """),
            {"id": invoice_id},
        )
        .mappings()
        .one()
    )
    zero = Decimal("0")
    return _post(
        connection,
        company_id,
        "SALES_INVOICE",
        invoice_id,
        "SALES_INVOICE",
        [
            ("receivables", Decimal(str(invoice["grand_total"])), zero),
            ("revenue", zero, Decimal(str(invoice["taxable_total"]))),
            ("cgst_payable", zero, Decimal(str(taxes["cgst"]))),
            ("sgst_payable", zero, Decimal(str(taxes["sgst"]))),
            ("igst_payable", zero, Decimal(str(taxes["igst"]))),
            ("rounding_gain", zero, max(zero, Decimal(str(invoice["rounding_adjustment"])))),
        ],
    )


def post_customer_payment(connection: Connection, company_id: UUID, receipt_id: UUID):
    receipt = connection.execute(
        text("""
            SELECT amount FROM public.payment_receipt
            WHERE payment_receipt_id=:id AND company_id=:company_id
        """),
        {"id": receipt_id, "company_id": company_id},
    ).scalar_one()
    allocated = connection.execute(
        text("""
            SELECT COALESCE(SUM(amount), 0) FROM public.payment_allocation
            WHERE payment_receipt_id=:id AND company_id=:company_id AND reversed_at IS NULL
        """),
        {"id": receipt_id, "company_id": company_id},
    ).scalar_one()
    amount = Decimal(str(receipt))
    allocated_amount = Decimal(str(allocated))
    return _post(
        connection,
        company_id,
        "PAYMENT_RECEIPT",
        receipt_id,
        "CUSTOMER_PAYMENT",
        [
            ("bank", amount, Decimal("0")),
            ("receivables", Decimal("0"), allocated_amount),
            ("unapplied_receipts", Decimal("0"), amount - allocated_amount),
        ],
    )


def post_credit_debit_note(connection: Connection, company_id: UUID, note_id: UUID):
    note = (
        connection.execute(
            text("""
            SELECT note_type, amount
            FROM public.credit_debit_note
            WHERE note_id=:id AND company_id=:company_id AND status='APPROVED'
        """),
            {"id": note_id, "company_id": company_id},
        )
        .mappings()
        .one()
    )
    amount = Decimal(str(note["amount"]))
    if note["note_type"] == "CREDIT":
        lines = [
            ("revenue", amount, Decimal("0")),
            ("receivables", Decimal("0"), amount),
        ]
    else:
        lines = [
            ("receivables", amount, Decimal("0")),
            ("revenue", Decimal("0"), amount),
        ]
    event_type = f"{note['note_type']}_NOTE"
    return _post(
        connection,
        company_id,
        "CREDIT_DEBIT_NOTE",
        note_id,
        event_type,
        lines,
    )
