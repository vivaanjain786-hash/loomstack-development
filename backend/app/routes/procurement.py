import json
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.domain.accounting import parse_money, validate_itc_status, validate_purchase_gst
from app.domain.accounting_repository import generate_queued_invoice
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


@procurement_bp.get("/procurement/invoices")
@require_internal_company(permission=("procurement", "read"))
def list_supplier_invoices():
    context = get_security_context()
    connection = get_db_connection()
    rows = connection.execute(
        text(
            """
            SELECT
              si.supplier_invoice_id, si.po_id, si.supplier_id, si.invoice_number,
              si.invoice_date, si.due_date, btrim(si.currency_code) AS currency_code,
              si.supplier_state_code, si.place_of_supply_state_code,
              si.taxable_total, si.cgst_total, si.sgst_total, si.igst_total,
              si.tax_total, si.rounding_adjustment, si.grand_total,
              si.tax_verified, si.itc_status, si.itc_verified_by, si.itc_verified_at,
              si.review_status, si.created_by, si.reviewed_by, si.reviewed_at,
              q.journal_id, j.status AS journal_status
            FROM public.supplier_invoice si
            LEFT JOIN public.accounting_source_queue q
              ON q.company_id = si.company_id
             AND q.source_type = 'SUPPLIER_INVOICE'
             AND q.source_id = si.supplier_invoice_id
            LEFT JOIN public.journal_entry j
              ON j.company_id = q.company_id AND j.journal_id = q.journal_id
            WHERE si.company_id = :company_id
            ORDER BY si.invoice_date DESC, si.supplier_invoice_id DESC
            LIMIT 200
            """
        ),
        {"company_id": context.company_id},
    ).mappings()
    result = []
    for row in rows:
        item = dict(row)
        for key, value in item.items():
            if hasattr(value, "isoformat"):
                item[key] = value.isoformat()
            elif isinstance(value, Decimal):
                item[key] = str(value)
        result.append(item)
    return jsonify(result)


