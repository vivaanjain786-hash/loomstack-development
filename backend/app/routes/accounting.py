import csv
import io
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from flask import Blueprint, Response, jsonify, request
from sqlalchemy import text

from app.domain.accounting_repository import (
    post_credit_debit_note,
    post_customer_payment,
    post_sales_invoice,
)
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_internal_company,
)

accounting_bp = Blueprint("accounting", __name__)

POLICY_ROLES = {
    "SALES_INVOICE": {
        "receivables",
        "revenue",
        "cgst_payable",
        "sgst_payable",
        "igst_payable",
        "rounding_gain",
    },
    "CUSTOMER_PAYMENT": {"bank", "receivables", "unapplied_receipts"},
    "CREDIT_NOTE": {"revenue", "receivables"},
    "DEBIT_NOTE": {"receivables", "revenue"},
}


# Canonical ledger endpoints; legacy routes still require migration.
def _canonical_context(capability):
    context = get_security_context()
    connection = get_db_connection()
    allowed = connection.execute(
        text("SELECT public.accounting_has_capability(:company, :capability)"),
        {"company": context.company_id, "capability": capability},
    ).scalar_one()
    return context, connection, allowed


def _denied():
    return jsonify(error={"code": "FORBIDDEN", "message": "Accounting capability required"}), 403


@accounting_bp.get("/accounting/v2/journals")
@require_internal_company
def canonical_journals():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text("""
            SELECT journal_id, accounting_date, voucher_type, source_key,
                   status, narration, created_by, approved_by, posted_by
            FROM public.journal_entry WHERE company_id=:company
            ORDER BY accounting_date DESC, journal_id LIMIT 200
        """),
        {"company": context.company_id},
    ).mappings()
    return jsonify([dict(row) for row in rows])


@accounting_bp.post("/accounting/v2/journals/<uuid:journal_id>/<action>")
@require_internal_company
def canonical_transition(journal_id, action):
    transitions = {
        "submit": ("DRAFT", "SUBMITTED", "DRAFT"),
        "approve": ("SUBMITTED", "APPROVED", "APPROVE"),
        "post": ("APPROVED", "POSTED", "POST"),
    }
    if action not in transitions:
        return jsonify(error={"code": "INVALID_ACTION", "message": "Unknown action"}), 400
    old, new, capability = transitions[action]
    context, connection, allowed = _canonical_context(capability)
    if action == "submit" and not allowed:
        _, _, allowed = _canonical_context("REVERSE")
    if not allowed:
        return _denied()
    row = connection.execute(
        text("""
            UPDATE public.journal_entry SET status=:new
            WHERE company_id=:company AND journal_id=:journal AND status=:old
            RETURNING journal_id, status
        """),
        {"company": context.company_id, "journal": journal_id, "old": old, "new": new},
    ).mappings().one_or_none()
    if row is None:
        return jsonify(error={
            "code": "INVALID_STATE", "message": "Journal unavailable for transition"
        }), 409
    return jsonify(dict(row))


