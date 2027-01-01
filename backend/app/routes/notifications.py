"""Company-scoped business email notification routes (live Gmail API + idempotency).

Security guarantees:
  - Strict tenant & company isolation via @require_internal_company and RLS.
  - Deduplicates sends using (company_id, idempotency_key) in email_dispatch_log.
  - Never sends unapproved cross-company documents.
  - Never logs or stores OTPs, OAuth tokens, or raw message bodies.
"""

from __future__ import annotations

from uuid import UUID

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text

from app.domain.email_templates import SUPPORTED_EMAIL_TEMPLATES, render_email_template
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_internal_company,
)
from integrations.gmail_sender import (
    GmailSenderError,
    gmail_sender_readiness,
    send_gmail_email,
)

notifications_bp = Blueprint("notifications", __name__)

_DOCUMENT_TEMPLATES = frozenset(
    {
        "customer_welcome",
        "customer_invitation",
        "sales_invoice",
        "payment_receipt",
        "payment_reminder",
        "order_confirmation",
        "dispatch_notification",
        "credit_debit_note",
        "account_statement",
    }
)


def _error(code: str, message: str, status: int):
    return jsonify(error={"code": code, "message": message}), status


@notifications_bp.get("/notifications/email/templates")
@require_internal_company
def list_email_templates():
    return jsonify({"templates": list(SUPPORTED_EMAIL_TEMPLATES)}), 200