@procurement_bp.post("/procurement/<uuid:po_id>/invoices")
@require_internal_company(permission=("procurement", "write"))
def create_supplier_invoice(po_id):
    payload = request.get_json(silent=True) or {}
    invoice_number = str(payload.get("invoice_number", "")).strip()
    invoice_date_raw = payload.get("invoice_date")
    lines = payload.get("lines")
    if not invoice_number or not invoice_date_raw or not isinstance(lines, list) or not lines:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "invoice_number, invoice_date and lines are required",
            }
        ), 400
    try:
        invoice_date = date.fromisoformat(str(invoice_date_raw))
        due_date = (
            date.fromisoformat(str(payload["due_date"]))
            if payload.get("due_date")
            else None
        )
        rounding_adjustment = parse_money(
            payload.get("rounding_adjustment", "0"),
            field="rounding_adjustment",
            allow_negative=True,
        )
        requested_itc = validate_itc_status(payload.get("itc_status"), default="PENDING_REVIEW")
        if requested_itc != "PENDING_REVIEW":
            return jsonify(
                error={
                    "code": "ITC_REVIEW_REQUIRED",
                    "message": (
                        "New supplier invoices start as PENDING_REVIEW; "
                        "use the ITC review endpoint to verify eligibility"
                    ),
                }
            ), 400
    except (ValueError, TypeError) as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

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
    taxable_total = Decimal("0.00")
    tax_total = Decimal("0.00")
    cgst_total = Decimal("0.00")
    sgst_total = Decimal("0.00")
    igst_total = Decimal("0.00")
    has_all_line_splits = True
    prepared_lines = []

    for line in lines:
        if not isinstance(line, dict):
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Invoice lines must be objects"}
            ), 400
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
        try:
            taxable_value = parse_money(line.get("taxable_value", "0"), field="taxable_value")
            has_split = any(
                line.get(k) is not None for k in ("cgst_amount", "sgst_amount", "igst_amount")
            )
            if has_split:
                cgst_amount = parse_money(line.get("cgst_amount", "0"), field="cgst_amount")
                sgst_amount = parse_money(line.get("sgst_amount", "0"), field="sgst_amount")
                igst_amount = parse_money(line.get("igst_amount", "0"), field="igst_amount")
                tax_value = cgst_amount + sgst_amount + igst_amount
                if line.get("tax_value") is not None:
                    explicit_tax = parse_money(line.get("tax_value"), field="tax_value")
                    if explicit_tax != tax_value:
                        raise ValueError("Line CGST + SGST + IGST must equal tax_value.")
            else:
                has_all_line_splits = False
                cgst_amount = Decimal("0.00")
                sgst_amount = Decimal("0.00")
                igst_amount = Decimal("0.00")
                tax_value = parse_money(line.get("tax_value", "0"), field="tax_value")
            gst_rate = (
                Decimal(str(line["gst_rate"])) if line.get("gst_rate") is not None else None
            )
            if gst_rate is not None and (not gst_rate.is_finite() or gst_rate < 0):
                raise ValueError("gst_rate must be a non-negative finite number.")
            line_itc = validate_itc_status(line.get("itc_status"), default="PENDING_REVIEW")
            if line_itc != "PENDING_REVIEW":
                raise ValueError("New invoice lines start with itc_status=PENDING_REVIEW.")
        except (ValueError, TypeError) as exc:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

        taxable_total += taxable_value
        tax_total += tax_value
        cgst_total += cgst_amount
        sgst_total += sgst_amount
        igst_total += igst_amount
        prepared_lines.append(
            {
                "line_id": uuid4(),
                "po_line_id": po_line,
                "description": line.get("description", ""),
                "hsn": line.get("hsn"),
                "metres": line.get("metres"),
                "taka_count": line.get("taka_count"),
                "rate": line.get("rate"),
                "gst_rate": gst_rate,
                "taxable_value": taxable_value,
                "tax_value": tax_value,
                "cgst_amount": cgst_amount,
                "sgst_amount": sgst_amount,
                "igst_amount": igst_amount,
                "tax_components": json.dumps(
                    {
                        "CGST": str(cgst_amount),
                        "SGST": str(sgst_amount),
                        "IGST": str(igst_amount),
                    }
                ),
                "itc_status": "PENDING_REVIEW",
                "raw_payload": json.dumps(line),
            }
        )

    # Allow verified header-level GST components when lines omit them.
    if not has_all_line_splits and any(
        payload.get(k) is not None for k in ("cgst_amount", "sgst_amount", "igst_amount")
    ):
        try:
            cgst_total = parse_money(payload.get("cgst_amount", "0"), field="cgst_amount")
            sgst_total = parse_money(payload.get("sgst_amount", "0"), field="sgst_amount")
            igst_total = parse_money(payload.get("igst_amount", "0"), field="igst_amount")
            has_all_line_splits = cgst_total + sgst_total + igst_total == tax_total
            if not has_all_line_splits:
                raise ValueError("Header CGST + SGST + IGST must equal line tax_total.")
        except (ValueError, TypeError) as exc:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    grand_total = taxable_total + tax_total + rounding_adjustment
    if payload.get("grand_total") is not None:
        try:
            declared_grand = parse_money(payload["grand_total"], field="grand_total")
            if declared_grand != grand_total:
                return jsonify(
                    error={
                        "code": "TOTAL_MISMATCH",
                        "message": (
                            "Declared grand_total does not match "
                            "taxable_total + tax_total + rounding_adjustment"
                        ),
                    }
                ), 400
        except (ValueError, TypeError) as exc:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400
    if grand_total <= 0:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "grand_total must be positive"}
        ), 400

    tax_verified = bool(has_all_line_splits and payload.get("tax_verified", False))
    if tax_verified:
        try:
            validate_purchase_gst(
                taxable_total=taxable_total,
                cgst_total=cgst_total,
                sgst_total=sgst_total,
                igst_total=igst_total,
                tax_total=tax_total,
                rounding_adjustment=rounding_adjustment,
                grand_total=grand_total,
                itc_status="PENDING_REVIEW",
            )
        except ValueError as exc:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    connection.execute(
        text(
            """
            INSERT INTO public.supplier_invoice
              (supplier_invoice_id, company_id, po_id, supplier_id,
               invoice_number, invoice_date, due_date, currency_code,
               supplier_state_code, place_of_supply_state_code,
               taxable_total, cgst_total, sgst_total, igst_total,
               tax_total, rounding_adjustment, grand_total,
               tax_verified, itc_status, raw_payload, review_status, created_by)
            VALUES
              (:invoice_id, :company_id, :po_id, :supplier_id,
               :invoice_number, :invoice_date, :due_date, :currency_code,
               :supplier_state_code, :place_of_supply_state_code,
               :taxable_total, :cgst_total, :sgst_total, :igst_total,
               :tax_total, :rounding_adjustment, :grand_total,
               :tax_verified, 'PENDING_REVIEW', CAST(:raw_payload AS JSONB),
               'PENDING_REVIEW', :created_by)
            """
        ),
        {
            "invoice_id": invoice_id,
            "company_id": context.company_id,
            "po_id": po_id,
            "supplier_id": po["supplier_id"],
            "invoice_number": invoice_number,
            "invoice_date": invoice_date,
            "due_date": due_date,
            "currency_code": str(payload.get("currency_code", "INR")).strip().upper(),
            "supplier_state_code": payload.get("supplier_state_code"),
            "place_of_supply_state_code": payload.get("place_of_supply_state_code"),
            "taxable_total": taxable_total,
            "cgst_total": cgst_total,
            "sgst_total": sgst_total,
            "igst_total": igst_total,
            "tax_total": tax_total,
            "rounding_adjustment": rounding_adjustment,
            "grand_total": grand_total,
            "tax_verified": tax_verified,
            "raw_payload": json.dumps(payload),
            "created_by": context.user_id,
        },
    )
    for item in prepared_lines:
        connection.execute(
            text(
                """
                INSERT INTO public.supplier_invoice_line
                  (supplier_invoice_line_id, supplier_invoice_id, po_line_id,
                   description, hsn, metres, taka_count, rate, gst_rate,
                   taxable_value, tax_value, cgst_amount, sgst_amount, igst_amount,
                   tax_components, itc_status, raw_payload)
                VALUES
                  (:line_id, :invoice_id, :po_line_id,
                   :description, :hsn, :metres, :taka_count, :rate, :gst_rate,
                   :taxable_value, :tax_value, :cgst_amount, :sgst_amount, :igst_amount,
                   CAST(:tax_components AS JSONB), :itc_status, CAST(:raw_payload AS JSONB))
                """
            ),
            {"invoice_id": invoice_id, **item},
        )
    return jsonify(
        {
            "supplier_invoice_id": str(invoice_id),
            "invoice_number": invoice_number,
            "review_status": "PENDING_REVIEW",
            "itc_status": "PENDING_REVIEW",
            "tax_verified": tax_verified,
            "taxable_total": str(taxable_total),
            "cgst_total": str(cgst_total),
            "sgst_total": str(sgst_total),
            "igst_total": str(igst_total),
            "tax_total": str(tax_total),
            "rounding_adjustment": str(rounding_adjustment),
            "grand_total": str(grand_total),
        }
    ), 201