@accounting_bp.post("/accounting/v2/journals/<uuid:journal_id>/request-reversal")
@require_internal_company
def canonical_reversal(journal_id):
    from uuid import UUID

    context, connection, allowed = _canonical_context("REVERSE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    try:
        period = UUID(str(payload.get("period_id")))
        accounting_date = date.fromisoformat(str(payload.get("accounting_date")))
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise ValueError("Missing reason")
    except (ValueError, TypeError):
        return jsonify(error={
            "code": "VALIDATION_ERROR", "message": "Period, date and reason required"
        }), 400
    reversal_id = connection.execute(
        text("SELECT public.request_journal_reversal(:company,:journal,:period,:day,:reason)"),
        {"company": context.company_id, "journal": journal_id, "period": period,
         "day": accounting_date, "reason": reason},
    ).scalar_one()
    return jsonify({"journal_id": str(reversal_id), "status": "DRAFT"}), 201


@accounting_bp.get("/accounting/journals")
@require_internal_company(permission=("accounting", "read"))
def list_accounting_journals():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT journal_id, source_type, source_id, status, debit_total,
                   credit_total, created_at, posted_at
            FROM public.accounting_journal WHERE company_id=:company_id
            ORDER BY created_at DESC
        """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    result = []
    for row in rows:
        entry = dict(row)
        entry["lines"] = [
            dict(line)
            for line in get_db_connection()
            .execute(
                text("""
                SELECT line_no, account_code, debit, credit
                FROM public.accounting_journal_line
                WHERE company_id=:company_id AND journal_id=:journal_id
                ORDER BY line_no
            """),
                {"company_id": context.company_id, "journal_id": row["journal_id"]},
            )
            .mappings()
        ]
        result.append(entry)
    return jsonify(result)


@accounting_bp.post("/accounting/policies/<event_type>")
@require_internal_company(permission=("accounting", "write"))
def set_accounting_policy(event_type):
    event_type = event_type.upper()
    required_roles = POLICY_ROLES.get(event_type)
    payload = request.get_json(silent=True) or {}
    account_mapping = payload.get("account_mapping")
    if required_roles is None or not isinstance(account_mapping, dict):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "A supported event type and account mapping are required",
            }
        ), 400
    normalized = {str(key): str(value).strip() for key, value in account_mapping.items()}
    if any(not normalized.get(role) for role in required_roles):
        return jsonify(
            error={
                "code": "ACCOUNT_MAPPING_INCOMPLETE",
                "message": "Every account role for this event type must be explicitly mapped",
            }
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    connection.execute(
        text("""
            INSERT INTO public.accounting_policy
              (policy_id, company_id, event_type, account_mapping, approved_by, approved_at)
            VALUES (:id, :company_id, :event_type, CAST(:mapping AS JSONB), :user_id, now())
            ON CONFLICT (company_id, event_type) DO UPDATE SET
              account_mapping=EXCLUDED.account_mapping,
              approved_by=EXCLUDED.approved_by,
              approved_at=EXCLUDED.approved_at
        """),
        {
            "id": uuid4(),
            "company_id": context.company_id,
            "event_type": event_type,
            "mapping": json.dumps(normalized),
            "user_id": context.user_id,
        },
    )
    return jsonify({"event_type": event_type, "account_mapping": normalized, "status": "APPROVED"})


@accounting_bp.post("/accounting/post-pending")
@require_internal_company(permission=("accounting", "write"))
def post_pending_accounting():
    context = get_security_context()
    connection = get_db_connection()
    pending = connection.execute(
        text("""
            SELECT journal_id, source_type, source_id FROM public.accounting_journal
            WHERE company_id=:company_id AND status='PENDING_POLICY'
            ORDER BY created_at FOR UPDATE
        """),
        {"company_id": context.company_id},
    ).mappings()
    updated = []
    for row in pending:
        if row["source_type"] == "SALES_INVOICE":
            status = post_sales_invoice(connection, context.company_id, row["source_id"])
        elif row["source_type"] == "PAYMENT_RECEIPT":
            status = post_customer_payment(connection, context.company_id, row["source_id"])
        elif row["source_type"] == "CREDIT_DEBIT_NOTE":
            status = post_credit_debit_note(connection, context.company_id, row["source_id"])
        else:
            status = "UNSUPPORTED_SOURCE"
        updated.append({"journal_id": str(row["journal_id"]), "status": status})
    return jsonify({"updated": updated})


@accounting_bp.get("/accounting/accounts")
@require_internal_company(permission=("accounting", "read"))
def list_accounting_accounts():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT account_id, account_code, account_name, account_type,
                   balance_nature, active, created_at
            FROM public.accounting_account
            WHERE company_id=:company_id
            ORDER BY account_code
            """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    result = []
    for row in rows:
        item = dict(row)
        if hasattr(item["created_at"], "isoformat"):
            item["created_at"] = item["created_at"].isoformat()
        result.append(item)
    return jsonify(result)


@accounting_bp.post("/accounting/accounts")
@require_internal_company(permission=("accounting", "write"))
def create_accounting_account():
    payload = request.get_json(silent=True) or {}
    account_code = str(payload.get("account_code", "")).strip()
    account_name = str(payload.get("account_name", "")).strip()
    account_type = str(payload.get("account_type", "")).strip().upper()
    balance_nature = str(payload.get("balance_nature", "")).strip().upper()
    if not account_code or not account_name:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "account_code and account_name are required",
            }
        ), 400
    if account_type not in {"ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE"}:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid account_type"}), 400
    if balance_nature not in {"DEBIT", "CREDIT"}:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid balance_nature"}), 400

    context = get_security_context()
    account_id = uuid4()
    existing = get_db_connection().execute(
        text("""
            SELECT account_id FROM public.accounting_account
            WHERE company_id=:company_id AND account_code=:account_code
        """),
        {"company_id": context.company_id, "account_code": account_code},
    ).scalar_one_or_none()
    if existing is not None:
        return jsonify(
            error={"code": "ACCOUNT_CODE_EXISTS", "message": "Account code already exists"}
        ), 409
    get_db_connection().execute(
        text("""
            INSERT INTO public.accounting_account
              (account_id, company_id, account_code, account_name, account_type,
               balance_nature, active)
            VALUES
              (:account_id, :company_id, :account_code, :account_name, :account_type,
               :balance_nature, TRUE)
        """),
        {
            "account_id": account_id,
            "company_id": context.company_id,
            "account_code": account_code,
            "account_name": account_name,
            "account_type": account_type,
            "balance_nature": balance_nature,
        },
    )
    return jsonify(
        {
            "account_id": str(account_id),
            "account_code": account_code,
            "account_name": account_name,
            "account_type": account_type,
            "balance_nature": balance_nature,
            "active": True,
        }
    ), 201


