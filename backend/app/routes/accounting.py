import json
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.domain.accounting_repository import post_customer_payment, post_sales_invoice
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
}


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
    return jsonify(
        {
            "journal_id": str(reversal_id),
            "reversed_journal_id": str(journal_id),
            "reason": reason,
            "status": "POSTED",
            "replayed": False,
        }
    ), 201
