import json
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
