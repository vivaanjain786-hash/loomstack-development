import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.domain.accounting_repository import generate_queued_invoice
from app.domain.business_rules import round_up
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_internal_company,
)

procurement_bp = Blueprint("procurement_documents", __name__)


@procurement_bp.post("/procurement/<uuid:po_id>/confirmations")
@require_internal_company(permission=("procurement", "write"))
def create_mill_confirmation(po_id):
    payload = request.get_json(silent=True) or {}
    lines = payload.get("lines")
    if not isinstance(lines, list) or not lines:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "lines are required"}), 400
    connection = get_db_connection()
    context = get_security_context()
    po = connection.execute(
        text(
            """
            SELECT po_id
            FROM public.procurement_order
            WHERE po_id = :po_id
              AND company_id = :company_id
            """
        ),
        {"po_id": po_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if po is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Purchase order not found"}), 404

    confirmation_id = uuid4()
    now = datetime.now(UTC)
    connection.execute(
        text(
            """
            INSERT INTO public.supplier_confirmation
              (confirmation_id, po_id, email_message_id, email_thread_id,
               confirmed_at, promised_delivery_date, source_document_id,
               raw_payload, reviewed_by, reviewed_at, status)
            VALUES
              (:confirmation_id, :po_id, :email_message_id, :email_thread_id,
               :confirmed_at, :promised_delivery_date, :source_document_id,
               CAST(:raw_payload AS JSONB), NULL, NULL, 'PENDING_REVIEW')
            """
        ),
        {
            "confirmation_id": confirmation_id,
            "po_id": po_id,
            "email_message_id": payload.get("email_message_id"),
            "email_thread_id": payload.get("email_thread_id"),
            "confirmed_at": payload.get("confirmed_at", now),
            "promised_delivery_date": payload.get("promised_delivery_date"),
            "source_document_id": payload.get("source_document_id"),
            "raw_payload": json.dumps(payload),
        },
    )
    for line in lines:
        po_line = connection.execute(
            text(
                """
                SELECT po_line_id
                FROM public.procurement_order_line
                WHERE po_line_id = :po_line_id
                  AND po_id = :po_id
                  AND company_id = :company_id
                """
            ),
            {
                "po_line_id": line.get("po_line_id"),
                "po_id": po_id,
                "company_id": context.company_id,
            },
        ).scalar_one_or_none()
        if po_line is None:
            return jsonify(
                error={
                    "code": "INVALID_PO_LINE",
                    "message": "Confirmation line is not from purchase order",
                }
            ), 409
        confirmed_metres = line.get("confirmed_metres")
        confirmed_taka = line.get("confirmed_taka_count")
        confirmed_roll = line.get("confirmed_roll_count", 0)
        if confirmed_metres is not None and Decimal(str(confirmed_metres)) < 0:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Confirmed metres cannot be negative"}
            ), 400
        if (confirmed_taka is not None and int(confirmed_taka) < 0) or int(confirmed_roll) < 0:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Confirmed takas cannot be negative"}
            ), 400
        connection.execute(
            text(
                """
                INSERT INTO public.supplier_confirmation_line
                  (confirmation_line_id, confirmation_id, po_line_id,
                   confirmed_metres, confirmed_taka_count,
                   confirmed_roll_count, raw_description)
                VALUES
                  (:line_id, :confirmation_id, :po_line_id,
                   :confirmed_metres, :confirmed_taka_count,
                   :confirmed_roll_count, :raw_description)
                """
            ),
            {
                "line_id": uuid4(),
                "confirmation_id": confirmation_id,
                "po_line_id": po_line,
                "confirmed_metres": confirmed_metres,
                "confirmed_taka_count": confirmed_taka,
                "confirmed_roll_count": confirmed_roll,
                "raw_description": line.get("raw_description"),
            },
        )
    return jsonify({"confirmation_id": str(confirmation_id), "status": "PENDING_REVIEW"}), 201