@accounting_bp.get("/accounting/trial-balance")
@require_internal_company(permission=("accounting", "read"))
def accounting_trial_balance():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT l.account_code,
                   SUM(l.debit) AS debit,
                   SUM(l.credit) AS credit
            FROM public.accounting_journal_line l
            JOIN public.accounting_journal j
              ON j.company_id=l.company_id AND j.journal_id=l.journal_id
            WHERE l.company_id=:company_id AND j.status='POSTED'
            GROUP BY l.account_code
            HAVING SUM(l.debit) <> 0 OR SUM(l.credit) <> 0
            ORDER BY l.account_code
            """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    balances = []
    debit_total = Decimal("0")
    credit_total = Decimal("0")
    for row in rows:
        debit = Decimal(str(row["debit"]))
        credit = Decimal(str(row["credit"]))
        debit_total += debit
        credit_total += credit
        balances.append(
            {
                "account_code": row["account_code"],
                "debit": str(debit),
                "credit": str(credit),
            }
        )
    return jsonify(
        {
            "accounts": balances,
            "debit_total": str(debit_total),
            "credit_total": str(credit_total),
            "balanced": debit_total == credit_total,
        }
    )


@accounting_bp.post("/accounting/journals/<uuid:journal_id>/reverse")
@require_internal_company(permission=("accounting", "approve"))
def reverse_accounting_journal(journal_id):
    payload = request.get_json(silent=True) or {}
    reason = str(payload.get("reason", "")).strip()
    if not reason:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "A reversal reason is required"}
        ), 400

    context = get_security_context()
    connection = get_db_connection()
    original = (
        connection.execute(
            text("""
            SELECT journal_id, status, source_type, source_id, debit_total, credit_total
            FROM public.accounting_journal
            WHERE company_id=:company_id AND journal_id=:journal_id
            """),
            {"company_id": context.company_id, "journal_id": journal_id},
        )
        .mappings()
        .one_or_none()
    )
    if original is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Journal not found"}), 404
    if original["status"] != "POSTED":
        return jsonify(
            error={"code": "INVALID_STATUS", "message": "Only posted journals can be reversed"}
        ), 409

    idempotency_key = f"reversal:{journal_id}"
    existing = (
        connection.execute(
            text("""
            SELECT journal_id FROM public.accounting_journal
            WHERE company_id=:company_id AND idempotency_key=:idempotency_key
            """),
            {"company_id": context.company_id, "idempotency_key": idempotency_key},
        )
        .scalar_one_or_none()
    )
    if existing is not None:
        return jsonify(
            {"journal_id": str(existing), "status": "POSTED", "replayed": True}
        )

    reversal_id = uuid4()
    debit_total = Decimal(str(original["debit_total"]))
    credit_total = Decimal(str(original["credit_total"]))
    connection.execute(
        text("""
        INSERT INTO public.accounting_journal
          (journal_id, company_id, source_type, source_id, status, idempotency_key,
           debit_total, credit_total, posted_at)
        VALUES
          (:journal_id, :company_id, 'REVERSAL', :source_id, 'POSTED',
           :idempotency_key, :debit_total, :credit_total, now())
        """),
        {
            "journal_id": reversal_id,
            "company_id": context.company_id,
            "source_id": original["source_id"],
            "idempotency_key": idempotency_key,
            "debit_total": debit_total,
            "credit_total": credit_total,
        },
    )
    lines = connection.execute(
        text("""
        SELECT line_no, account_code, debit, credit
        FROM public.accounting_journal_line
        WHERE company_id=:company_id AND journal_id=:journal_id
        ORDER BY line_no
        """),
        {"company_id": context.company_id, "journal_id": journal_id},
    ).mappings()
    for line in lines:
        connection.execute(
            text("""
            INSERT INTO public.accounting_journal_line
              (journal_line_id, company_id, journal_id, line_no, account_code, debit, credit)
            VALUES
              (:line_id, :company_id, :journal_id, :line_no, :account_code, :debit, :credit)
            """),
            {
                "line_id": uuid4(),
                "company_id": context.company_id,
                "journal_id": reversal_id,
                "line_no": line["line_no"],
                "account_code": line["account_code"],
                "debit": Decimal(str(line["credit"])),
                "credit": Decimal(str(line["debit"])),
            },
        )
    connection.execute(
        text("""
        UPDATE public.accounting_journal
        SET reversed_at=now(), reversal_id=:reversal_id, reversal_reason=:reason
        WHERE journal_id=:journal_id AND company_id=:company_id
        """),
        {
            "reversal_id": reversal_id,
            "reason": reason,
            "journal_id": journal_id,
            "company_id": context.company_id,
        },
    )
    return jsonify(
        {
            "journal_id": str(reversal_id),
            "reversed_journal_id": str(journal_id),
            "reason": reason,
            "status": "POSTED",
            "replayed": False,
        }
    ), 201


@accounting_bp.post("/accounting/journals/manual")
@require_internal_company(permission=("accounting", "write"))
def post_manual_journal():
    payload = request.get_json(silent=True) or {}
    lines = payload.get("lines")
    description = str(payload.get("description", "")).strip()
    idempotency_key = str(payload.get("idempotency_key", "")).strip()
    if not description or not idempotency_key:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "description and idempotency_key are required",
            }
        ), 400
    if not isinstance(lines, list) or len(lines) < 2:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "At least two journal lines are required"}
        ), 400

    journal_lines = []
    debit_total = Decimal("0")
    credit_total = Decimal("0")
    for line in lines:
        if not isinstance(line, dict):
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Lines must be objects"}
            ), 400
        account_code = str(line.get("account_code", "")).strip()
        try:
            debit = Decimal(str(line.get("debit", "0")))
            credit = Decimal(str(line.get("credit", "0")))
        except (InvalidOperation, TypeError, ValueError):
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Invalid journal amount"}
            ), 400
        if not account_code or debit < 0 or credit < 0 or (debit > 0) == (credit > 0):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": (
                        "Each line needs an account and exactly one positive debit or credit"
                    ),
                }
            ), 400
        debit_total += debit
        credit_total += credit
        journal_lines.append(
            {
                "account_code": account_code,
                "debit": debit,
                "credit": credit,
            }
        )
    if debit_total != credit_total:
        return jsonify(
            error={"code": "UNBALANCED_JOURNAL", "message": "Journal debits and credits differ"}
        ), 400

    context = get_security_context()
    connection = get_db_connection()
    existing = connection.execute(
        text("""
        SELECT journal_id, status FROM public.accounting_journal
        WHERE company_id=:company_id AND idempotency_key=:idempotency_key
        """),
        {"company_id": context.company_id, "idempotency_key": idempotency_key},
    ).mappings().one_or_none()
    if existing is not None:
        return jsonify(
            {
                "journal_id": str(existing["journal_id"]),
                "status": existing["status"],
                "replayed": True,
            }
        )

    source_id = uuid4()
    journal_id = uuid4()
    connection.execute(
        text("""
        INSERT INTO public.accounting_journal
          (journal_id, company_id, source_type, source_id, status, idempotency_key,
           debit_total, credit_total, posted_at, description)
        VALUES
          (:journal_id, :company_id, 'MANUAL_JOURNAL', :source_id, 'POSTED',
           :idempotency_key, :debit_total, :credit_total, now(), :description)
        """),
        {
            "journal_id": journal_id,
            "company_id": context.company_id,
            "source_id": source_id,
            "idempotency_key": idempotency_key,
            "debit_total": debit_total,
            "credit_total": credit_total,
            "description": description,
        },
    )
    for line_no, line in enumerate(journal_lines, start=1):
        connection.execute(
            text("""
            INSERT INTO public.accounting_journal_line
              (journal_line_id, company_id, journal_id, line_no, account_code, debit, credit)
            VALUES
              (:line_id, :company_id, :journal_id, :line_no, :account_code, :debit, :credit)
            """),
            {
                "line_id": uuid4(),
                "company_id": context.company_id,
                "journal_id": journal_id,
                "line_no": line_no,
                "account_code": line["account_code"],
                "debit": line["debit"],
                "credit": line["credit"],
            },
        )
    return jsonify(
        {
            "journal_id": str(journal_id),
            "status": "POSTED",
            "description": description,
            "debit_total": str(debit_total),
            "credit_total": str(credit_total),
        }
    ), 201


@accounting_bp.post("/accounting/periods")
@require_internal_company(permission=("accounting", "write"))
def open_accounting_period():
    payload = request.get_json(silent=True) or {}
    financial_year = str(payload.get("financial_year", "")).strip()
    try:
        period_start = date.fromisoformat(str(payload.get("period_start", "")))
        period_end = date.fromisoformat(str(payload.get("period_end", "")))
    except ValueError:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "period_start and period_end must be ISO dates",
            }
        ), 400
    if not financial_year or period_end < period_start:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Invalid financial-year period"}
        ), 400

    context = get_security_context()
    connection = get_db_connection()
    existing = connection.execute(
        text("""
        SELECT period_id, status FROM public.accounting_period
        WHERE company_id=:company_id AND financial_year=:financial_year
        """),
        {"company_id": context.company_id, "financial_year": financial_year},
    ).mappings().one_or_none()
    if existing is not None:
        return jsonify(
            {
                "period_id": str(existing["period_id"]),
                "financial_year": financial_year,
                "status": existing["status"],
                "replayed": True,
            }
        )
    period_id = uuid4()
    connection.execute(
        text("""
        INSERT INTO public.accounting_period
          (period_id, company_id, financial_year, period_start, period_end, status)
        VALUES
          (:period_id, :company_id, :financial_year, :period_start, :period_end, 'OPEN')
        """),
        {
            "period_id": period_id,
            "company_id": context.company_id,
            "financial_year": financial_year,
            "period_start": period_start,
            "period_end": period_end,
        },
    )
    return jsonify(
        {
            "period_id": str(period_id),
            "financial_year": financial_year,
            "status": "OPEN",
        }
    ), 201


@accounting_bp.post("/accounting/periods/<financial_year>/close")
@require_internal_company(permission=("accounting", "approve"))
def close_accounting_period(financial_year):
    context = get_security_context()
    connection = get_db_connection()
    period = connection.execute(
        text("""
        SELECT period_id, status FROM public.accounting_period
        WHERE company_id=:company_id AND financial_year=:financial_year
        """),
        {"company_id": context.company_id, "financial_year": financial_year},
    ).mappings().one_or_none()
    if period is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Accounting period not found"}), 404
    if period["status"] != "OPEN":
        return jsonify(
            error={"code": "ALREADY_CLOSED", "message": "Accounting period is already closed"}
        ), 409
    pending = connection.execute(
        text("""
        SELECT COUNT(*) FROM public.accounting_journal
        WHERE company_id=:company_id AND status='PENDING_POLICY'
        """),
        {"company_id": context.company_id},
    ).scalar_one()
    if pending:
        return jsonify(
            error={
                "code": "PENDING_JOURNAL_BLOCK",
                "message": f"{pending} pending journal(s) must be posted or resolved",
            }
        ), 409
    trial = connection.execute(
        text("""
        SELECT COALESCE(SUM(l.debit), 0) AS debit,
               COALESCE(SUM(l.credit), 0) AS credit
        FROM public.accounting_journal_line l
        JOIN public.accounting_journal j
          ON j.company_id=l.company_id AND j.journal_id=l.journal_id
        WHERE l.company_id=:company_id AND j.status='POSTED'
        """),
        {"company_id": context.company_id},
    ).mappings().one()
    debit_total = Decimal(str(trial["debit"]))
    credit_total = Decimal(str(trial["credit"]))
    if debit_total != credit_total:
        return jsonify(
            error={"code": "UNBALANCED_LEDGER", "message": "Trial balance is not balanced"}
        ), 409
    connection.execute(
        text("""
        UPDATE public.accounting_period
        SET status='CLOSED', closed_at=now(), closed_by=:user_id
        WHERE period_id=:period_id AND company_id=:company_id
        """),
        {
            "period_id": period["period_id"],
            "company_id": context.company_id,
            "user_id": context.user_id,
        },
    )
    return jsonify({"financial_year": financial_year, "status": "CLOSED"})


@accounting_bp.get("/accounting/profit-and-loss")
@require_internal_company(permission=("accounting", "read"))
def profit_and_loss():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT a.account_type, l.account_code, a.account_name,
                   SUM(l.debit) AS debit, SUM(l.credit) AS credit
            FROM public.accounting_journal_line l
            JOIN public.accounting_journal j
              ON j.company_id=l.company_id AND j.journal_id=l.journal_id
            JOIN public.accounting_account a
              ON a.company_id=l.company_id AND a.account_code=l.account_code
            WHERE l.company_id=:company_id
              AND j.status='POSTED'
              AND a.account_type IN ('INCOME', 'EXPENSE')
            GROUP BY a.account_type, l.account_code, a.account_name
            ORDER BY a.account_type, l.account_code
            """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    income = []
    expense = []
    income_total = Decimal("0")
    expense_total = Decimal("0")
    for row in rows:
        debit = Decimal(str(row["debit"]))
        credit = Decimal(str(row["credit"]))
        item = {
            "account_code": row["account_code"],
            "account_name": row["account_name"],
            "debit": str(debit),
            "credit": str(credit),
            "net": str(credit - debit if row["account_type"] == "INCOME" else debit - credit),
        }
        if row["account_type"] == "INCOME":
            income.append(item)
            income_total += credit - debit
        else:
            expense.append(item)
            expense_total += debit - credit
    return jsonify(
        {
            "income": income,
            "expenses": expense,
            "income_total": str(income_total),
            "expense_total": str(expense_total),
            "net_profit": str(income_total - expense_total),
        }
    )