@procurement_bp.post("/procurement/invoices/<uuid:invoice_id>/itc-review")
@require_internal_company(permission=("procurement", "approve"))
def review_supplier_invoice_itc(invoice_id):
    payload = request.get_json(silent=True) or {}
    connection = get_db_connection()
    context = get_security_context()
    invoice = (
        connection.execute(
            text(
                """
                SELECT supplier_invoice_id, taxable_total, tax_total, grand_total,
                       cgst_total, sgst_total, igst_total, rounding_adjustment,
                       review_status, created_by
                FROM public.supplier_invoice
                WHERE supplier_invoice_id = :invoice_id
                  AND company_id = :company_id
                FOR UPDATE
                """
            ),
            {"invoice_id": invoice_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if invoice is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Supplier invoice not found"}), 404
    if invoice["created_by"] is not None and str(invoice["created_by"]) == str(context.user_id):
        return jsonify(
            error={
                "code": "MAKER_CHECKER_REQUIRED",
                "message": "An independent reviewer is required for GST/ITC verification",
            }
        ), 403
    try:
        itc_status = validate_itc_status(payload.get("itc_status"))
        taxable_total = Decimal(str(invoice["taxable_total"] or 0))
        cgst_total = parse_money(
            payload.get("cgst_total", invoice["cgst_total"]), field="cgst_total"
        )
        sgst_total = parse_money(
            payload.get("sgst_total", invoice["sgst_total"]), field="sgst_total"
        )
        igst_total = parse_money(
            payload.get("igst_total", invoice["igst_total"]), field="igst_total"
        )
        rounding_adjustment = parse_money(
            payload.get("rounding_adjustment", invoice["rounding_adjustment"]),
            field="rounding_adjustment",
            allow_negative=True,
        )
        tax_total = parse_money(
            payload.get("tax_total", invoice["tax_total"]), field="tax_total"
        )
        grand_total = parse_money(
            payload.get("grand_total", invoice["grand_total"]), field="grand_total"
        )
        validate_purchase_gst(
            taxable_total=taxable_total,
            cgst_total=cgst_total,
            sgst_total=sgst_total,
            igst_total=igst_total,
            tax_total=tax_total,
            rounding_adjustment=rounding_adjustment,
            grand_total=grand_total,
            itc_status=itc_status,
        )
    except (ValueError, TypeError) as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    line_updates = payload.get("lines") or []
    if line_updates and not isinstance(line_updates, list):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "lines must be a list"}
        ), 400
    for item in line_updates:
        try:
            line_itc = validate_itc_status(item.get("itc_status"))
            line_id = item["supplier_invoice_line_id"]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400
        updated = connection.execute(
            text(
                """
                UPDATE public.supplier_invoice_line
                SET itc_status = :itc_status
                WHERE supplier_invoice_line_id = :line_id
                  AND supplier_invoice_id = :invoice_id
                """
            ),
            {"itc_status": line_itc, "line_id": line_id, "invoice_id": invoice_id},
        ).rowcount
        if updated != 1:
            return jsonify(
                error={"code": "NOT_FOUND", "message": "Supplier invoice line not found"}
            ), 404

    connection.execute(
        text(
            """
            UPDATE public.supplier_invoice
            SET cgst_total = :cgst_total,
                sgst_total = :sgst_total,
                igst_total = :igst_total,
                tax_total = :tax_total,
                rounding_adjustment = :rounding_adjustment,
                grand_total = :grand_total,
                tax_verified = TRUE,
                itc_status = :itc_status,
                itc_verified_by = :verified_by,
                itc_verified_at = now(),
                itc_review_notes = :notes
            WHERE supplier_invoice_id = :invoice_id
              AND company_id = :company_id
            """
        ),
        {
            "cgst_total": cgst_total,
            "sgst_total": sgst_total,
            "igst_total": igst_total,
            "tax_total": tax_total,
            "rounding_adjustment": rounding_adjustment,
            "grand_total": grand_total,
            "itc_status": itc_status,
            "verified_by": context.user_id,
            "notes": payload.get("notes"),
            "invoice_id": invoice_id,
            "company_id": context.company_id,
        },
    )
    result = {
        "supplier_invoice_id": str(invoice_id),
        "tax_verified": True,
        "itc_status": itc_status,
        "cgst_total": str(cgst_total),
        "sgst_total": str(sgst_total),
        "igst_total": str(igst_total),
        "rounding_adjustment": str(rounding_adjustment),
        "grand_total": str(grand_total),
    }
    if invoice["review_status"] == "APPROVED":
        result["accounting_status"] = generate_queued_invoice(
            connection, context.company_id, "SUPPLIER_INVOICE", invoice_id
        )
    return jsonify(result)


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
            SELECT supplier_invoice_id, review_status, created_by
            FROM public.supplier_invoice
            WHERE supplier_invoice_id = :invoice_id
              AND company_id = :company_id
            FOR UPDATE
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
    if invoice["created_by"] is not None and str(invoice["created_by"]) == str(context.user_id):
        return jsonify(
            error={
                "code": "MAKER_CHECKER_REQUIRED",
                "message": "An independent reviewer is required for supplier invoice approval",
            }
        ), 403
    status = "APPROVED" if decision == "APPROVE" else "REJECTED"
    connection.execute(
        text(
            """
            UPDATE public.supplier_invoice
            SET review_status = :status,
                reviewed_by = :reviewed_by,
                reviewed_at = now()
            WHERE supplier_invoice_id = :invoice_id
              AND company_id = :company_id
            """
        ),
        {
            "status": status,
            "reviewed_by": context.user_id,
            "invoice_id": invoice_id,
            "company_id": context.company_id,
        },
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