@notifications_bp.get("/notifications/email/status")
@require_internal_company
def email_provider_status():
    context = get_security_context()
    connection = get_db_connection()
    company_row = (
        connection.execute(
            text(
                "SELECT company_code, display_name FROM public.company "
                "WHERE company_id = :company_id"
            ),
            {"company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    company_code = company_row["company_code"] if company_row else None
    readiness = gmail_sender_readiness(
        current_app.config,
        company_code=company_code,
        company_id=str(context.company_id),
    )
    return jsonify(
        {
            "company_id": str(context.company_id),
            "company_code": company_code,
            **readiness,
        }
    ), 200


@notifications_bp.get("/notifications/email/log")
@require_internal_company(permission=("customers", "read"))
def list_email_dispatch_log():
    context = get_security_context()
    connection = get_db_connection()
    limit = min(max(int(request.args.get("limit", 50)), 1), 200)
    rows = connection.execute(
        text(
            """
            SELECT dispatch_id, template_key, recipient_email, sender_email,
                   entity_type, entity_id, idempotency_key, provider_mode,
                   status, provider_message_id, error_code, created_at
            FROM public.email_dispatch_log
            WHERE company_id = :company_id
            ORDER BY created_at DESC
            LIMIT :limit
            """
        ),
        {"company_id": context.company_id, "limit": limit},
    ).mappings()
    return jsonify(
        [
            {
                k: (
                    v.isoformat()
                    if hasattr(v, "isoformat")
                    else str(v)
                    if isinstance(v, UUID)
                    else v
                )
                for k, v in dict(r).items()
            }
            for r in rows
        ]
    ), 200


@notifications_bp.post("/notifications/email/send-document")
@require_internal_company(permission=("customers", "write"))
def send_document_email():
    payload = request.get_json(silent=True) or {}
    template_key = str(payload.get("template_key", "")).strip().lower()
    recipient = str(payload.get("recipient_email", "")).strip().lower()
    idempotency_key = (
        str(request.headers.get("Idempotency-Key") or payload.get("idempotency_key") or "")
        .strip()
    )
    doc_context = payload.get("context") if isinstance(payload.get("context"), dict) else {}

    if template_key not in _DOCUMENT_TEMPLATES:
        return _error(
            "VALIDATION_ERROR",
            f"Unsupported document email template: {template_key!r}.",
            400,
        )
    if not recipient or "@" not in recipient:
        return _error("VALIDATION_ERROR", "A valid recipient_email is required.", 400)
    if not idempotency_key:
        return _error("VALIDATION_ERROR", "An idempotency_key is required.", 400)

    context = get_security_context()
    connection = get_db_connection()

    existing = (
        connection.execute(
            text(
                """
                SELECT dispatch_id, status, provider_message_id, provider_mode
                FROM public.email_dispatch_log
                WHERE company_id = :company_id AND idempotency_key = :key
                """
            ),
            {"company_id": context.company_id, "key": idempotency_key},
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        return jsonify(
            {
                "duplicate": True,
                "dispatch_id": str(existing["dispatch_id"]),
                "status": existing["status"],
                "provider_mode": existing["provider_mode"],
                "provider_message_id": existing["provider_message_id"],
            }
        ), 200

    company_row = (
        connection.execute(
            text(
                "SELECT company_code, display_name FROM public.company "
                "WHERE company_id = :company_id"
            ),
            {"company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    company_code = company_row["company_code"] if company_row else None
    company_name = (
        str(company_row["display_name"])
        if company_row and company_row["display_name"]
        else str(current_app.config.get("GMAIL_SENDER_NAME") or "Meghaji & Co.")
    )

    entity_type = str(payload.get("entity_type") or "").strip() or None
    entity_id_raw = str(payload.get("entity_id") or "").strip()
    entity_id = None
    if entity_id_raw:
        try:
            entity_id = UUID(entity_id_raw)
        except ValueError:
            return _error("VALIDATION_ERROR", "Invalid entity_id UUID.", 400)

    # Verify cross-tenant ownership when entity references a known company document.
    if entity_type and entity_id is not None:
        check_sql_map = {
            "SALES_INVOICE": (
                "SELECT 1 FROM public.sales_invoice "
                "WHERE company_id = :cid AND invoice_id = :eid"
            ),
            "PAYMENT_RECEIPT": (
                "SELECT 1 FROM public.payment_receipt "
                "WHERE company_id = :cid AND payment_receipt_id = :eid"
            ),
            "CREDIT_DEBIT_NOTE": (
                "SELECT 1 FROM public.credit_debit_note "
                "WHERE company_id = :cid AND note_id = :eid AND status = 'APPROVED'"
            ),
            "SALES_ORDER": (
                "SELECT 1 FROM public.sales_order "
                "WHERE company_id = :cid AND sales_order_id = :eid"
            ),
            "DISPATCH": (
                "SELECT 1 FROM public.dispatch "
                "WHERE company_id = :cid AND dispatch_id = :eid"
            ),
        }
        check_sql = check_sql_map.get(entity_type.upper())
        if check_sql is not None:
            found = connection.execute(
                text(check_sql), {"cid": context.company_id, "eid": entity_id}
            ).scalar_one_or_none()
            if found is None:
                return _error(
                    "NOT_FOUND",
                    "Referenced approved document was not found for this company.",
                    404,
                )

    rendered = render_email_template(template_key, doc_context, company_name=company_name)
    readiness = gmail_sender_readiness(
        current_app.config,
        company_code=company_code,
        company_id=str(context.company_id),
    )

    if not readiness["configured"]:
        connection.execute(
            text(
                """
                INSERT INTO public.email_dispatch_log (
                  company_id, template_key, recipient_email, sender_email,
                  entity_type, entity_id, idempotency_key, provider_mode,
                  status, error_code, created_by
                )
                VALUES (
                  :cid, :tpl, :to, :from_email, :etype, :eid, :key,
                  'SANDBOX', 'NOT_CONFIGURED', 'GMAIL_SEND_NOT_CONFIGURED', :actor
                )
                """
            ),
            {
                "cid": context.company_id,
                "tpl": template_key,
                "to": recipient,
                "from_email": readiness.get("sender_email") or "unconfigured",
                "etype": entity_type,
                "eid": entity_id,
                "key": idempotency_key,
                "actor": context.user_id,
            },
        )
        return jsonify(
            {
                "sent": False,
                "provider_mode": "SANDBOX",
                "status": "NOT_CONFIGURED",
                "message": "Live Gmail sending credentials are not configured.",
            }
        ), 503

    try:
        sent = send_gmail_email(
            config=current_app.config,
            recipient_email=recipient,
            subject=rendered.subject,
            text_body=rendered.text_body,
            html_body=rendered.html_body,
            idempotency_key=idempotency_key,
            company_code=company_code,
            company_id=str(context.company_id),
        )
    except GmailSenderError as exc:
        connection.execute(
            text(
                """
                INSERT INTO public.email_dispatch_log (
                  company_id, template_key, recipient_email, sender_email,
                  entity_type, entity_id, idempotency_key, provider_mode,
                  status, error_code, created_by
                )
                VALUES (
                  :cid, :tpl, :to, :from_email, :etype, :eid, :key,
                  'LIVE', 'FAILED', :err_code, :actor
                )
                """
            ),
            {
                "cid": context.company_id,
                "tpl": template_key,
                "to": recipient,
                "from_email": readiness.get("sender_email") or "unknown",
                "etype": entity_type,
                "eid": entity_id,
                "key": idempotency_key,
                "err_code": exc.code,
                "actor": context.user_id,
            },
        )
        return _error(exc.code, exc.message, exc.status_code)

    row = (
        connection.execute(
            text(
                """
                INSERT INTO public.email_dispatch_log (
                  company_id, template_key, recipient_email, sender_email,
                  entity_type, entity_id, idempotency_key, provider_mode,
                  status, provider_message_id, created_by
                )
                VALUES (
                  :cid, :tpl, :to, :from_email, :etype, :eid, :key,
                  'LIVE', 'SENT', :msg_id, :actor
                )
                RETURNING dispatch_id
                """
            ),
            {
                "cid": context.company_id,
                "tpl": template_key,
                "to": recipient,
                "from_email": sent.sender_email,
                "etype": entity_type,
                "eid": entity_id,
                "key": idempotency_key,
                "msg_id": sent.message_id,
                "actor": context.user_id,
            },
        )
        .mappings()
        .one()
    )
    return jsonify(
        {
            "sent": True,
            "dispatch_id": str(row["dispatch_id"]),
            "template_key": template_key,
            "provider_mode": "LIVE",
            "status": "SENT",
            "sender_email": sent.sender_email,
            "provider_message_id": sent.message_id,
        }
    ), 200