@procurement_bp.post("/procurement/<uuid:po_id>/confirmations/<uuid:confirmation_id>/approve")
@require_internal_company(permission=("procurement", "approve"))
def approve_mill_confirmation(po_id, confirmation_id):
    connection = get_db_connection()
    context = get_security_context()
    confirmation = (
        connection.execute(
            text(
                """
            SELECT sc.confirmation_id, sc.status
            FROM public.supplier_confirmation sc
            JOIN public.procurement_order po ON po.po_id = sc.po_id
            WHERE sc.confirmation_id = :confirmation_id
              AND sc.po_id = :po_id
              AND po.company_id = :company_id
            """
            ),
            {"confirmation_id": confirmation_id, "po_id": po_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if confirmation is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Mill confirmation not found"}), 404
    if confirmation["status"] == "APPROVED":
        return jsonify(
            error={"code": "ALREADY_APPROVED", "message": "Confirmation is already approved"}
        ), 409
    connection.execute(
        text(
            """
            UPDATE public.supplier_confirmation
            SET status = 'APPROVED', reviewed_by = :reviewed_by, reviewed_at = :reviewed_at
            WHERE confirmation_id = :confirmation_id
            """
        ),
        {
            "reviewed_by": context.user_id,
            "reviewed_at": datetime.now(UTC),
            "confirmation_id": confirmation_id,
        },
    )
    return jsonify({"confirmation_id": str(confirmation_id), "status": "APPROVED"})


@procurement_bp.post("/procurement/<uuid:po_id>/challans")
@require_internal_company(permission=("procurement", "write"))
def create_supplier_challan(po_id):
    payload = request.get_json(silent=True) or {}
    challan_number = str(payload.get("challan_number", "")).strip()
    lines = payload.get("lines")
    if not challan_number or not isinstance(lines, list) or not lines:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "challan_number and lines are required"}
        ), 400
    connection = get_db_connection()
    context = get_security_context()
    po = (
        connection.execute(
            text(
                """
            SELECT po_id, supplier_id
            FROM public.procurement_order
            WHERE po_id = :po_id
              AND company_id = :company_id
            """
            ),
            {"po_id": po_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if po is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Purchase order not found"}), 404

    challan_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO public.supplier_challan
              (supplier_challan_id, company_id, po_id, supplier_id,
               challan_number, challan_date, source_document_id, raw_payload)
            VALUES
              (:challan_id, :company_id, :po_id, :supplier_id,
               :challan_number, :challan_date, :source_document_id,
               CAST(:raw_payload AS JSONB))
            """
        ),
        {
            "challan_id": challan_id,
            "company_id": context.company_id,
            "po_id": po_id,
            "supplier_id": po["supplier_id"],
            "challan_number": challan_number,
            "challan_date": payload.get("challan_date"),
            "source_document_id": payload.get("source_document_id"),
            "raw_payload": json.dumps(payload),
        },
    )
    for line in lines:
        po_line = connection.execute(
            text(
                """
                SELECT po_line_id
                FROM public.procurement_order_line
                WHERE po_line_id = :po_line_id
                  AND po_id = :po_id
                  AND company_id = :company_id
                """
            ),
            {
                "po_line_id": line.get("po_line_id"),
                "po_id": po_id,
                "company_id": context.company_id,
            },
        ).scalar_one_or_none()
        if po_line is None:
            return jsonify(
                error={
                    "code": "INVALID_PO_LINE",
                    "message": "Challan line is not from purchase order",
                }
            ), 409
        declared_metres = line.get("declared_metres")
        declared_takas = line.get("declared_taka_count")
        if declared_metres is not None and Decimal(str(declared_metres)) < 0:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Declared metres cannot be negative"}
            ), 400
        if declared_takas is not None and int(declared_takas) < 0:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Declared takas cannot be negative"}
            ), 400
        connection.execute(
            text(
                """
                INSERT INTO public.supplier_challan_line
                  (supplier_challan_line_id, supplier_challan_id, po_line_id,
                   declared_metres, declared_taka_count, declared_roll_count, raw_description)
                VALUES
                  (:line_id, :challan_id, :po_line_id,
                   :declared_metres, :declared_taka_count, :declared_roll_count, :raw_description)
                """
            ),
            {
                "line_id": uuid4(),
                "challan_id": challan_id,
                "po_line_id": po_line,
                "declared_metres": declared_metres,
                "declared_taka_count": declared_takas,
                "declared_roll_count": line.get("declared_roll_count", 0),
                "raw_description": line.get("raw_description"),
            },
        )
    return jsonify({"supplier_challan_id": str(challan_id), "challan_number": challan_number}), 201


@procurement_bp.post("/procurement/<uuid:po_id>/invoices")
@require_internal_company(permission=("procurement", "write"))
def create_supplier_invoice(po_id):
    payload = request.get_json(silent=True) or {}
    invoice_number = str(payload.get("invoice_number", "")).strip()
    invoice_date = payload.get("invoice_date")
    lines = payload.get("lines")
    if not invoice_number or not invoice_date or not isinstance(lines, list) or not lines:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "invoice_number, invoice_date and lines are required",
            }
        ), 400
    connection = get_db_connection()
    context = get_security_context()
    po = (
        connection.execute(
            text(
                """
            SELECT po_id, supplier_id
            FROM public.procurement_order
            WHERE po_id = :po_id
              AND company_id = :company_id
            """
            ),
            {"po_id": po_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if po is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Purchase order not found"}), 404

    invoice_id = uuid4()
    taxable_total = Decimal("0")
    tax_total = Decimal("0")
    connection.execute(
        text(
            """
            INSERT INTO public.supplier_invoice
              (supplier_invoice_id, company_id, po_id, supplier_id,
               invoice_number, invoice_date, currency_code,
               taxable_total, tax_total, grand_total, raw_payload, review_status)
            VALUES
              (:invoice_id, :company_id, :po_id, :supplier_id,
               :invoice_number, :invoice_date, :currency_code,
               0, 0, 0, CAST(:raw_payload AS JSONB), 'PENDING_REVIEW')
            """
        ),
        {
            "invoice_id": invoice_id,
            "company_id": context.company_id,
            "po_id": po_id,
            "supplier_id": po["supplier_id"],
            "invoice_number": invoice_number,
            "invoice_date": invoice_date,
            "currency_code": payload.get("currency_code", "INR"),
            "raw_payload": json.dumps(payload),
        },
    )
    for line in lines:
        po_line = connection.execute(
            text(
                """
                SELECT po_line_id
                FROM public.procurement_order_line
                WHERE po_line_id = :po_line_id
                  AND po_id = :po_id
                  AND company_id = :company_id
                """
            ),
            {
                "po_line_id": line.get("po_line_id"),
                "po_id": po_id,
                "company_id": context.company_id,
            },
        ).scalar_one_or_none()
        if po_line is None:
            return jsonify(
                error={
                    "code": "INVALID_PO_LINE",
                    "message": "Invoice line is not from purchase order",
                }
            ), 409
        taxable_value = round_up(Decimal(str(line.get("taxable_value", "0"))))
        tax_value = round_up(Decimal(str(line.get("tax_value", "0"))))
        taxable_total += taxable_value
        tax_total += tax_value
        connection.execute(
            text(
                """
                INSERT INTO public.supplier_invoice_line
                  (supplier_invoice_line_id, supplier_invoice_id, po_line_id,
                   description, hsn, metres, taka_count, rate,
                   taxable_value, tax_value, raw_payload)
                VALUES
                  (:line_id, :invoice_id, :po_line_id,
                   :description, :hsn, :metres, :taka_count, :rate,
                   :taxable_value, :tax_value, CAST(:raw_payload AS JSONB))
                """
            ),
            {
                "line_id": uuid4(),
                "invoice_id": invoice_id,
                "po_line_id": po_line,
                "description": line.get("description", ""),
                "hsn": line.get("hsn"),
                "metres": line.get("metres"),
                "taka_count": line.get("taka_count"),
                "rate": line.get("rate"),
                "taxable_value": taxable_value,
                "tax_value": tax_value,
                "raw_payload": json.dumps(line),
            },
        )
    grand_total = round_up(taxable_total + tax_total)
    connection.execute(
        text(
            """
            UPDATE public.supplier_invoice
            SET taxable_total = :taxable_total,
                tax_total = :tax_total,
                grand_total = :grand_total
            WHERE supplier_invoice_id = :invoice_id
            """
        ),
        {
            "taxable_total": taxable_total,
            "tax_total": tax_total,
            "grand_total": grand_total,
            "invoice_id": invoice_id,
        },
    )
    return jsonify(
        {
            "supplier_invoice_id": str(invoice_id),
            "invoice_number": invoice_number,
            "review_status": "PENDING_REVIEW",
            "grand_total": str(grand_total),
        }
    ), 201


@procurement_bp.post("/procurement/invoices/<uuid:invoice_id>/review")
@require_internal_company(permission=("procurement", "approve"))
def review_supplier_invoice(invoice_id):
    payload = request.get_json(silent=True) or {}
    decision = str(payload.get("decision", "")).upper()
    if decision not in {"APPROVE", "REJECT"}:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "decision must be APPROVE or REJECT",
            }
        ), 400
    connection = get_db_connection()
    context = get_security_context()
    invoice = (
        connection.execute(
            text(
                """
            SELECT supplier_invoice_id, review_status
            FROM public.supplier_invoice
            WHERE supplier_invoice_id = :invoice_id
              AND company_id = :company_id
            """
            ),
            {"invoice_id": invoice_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if invoice is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Supplier invoice not found"}), 404
    if invoice["review_status"] in {"APPROVED", "REJECTED"}:
        return jsonify(
            error={
                "code": "ALREADY_REVIEWED",
                "message": "Supplier invoice was already reviewed",
            }
        ), 409
    status = "APPROVED" if decision == "APPROVE" else "REJECTED"
    connection.execute(
        text(
            """
            UPDATE public.supplier_invoice
            SET review_status = :status
            WHERE supplier_invoice_id = :invoice_id
              AND company_id = :company_id
            """
        ),
        {"status": status, "invoice_id": invoice_id, "company_id": context.company_id},
    )
    result = {"supplier_invoice_id": str(invoice_id), "review_status": status}
    if status == "APPROVED":
        result["accounting_status"] = generate_queued_invoice(
            connection, context.company_id, "SUPPLIER_INVOICE", invoice_id
        )
    return jsonify(result)


@procurement_bp.post("/receipts/<uuid:receipt_id>/challans")
@require_internal_company(permission=("receiving", "write"))
def link_receipt_challan(receipt_id):
    payload = request.get_json(silent=True) or {}
    challan_ids = payload.get("supplier_challan_ids")
    if not isinstance(challan_ids, list) or not challan_ids:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "supplier_challan_ids are required"}
        ), 400
    connection = get_db_connection()
    context = get_security_context()
    receipt = connection.execute(
        text(
            """
            SELECT po_id
            FROM public.goods_receipt
            WHERE receipt_id = :receipt_id
              AND company_id = :company_id
            """
        ),
        {"receipt_id": receipt_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if receipt is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Goods receipt not found"}), 404
    linked = 0
    for challan_id in challan_ids:
        valid_challan = connection.execute(
            text(
                """
                SELECT supplier_challan_id
                FROM public.supplier_challan
                WHERE supplier_challan_id = :challan_id
                  AND po_id = :po_id
                  AND company_id = :company_id
                """
            ),
            {
                "challan_id": challan_id,
                "po_id": receipt,
                "company_id": context.company_id,
            },
        ).scalar_one_or_none()
        if valid_challan is None:
            return jsonify(
                error={
                    "code": "INVALID_CHALLAN",
                    "message": "Challan does not belong to receipt PO",
                }
            ), 409
        connection.execute(
            text(
                """
                INSERT INTO public.receipt_challan_link
                  (receipt_id, supplier_challan_id)
                VALUES (:receipt_id, :challan_id)
                ON CONFLICT DO NOTHING
                """
            ),
            {"receipt_id": receipt_id, "challan_id": challan_id},
        )
        linked += 1
    return jsonify({"receipt_id": str(receipt_id), "linked_challans": linked})