@accounting_bp.get("/accounting/balance-sheet")
@require_internal_company(permission=("accounting", "read"))
def balance_sheet():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT a.account_type, l.account_code, a.account_name,
                   SUM(l.debit) AS debit, SUM(l.credit) AS credit
            FROM public.accounting_journal_line l
            JOIN public.accounting_journal j
              ON j.company_id=l.company_id AND j.journal_id=l.journal_id
            JOIN public.accounting_account a
              ON a.company_id=l.company_id AND a.account_code=l.account_code
            WHERE l.company_id=:company_id
              AND j.status='POSTED'
              AND a.account_type IN ('ASSET', 'LIABILITY', 'EQUITY')
            GROUP BY a.account_type, l.account_code, a.account_name
            ORDER BY a.account_type, l.account_code
            """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    report = {"ASSET": [], "LIABILITY": [], "EQUITY": []}
    totals = {key: Decimal("0") for key in report}
    for row in rows:
        debit = Decimal(str(row["debit"]))
        credit = Decimal(str(row["credit"]))
        net = debit - credit if row["account_type"] in {"ASSET", "EXPENSE"} else credit - debit
        totals[row["account_type"]] += net
        report[row["account_type"]].append(
            {
                "account_code": row["account_code"],
                "account_name": row["account_name"],
                "net": str(net),
            }
        )
    return jsonify(
        {
            "assets": report["ASSET"],
            "liabilities": report["LIABILITY"],
            "equity": report["EQUITY"],
            "asset_total": str(totals["ASSET"]),
            "liability_total": str(totals["LIABILITY"]),
            "equity_total": str(totals["EQUITY"]),
            "balanced": totals["ASSET"] == totals["LIABILITY"] + totals["EQUITY"],
        }
    )


@accounting_bp.get("/accounting/cash-flow")
@require_internal_company(permission=("accounting", "read"))
def cash_flow():
    context = get_security_context()
    policy = get_db_connection().execute(
        text("""
        SELECT account_mapping FROM public.accounting_policy
        WHERE company_id=:company_id AND event_type='CUSTOMER_PAYMENT'
        """),
        {"company_id": context.company_id},
    ).scalar_one_or_none()
    bank_code = policy.get("bank") if isinstance(policy, dict) else None
    if not bank_code:
        return jsonify(
            {
                "bank_account_code": None,
                "inflows": "0",
                "outflows": "0",
                "net": "0",
                "configured": False,
            }
        )
    row = get_db_connection().execute(
        text("""
        SELECT COALESCE(SUM(l.debit), 0) AS inflows,
               COALESCE(SUM(l.credit), 0) AS outflows
        FROM public.accounting_journal_line l
        JOIN public.accounting_journal j
          ON j.company_id=l.company_id AND j.journal_id=l.journal_id
        WHERE l.company_id=:company_id
          AND l.account_code=:bank_code
          AND j.status='POSTED'
        """),
        {"company_id": context.company_id, "bank_code": bank_code},
    ).mappings().one()
    inflows = Decimal(str(row["inflows"]))
    outflows = Decimal(str(row["outflows"]))
    return jsonify(
        {
            "bank_account_code": bank_code,
            "inflows": str(inflows),
            "outflows": str(outflows),
            "net": str(inflows - outflows),
            "configured": True,
        }
    )


@accounting_bp.get("/accounting/general-ledger")
@require_internal_company(permission=("accounting", "read"))
def general_ledger():
    context = get_security_context()
    account_code = str(request.args.get("account_code", "")).strip()
    params = {"company_id": context.company_id}
    account_filter = ""
    if account_code:
        account_filter = "AND l.account_code=:account_code"
        params["account_code"] = account_code
    rows = get_db_connection().execute(
        text(f"""
        SELECT j.journal_id, j.created_at, j.source_type, j.source_id,
               l.line_no, l.account_code, l.debit, l.credit
        FROM public.accounting_journal j
        JOIN public.accounting_journal_line l
          ON l.company_id=j.company_id AND l.journal_id=j.journal_id
        WHERE j.company_id=:company_id
          AND j.status='POSTED'
          {account_filter}
        ORDER BY j.created_at, j.journal_id, l.line_no
        """),
        params,
    ).mappings()
    result = []
    for row in rows:
        item = dict(row)
        item["created_at"] = item["created_at"].isoformat()
        item["journal_id"] = str(item["journal_id"])
        item["source_id"] = str(item["source_id"])
        result.append(item)
    return jsonify(result)


@accounting_bp.get("/accounting/export")
@require_internal_company(permission=("accounting", "read"))
def export_accounting():
    context = get_security_context()
    rows = get_db_connection().execute(
        text("""
        SELECT j.journal_id, j.source_type, j.source_id, j.status,
               j.created_at, j.posted_at, l.line_no, l.account_code, l.debit, l.credit
        FROM public.accounting_journal j
        JOIN public.accounting_journal_line l
          ON l.company_id=j.company_id AND l.journal_id=j.journal_id
        WHERE j.company_id=:company_id
        ORDER BY j.created_at, j.journal_id, l.line_no
        """),
        {"company_id": context.company_id},
    ).mappings()
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow([
        "journal_id", "source_type", "source_id", "status", "created_at", "posted_at",
        "line_no", "account_code", "debit", "credit",
    ])
    for row in rows:
        writer.writerow([
            row["journal_id"], row["source_type"], row["source_id"], row["status"],
            row["created_at"], row["posted_at"], row["line_no"],
            row["account_code"], row["debit"], row["credit"],
        ])
    return Response(
        stream.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=loomstack-accounting.csv"},
    )

@accounting_bp.get("/accounting/v2/accounts")
@require_internal_company
def canonical_accounts():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(text("""
        SELECT a.account_id,a.code AS account_code,a.name AS account_name,
               g.classification AS account_type,a.normal_side AS balance_nature,a.active
        FROM public.ledger_account a JOIN public.account_group g USING(company_id,group_id)
        WHERE a.company_id=:company ORDER BY a.code
    """), {"company": context.company_id}).mappings()
    return jsonify([dict(row) for row in rows])


@accounting_bp.get("/accounting/v2/periods")
@require_internal_company
def canonical_periods():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(text("""
        SELECT period_id,year_id,starts_on,ends_on,status
        FROM public.accounting_period WHERE company_id=:company ORDER BY starts_on DESC
    """), {"company": context.company_id}).mappings()
    return jsonify([dict(row) for row in rows])


@accounting_bp.get("/accounting/v2/trial-balance")
@require_internal_company
def canonical_trial_balance():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(text("""
        SELECT a.code AS account_code,a.name AS account_name,
               sum(l.debit) AS debit,sum(l.credit) AS credit
        FROM public.journal_entry_line l
        JOIN public.journal_entry j USING(company_id,journal_id)
        JOIN public.ledger_account a USING(company_id,account_id)
        WHERE l.company_id=:company AND j.status='POSTED'
        GROUP BY a.code,a.name ORDER BY a.code
    """), {"company": context.company_id}).mappings()
    accounts = [dict(row) for row in rows]
    debit = sum((row["debit"] for row in accounts), Decimal("0"))
    credit = sum((row["credit"] for row in accounts), Decimal("0"))
    return jsonify(accounts=accounts,debit_total=str(debit),credit_total=str(credit),
                   balanced=debit == credit)


@accounting_bp.post("/accounting/v2/journals")
@require_internal_company
def canonical_create_draft():
    from uuid import UUID

    context, connection, allowed = _canonical_context("DRAFT")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    try:
        period = UUID(str(payload["period_id"]))
        day = date.fromisoformat(str(payload["accounting_date"]))
        key = str(payload["idempotency_key"]).strip()
        if not key or len(key) > 128:
            raise ValueError("Invalid key")
        lines = []
        for item in payload["lines"]:
            account = UUID(str(item["account_id"]))
            debit = Decimal(str(item.get("debit", 0)))
            credit = Decimal(str(item.get("credit", 0)))
            if not debit.is_finite() or not credit.is_finite():
                raise ValueError("Invalid amount")
            if debit < 0 or credit < 0 or (debit > 0) == (credit > 0):
                raise ValueError("Invalid line")
            if debit != debit.quantize(Decimal(".01")) or credit != credit.quantize(Decimal(".01")):
                raise ValueError("Invalid precision")
            lines.append((account, debit, credit))
        if len(lines) < 2 or len(lines) > 500:
            raise ValueError("Invalid line count")
        if sum(x[1] for x in lines) != sum(x[2] for x in lines):
            raise ValueError("Unbalanced")
    except (KeyError, ValueError, TypeError, AttributeError, InvalidOperation):
        return jsonify(error={
            "code": "VALIDATION_ERROR",
            "message": "Valid period, date, key and balanced lines required"
        }), 400
    journal = connection.execute(text("""
        INSERT INTO public.journal_entry(
            company_id,period_id,accounting_date,voucher_type,source_key,origin,narration)
        VALUES (:company,:period,:day,'MANUAL',:key,'NATIVE',:narration)
        ON CONFLICT(company_id,source_key) DO NOTHING RETURNING journal_id
    """), {"company": context.company_id,"period":period,"day":day,
           "key":"manual:"+key,
           "narration":str(payload.get("narration") or "")}).scalar_one_or_none()
    if journal is None:
        return jsonify(error={"code":"DUPLICATE_KEY","message":"Journal key already exists"}),409
    for number, (account,debit,credit) in enumerate(lines,1):
        connection.execute(text("""
            INSERT INTO public.journal_entry_line(
                company_id,journal_id,line_no,account_id,debit,credit)
            VALUES (:company,:journal,:number,:account,:debit,:credit)
        """), {"company":context.company_id,"journal":journal,"number":number,
               "account":account,"debit":debit,"credit":credit})
    return jsonify(journal_id=str(journal),status="DRAFT"),201



def _canonical_outstanding(kind):
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    # Identifiers are selected exclusively from fixed server-side constants.
    table, allocation, item, invoice = {
        "receivable": (
            "accounting_receivable", "receivable_allocation", "receivable_id", "invoice_id"
        ),
        "payable": (
            "accounting_payable", "payable_allocation", "payable_id", "supplier_invoice_id"
        ),
    }[kind]
    rows = connection.execute(text(f"""
        SELECT s.{item},s.{invoice},s.journal_id,s.due_date,s.original_amount,
               COALESCE(a.allocated,0) AS allocated_amount,
               s.original_amount-COALESCE(a.allocated,0) AS outstanding_amount
        FROM public.{table} s
        JOIN public.journal_entry j USING(company_id,journal_id)
        LEFT JOIN (
            SELECT company_id,{item},SUM(amount) AS allocated
            FROM public.{allocation} WHERE company_id=:company
            GROUP BY company_id,{item}
        ) a USING(company_id,{item})
        WHERE s.company_id=:company AND j.status='POSTED'
        ORDER BY s.due_date NULLS LAST,s.{item}
    """), {"company": context.company_id}).mappings()
    return jsonify([dict(row) for row in rows])


@accounting_bp.get("/accounting/v2/receivables")
@require_internal_company
def canonical_receivables():
    return _canonical_outstanding("receivable")


@accounting_bp.get("/accounting/v2/payables")
@require_internal_company
def canonical_payables():
    return _canonical_outstanding("payable")


@accounting_bp.get("/accounting/v2/sources")
@require_internal_company
def canonical_sources():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(text("""
        SELECT q.source_type,q.source_id,q.queued_at,q.journal_id,j.status
        FROM public.accounting_source_queue q
        LEFT JOIN public.journal_entry j USING(company_id,journal_id)
        WHERE q.company_id=:company ORDER BY q.queued_at,q.source_id LIMIT 200
    """), {"company": context.company_id}).mappings()
    return jsonify([dict(row) for row in rows])


@accounting_bp.post("/accounting/v2/sources/<kind>/<uuid:source_id>/generate")
@require_internal_company
def canonical_generate_source(kind, source_id):
    context, connection, allowed = _canonical_context("DRAFT")
    if not allowed:
        return _denied()
    if kind not in {"SALES_INVOICE", "SUPPLIER_INVOICE", "PAYMENT_RECEIPT"}:
        return jsonify(error={"code": "INVALID_SOURCE_TYPE"}), 400
    from sqlalchemy.exc import DBAPIError

    try:
        with connection.begin_nested():
            if kind == "PAYMENT_RECEIPT":
                statement = text("SELECT public.generate_payment_journal(:company,:source)")
            else:
                statement = text("SELECT public.generate_invoice_journal(:company,:kind,:source)")
            journal = connection.execute(
                statement, {"company": context.company_id, "kind": kind, "source": source_id}
            ).scalar_one()
    except DBAPIError:
        return jsonify(error={"code": "GENERATION_BLOCKED",
                              "message": "Check source, period and account mappings"}), 409
    return jsonify(journal_id=str(journal)), 200
