import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from flask import Blueprint, Response, jsonify, request
from sqlalchemy import text

from app.domain.accounting_repository import post_sales_invoice
from app.domain.business_rules import (
    financial_year,
    gst_tax_split,
    invoice_prefix,
    round_up,
)
from app.domain.business_rules import invoice_number as format_invoice_number
from app.domain.inventory import unit_metres
from app.domain.procurement import (
    discrepancy_flags,
    purchase_validation_error,
    validate_purchase_quantity,
    validate_receipt_quantities,
)
from app.security.idempotency import claim_business_event
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_customer_portal,
    require_internal_company,
)

operations_bp = Blueprint("operations", __name__)


def _row(row):
    result = dict(row)
    for key, value in result.items():
        if hasattr(value, "isoformat"):
            result[key] = value.isoformat()
        elif isinstance(value, Decimal):
            result[key] = str(value)
    return result


def _simple_pdf(lines):
    escaped = []
    for line in lines[:50]:
        text_value = str(line).encode("latin-1", "replace").decode("latin-1")
        text_value = text_value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        escaped.append(f"({text_value[:150]}) Tj T*")
    stream = "BT /F1 10 Tf 48 790 Td 14 TL " + " ".join(escaped) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n{obj}\nendobj\n".encode("latin-1"))
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF".encode(
            "ascii"
        )
    )
    return bytes(pdf)


def _reserve_sales_order_stock(connection, context, order_id, version_id, reservation_id):
    lines = list(
        connection.execute(
            text("""
            SELECT design_id, shade_id, ordered_metres,
                   ordered_taka_count, ordered_roll_count
            FROM public.sales_order_line WHERE order_version_id=:version_id
        """),
            {"version_id": version_id},
        ).mappings()
    )
    groups = {}
    for line in lines:
        key = (line["design_id"], line["shade_id"])
        group = groups.setdefault(key, {"takas": 0, "rolls": 0, "metres": Decimal("0")})
        group["takas"] += int(line["ordered_taka_count"] or 0)
        group["rolls"] += int(line["ordered_roll_count"] or 0)
        group["metres"] += Decimal(str(line["ordered_metres"] or 0))
    reserved_rows = list(
        connection.execute(
            text("""
            SELECT u.design_id, u.shade_id, u.unit_type,
                   COUNT(*) AS unit_count, SUM(COALESCE(u.measured_metres, 0)) AS metres
            FROM public.inventory_reservation r
            JOIN public.reservation_unit ru USING (reservation_id)
            JOIN public.inventory_unit u USING (unit_id)
            WHERE r.company_id=:company_id AND r.sales_order_id=:order_id
              AND r.status='ACTIVE' AND u.unit_status='RESERVED'
            GROUP BY u.design_id, u.shade_id, u.unit_type
        """),
            {"company_id": context.company_id, "order_id": order_id},
        ).mappings()
    )
    reserved = {}
    for row in reserved_rows:
        key = (row["design_id"], row["shade_id"])
        current = reserved.setdefault(key, {"takas": 0, "rolls": 0, "metres": Decimal("0")})
        current["takas" if row["unit_type"] == "TAKA" else "rolls"] += int(row["unit_count"])
        current["metres"] += Decimal(str(row["metres"] or 0))

    added_units = 0
    added_metres = Decimal("0")
    backordered = {"takas": 0, "rolls": 0, "metres": Decimal("0")}
    for (design_id, shade_id), target in groups.items():
        current = reserved.get(
            (design_id, shade_id), {"takas": 0, "rolls": 0, "metres": Decimal("0")}
        )
        for unit_type, field in (("TAKA", "takas"), ("ROLL", "rolls")):
            missing = max(0, target[field] - current[field])
            available = (
                list(
                    connection.execute(
                        text("""
                    SELECT unit_id, measured_metres FROM public.inventory_unit
                    WHERE company_id=:company_id AND design_id=:design_id
                      AND (:shade_id IS NULL OR shade_id=:shade_id)
                      AND unit_type=:unit_type AND unit_status='AVAILABLE'
                    ORDER BY created_at, unit_id
                    LIMIT :needed FOR UPDATE SKIP LOCKED
                """),
                        {
                            "company_id": context.company_id,
                            "design_id": design_id,
                            "shade_id": shade_id,
                            "unit_type": unit_type,
                            "needed": missing,
                        },
                    ).mappings()
                )
                if missing
                else []
            )
            for unit in available:
                connection.execute(
                    text(
                        "INSERT INTO public.reservation_unit (reservation_id, unit_id) "
                        "VALUES (:reservation_id, :unit_id)"
                    ),
                    {"reservation_id": reservation_id, "unit_id": unit["unit_id"]},
                )
                connection.execute(
                    text(
                        "UPDATE public.inventory_unit SET unit_status='RESERVED' "
                        "WHERE unit_id=:id AND company_id=:company_id "
                        "AND unit_status='AVAILABLE'"
                    ),
                    {"id": unit["unit_id"], "company_id": context.company_id},
                )
                added_units += 1
                added_metres += Decimal(str(unit["measured_metres"] or 0))
            backordered[field] += missing - len(available)
        if target["takas"] == 0 and target["rolls"] == 0 and target["metres"] > current["metres"]:
            missing_metres = target["metres"] - current["metres"]
            candidates = list(
                connection.execute(
                    text("""
                    SELECT unit_id, measured_metres FROM public.inventory_unit
                    WHERE company_id=:company_id AND design_id=:design_id
                      AND (:shade_id IS NULL OR shade_id=:shade_id)
                      AND unit_status='AVAILABLE'
                    ORDER BY created_at, unit_id FOR UPDATE SKIP LOCKED
                """),
                    {
                        "company_id": context.company_id,
                        "design_id": design_id,
                        "shade_id": shade_id,
                    },
                ).mappings()
            )
            reserved_metres = Decimal("0")
            for unit in candidates:
                connection.execute(
                    text(
                        "INSERT INTO public.reservation_unit (reservation_id, unit_id) "
                        "VALUES (:reservation_id, :unit_id)"
                    ),
                    {"reservation_id": reservation_id, "unit_id": unit["unit_id"]},
                )
                connection.execute(
                    text(
                        "UPDATE public.inventory_unit SET unit_status='RESERVED' "
                        "WHERE unit_id=:id AND company_id=:company_id "
                        "AND unit_status='AVAILABLE'"
                    ),
                    {"id": unit["unit_id"], "company_id": context.company_id},
                )
                unit_metres_value = Decimal(str(unit["measured_metres"] or 0))
                reserved_metres += unit_metres_value
                added_metres += unit_metres_value
                added_units += 1
                if reserved_metres >= missing_metres:
                    break
            backordered["metres"] += max(Decimal("0"), missing_metres - reserved_metres)
    return {
        "added_units": added_units,
        "added_metres": added_metres,
        "backordered_takas": backordered["takas"],
        "backordered_rolls": backordered["rolls"],
        "backordered_metres": backordered["metres"],
    }


@operations_bp.get("/procurement/orders")
@require_internal_company(permission=("procurement", "read"))
def list_purchase_orders():
    company_id = get_security_context().company_id
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT po.po_id, po.company_id, po.po_number, po.status,
                   po.current_version, po.created_at,
                   pov.payload ->> 'expected_delivery_date' AS expected_delivery_date,
                   m.mill_name, s.supplier_name
            FROM public.procurement_order po
            JOIN public.procurement_order_version pov
              ON pov.po_id=po.po_id AND pov.version_no=po.current_version
            JOIN public.mill m USING (mill_id)
            JOIN public.supplier s USING (supplier_id)
            WHERE po.company_id = :company_id
            ORDER BY po.created_at DESC
            """
            ),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.get("/procurement/orders/<uuid:po_id>")
@require_internal_company(permission=("procurement", "read"))
def get_purchase_order(po_id):
    connection = get_db_connection()
    company_id = get_security_context().company_id
    order = (
        connection.execute(
            text("""
            SELECT po.po_id, po.company_id, po.po_number, po.status, po.current_version,
                   po.created_at, po.approved_at,
                   pov.payload ->> 'expected_delivery_date' AS expected_delivery_date,
                   m.mill_name, s.supplier_name
            FROM public.procurement_order po
            JOIN public.procurement_order_version pov
              ON pov.po_id=po.po_id AND pov.version_no=po.current_version
            JOIN public.mill m USING (mill_id)
            JOIN public.supplier s USING (supplier_id)
            WHERE po.po_id=:po_id AND po.company_id=:company_id
        """),
            {"po_id": po_id, "company_id": company_id},
        )
        .mappings()
        .one_or_none()
    )
    if order is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Purchase order not found"}), 404
    lines = connection.execute(
        text("""
            SELECT pol.po_line_id, pol.line_no, pol.design_id, d.design_number,
                   d.design_name, q.quality_name, q.grade, pol.shade_id, sh.shade_name,
                   pol.raw_description, pol.requested_metres, pol.requested_taka_count,
                   pol.requested_roll_count, pol.unit_code, pol.rate, pol.currency_code
            FROM public.procurement_order_line pol
            LEFT JOIN public.fabric_design d ON d.design_id=pol.design_id
            LEFT JOIN public.fabric_quality q ON q.quality_id=d.quality_id
            LEFT JOIN public.fabric_shade sh ON sh.shade_id=pol.shade_id
            WHERE pol.po_id=:po_id AND pol.company_id=:company_id
            ORDER BY pol.line_no
        """),
        {"po_id": po_id, "company_id": company_id},
    ).mappings()
    return jsonify({"order": _row(order), "lines": [_row(line) for line in lines]})


@operations_bp.post("/procurement/orders/<uuid:po_id>/approve")
@require_internal_company(permission=("procurement", "approve"))
def approve_purchase_order(po_id):
    connection = get_db_connection()
    context = get_security_context()
    order = (
        connection.execute(
            text("""
            SELECT po.status, po.current_version, pov.po_version_id, pov.approval_status
            FROM public.procurement_order po
            JOIN public.procurement_order_version pov
              ON pov.po_id=po.po_id AND pov.version_no=po.current_version
            WHERE po.po_id=:po_id AND po.company_id=:company_id
        """),
            {"po_id": po_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if order is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Purchase order not found"}), 404
    if order["status"] == "APPROVED" and order["approval_status"] == "APPROVED":
        return jsonify({"po_id": str(po_id), "status": "APPROVED"})
    if order["status"] != "DRAFT" or order["approval_status"] != "PENDING":
        return jsonify(
            error={"code": "INVALID_STATUS", "message": "Purchase order is not awaiting approval"}
        ), 409
    line_count = connection.execute(
        text(
            "SELECT COUNT(*) FROM public.procurement_order_line "
            "WHERE po_id=:po_id AND company_id=:company_id"
        ),
        {"po_id": po_id, "company_id": context.company_id},
    ).scalar_one()
    if not line_count:
        return jsonify(error={"code": "EMPTY_ORDER", "message": "Purchase order has no lines"}), 409
    now = datetime.now(UTC)
    connection.execute(
        text("""
            UPDATE public.procurement_order_version
            SET approval_status='APPROVED', approved_by=:user_id, approved_at=:now
            WHERE po_version_id=:version_id
        """),
        {"user_id": context.user_id, "now": now, "version_id": order["po_version_id"]},
    )
    connection.execute(
        text("""
            UPDATE public.procurement_order
            SET status='APPROVED', approved_by=:user_id, approved_at=:now
            WHERE po_id=:po_id AND company_id=:company_id
        """),
        {"user_id": context.user_id, "now": now, "po_id": po_id, "company_id": context.company_id},
    )
    return jsonify({"po_id": str(po_id), "status": "APPROVED"})


@operations_bp.post("/procurement/orders")
@require_internal_company(permission=("procurement", "write"))
def create_purchase_order():
    payload = request.get_json(silent=True) or {}
    supplier_id = payload.get("supplier_id")
    mill_id = payload.get("mill_id")
    po_number = str(payload.get("po_number", "")).strip()
    lines = payload.get("lines")
    if (
        not supplier_id
        or not mill_id
        or not po_number
        or not isinstance(lines, list)
        or not lines
        or any(not isinstance(line, dict) for line in lines)
    ):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "supplier_id, mill_id, po_number and lines are required",
            }
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    mill = (
        connection.execute(
            text("SELECT mill_name, procurement_status FROM public.mill WHERE mill_id = :mill_id"),
            {"mill_id": mill_id},
        )
        .mappings()
        .one_or_none()
    )
    if mill is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Mill not found"}), 404
    if mill["mill_name"] in {"Cadini", "Jtex"}:
        return jsonify(
            error={
                "code": "PROCUREMENT_FROZEN",
                "message": "New Cadini/Jtex procurement is prohibited",
            }
        ), 409
    if mill["mill_name"] == "Raymond":
        relationship = connection.execute(
            text(
                """
                SELECT 1 FROM public.mill_supplier_relationship
                WHERE mill_id = :mill_id
                  AND supplier_id = :supplier_id
                  AND status = 'ACTIVE'
                  AND territory_code = 'Maharashtra'
                  AND valid_from <= CURRENT_DATE
                  AND valid_to IS NULL
                  AND is_direct_purchase_allowed = FALSE
                """
            ),
            {"mill_id": mill_id, "supplier_id": supplier_id},
        ).scalar_one_or_none()
    else:
        relationship = None

    supplier_name = connection.execute(
        text(
            "SELECT supplier_name FROM public.supplier "
            "WHERE supplier_id=:supplier_id AND status='ACTIVE'"
        ),
        {"supplier_id": supplier_id},
    ).scalar_one_or_none()
    if supplier_name is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Active supplier not found"}), 404

    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="PURCHASE_ORDER_CREATED",
        source_type="PURCHASE_ORDER",
        payload=payload,
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for another operation",
            }
        ), 409
    po_id = claim.source_id
    if claim.replay:
        row = (
            connection.execute(
                text(
                    "SELECT po_id, company_id, po_number, status, current_version, created_at "
                    "FROM public.procurement_order WHERE po_id=:id AND company_id=:company_id"
                ),
                {"id": po_id, "company_id": context.company_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_RECORD_MISSING",
                    "message": "Purchase order replay target is missing",
                }
            ), 409
        return jsonify(_row(row))
    version_id = uuid4()
    now = datetime.now(UTC)
    connection.execute(
        text(
            """
            INSERT INTO public.procurement_order
              (po_id, company_id, supplier_id, mill_id, po_number, status,
               current_version, created_by, created_at)
            VALUES
              (:po_id, :company_id, :supplier_id, :mill_id, :po_number, 'DRAFT',
               1, :created_by, :created_at)
            """
        ),
        {
            "po_id": po_id,
            "company_id": context.company_id,
            "supplier_id": supplier_id,
            "mill_id": mill_id,
            "po_number": po_number,
            "created_by": context.user_id,
            "created_at": now,
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO public.procurement_order_version
              (po_version_id, po_id, version_no, payload, approval_status, created_at)
            VALUES
              (:version_id, :po_id, 1, CAST(:payload AS JSONB), 'PENDING', :created_at)
            """
        ),
        {
            "version_id": version_id,
            "po_id": po_id,
            "payload": __import__("json").dumps(payload),
            "created_at": now,
        },
    )
    for line_no, line in enumerate(lines, start=1):
        if not line.get("raw_description"):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": f"Line {line_no} requires raw_description",
                }
            ), 400
        if not line.get("design_id"):
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": f"Line {line_no} requires design_id"}
            ), 400
        design = (
            connection.execute(
                text("""
                SELECT d.design_number, d.design_name, m.mill_name
                FROM public.fabric_design d JOIN public.mill m ON m.mill_id=d.mill_id
                WHERE d.design_id=:design_id AND d.status='ACTIVE'
            """),
                {"design_id": line["design_id"]},
            )
            .mappings()
            .one_or_none()
        )
        if design is None:
            return jsonify(
                error={"code": "NOT_FOUND", "message": f"Line {line_no} design not found"}
            ), 404
        validation_error = purchase_validation_error(
            mill_name=mill["mill_name"],
            supplier_name=supplier_name,
            design_number=design["design_number"],
            design_name=design["design_name"],
            design_mill_name=design["mill_name"],
            relationship_approved=relationship is not None,
        )
        if validation_error:
            return jsonify(error={"code": "PROCUREMENT_POLICY", "message": validation_error}), 409
        quantity_error = validate_purchase_quantity(line)
        if quantity_error:
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": f"Line {line_no}: {quantity_error}",
                }
            ), 400
        connection.execute(
            text(
                """
                INSERT INTO public.procurement_order_line
                  (po_line_id, company_id, po_id, line_no, design_id, shade_id,
                   raw_description, requested_metres, requested_taka_count,
                   requested_roll_count, unit_code, rate, currency_code)
                VALUES
                  (:line_id, :company_id, :po_id, :line_no, :design_id, :shade_id,
                   :raw_description, :requested_metres, :requested_taka_count,
                   :requested_roll_count, :unit_code, :rate, :currency_code)
                """
            ),
            {
                "line_id": uuid4(),
                "company_id": context.company_id,
                "po_id": po_id,
                "line_no": line_no,
                "design_id": line.get("design_id"),
                "shade_id": line.get("shade_id"),
                "raw_description": line["raw_description"],
                "requested_metres": line.get("requested_metres"),
                "requested_taka_count": line.get("requested_taka_count"),
                "requested_roll_count": line.get("requested_roll_count", 0),
                "unit_code": line.get("unit_code", "TAKA"),
                "rate": line.get("rate"),
                "currency_code": line.get("currency_code", "INR"),
            },
        )
    row = (
        connection.execute(
            text(
                """
                SELECT po_id, company_id, po_number, status, current_version, created_at
                FROM public.procurement_order
                WHERE po_id = :po_id
                """
            ),
            {"po_id": po_id},
        )
        .mappings()
        .one()
    )
    return jsonify(_row(row)), 201


@operations_bp.post("/receipts")
@require_internal_company(permission=("receiving", "write"))
def create_receipt():
    payload = request.get_json(silent=True) or {}
    po_id = payload.get("po_id")
    lines = payload.get("lines")
    if (
        not po_id
        or not isinstance(lines, list)
        or not lines
        or any(not isinstance(line, dict) for line in lines)
    ):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "po_id and lines are required"}
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    po = connection.execute(
        text(
            """
            SELECT po_id
            FROM public.procurement_order
            WHERE po_id = :po_id AND company_id = :company_id
            """
        ),
        {"po_id": po_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if po is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Purchase order not found"}), 404

    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="GOODS_RECEIPT_CREATED",
        source_type="GOODS_RECEIPT",
        payload=payload,
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for a different operation",
            }
        ), 409
    receipt_id = claim.source_id
    if claim.replay:
        row = (
            connection.execute(
                text(
                    "SELECT receipt_id, company_id, po_id, received_at, status, notes "
                    "FROM public.goods_receipt WHERE receipt_id=:id AND company_id=:company_id"
                ),
                {"id": receipt_id, "company_id": context.company_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_RECORD_MISSING",
                    "message": "Receipt replay target is missing",
                }
            ), 409
        return jsonify(_row(row))

    now = datetime.now(UTC)
    connection.execute(
        text(
            """
            INSERT INTO public.goods_receipt
              (receipt_id, company_id, po_id, received_at, received_by, status, notes)
            VALUES
              (:receipt_id, :company_id, :po_id, :received_at, :received_by,
               'PENDING_VERIFICATION', :notes)
            """
        ),
        {
            "receipt_id": receipt_id,
            "company_id": context.company_id,
            "po_id": po_id,
            "received_at": now,
            "received_by": context.user_id,
            "notes": payload.get("notes"),
        },
    )
    accepted_units = 0
    for line in lines:
        po_line = (
            connection.execute(
                text(
                    """
                SELECT po_line_id, design_id, shade_id, requested_taka_count,
                       requested_roll_count
                FROM public.procurement_order_line
                WHERE po_line_id = :po_line_id AND po_id = :po_id AND company_id = :company_id
                """
                ),
                {
                    "po_line_id": line.get("po_line_id"),
                    "po_id": po_id,
                    "company_id": context.company_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if po_line is None:
            return jsonify(
                error={
                    "code": "INVALID_PO_LINE",
                    "message": "Receipt line does not belong to this PO",
                }
            ), 409
        receipt_line = dict(line)
        accepted_taka = receipt_line.get("accepted_taka_count", 0)
        accepted_roll = receipt_line.get("accepted_roll_count", 0)
        rejected_taka = receipt_line.get("rejected_taka_count", 0)
        rejected_roll = receipt_line.get("rejected_roll_count", 0)
        receipt_line.setdefault("physical_taka_count", accepted_taka + rejected_taka)
        receipt_line.setdefault("physical_roll_count", accepted_roll + rejected_roll)
        receipt_line["accepted_metres"] = (
            Decimal(str(accepted_taka)) * Decimal("1.6")
            + Decimal(str(accepted_roll)) * Decimal("2.5")
            if receipt_line.get("accepted_metres") is None
            else receipt_line["accepted_metres"]
        )
        error = validate_receipt_quantities(receipt_line)
        if error:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": error}), 400
        physical_taka = receipt_line["physical_taka_count"]
        physical_roll = receipt_line["physical_roll_count"]
        design_matches = line.get("design_id", str(po_line["design_id"])) == str(
            po_line["design_id"]
        )
        flags = discrepancy_flags(
            ordered_takas=int(po_line["requested_taka_count"] or 0),
            ordered_rolls=int(po_line["requested_roll_count"] or 0),
            physical_takas=physical_taka,
            physical_rolls=physical_roll,
            accepted_takas=accepted_taka,
            accepted_rolls=accepted_roll,
            rejected_takas=rejected_taka,
            rejected_rolls=rejected_roll,
            design_matches=design_matches,
        )
        if not design_matches:
            accepted_taka = 0
            accepted_roll = 0
            rejected_taka = physical_taka
            rejected_roll = physical_roll
            receipt_line["accepted_metres"] = Decimal("0")
        reason = ";".join(flags) or line.get("discrepancy_reason")
        receipt_line_id = uuid4()
        connection.execute(
            text(
                """
                INSERT INTO public.goods_receipt_line
                  (receipt_line_id, receipt_id, po_line_id, physical_taka_count,
                   physical_roll_count, declared_metres, accepted_taka_count,
                   accepted_roll_count, accepted_metres, rejected_taka_count,
                   rejected_roll_count, rejected_metres, discrepancy_reason)
                VALUES
                  (:receipt_line_id, :receipt_id, :po_line_id, :physical_taka,
                   :physical_roll, :declared_metres, :accepted_taka,
                   :accepted_roll, :accepted_metres, :rejected_taka,
                   :rejected_roll, :rejected_metres, :reason)
                """
            ),
            {
                "receipt_line_id": receipt_line_id,
                "receipt_id": receipt_id,
                "po_line_id": po_line["po_line_id"],
                "physical_taka": physical_taka,
                "physical_roll": physical_roll,
                "declared_metres": line.get("declared_metres"),
                "accepted_taka": accepted_taka,
                "accepted_roll": accepted_roll,
                "accepted_metres": line.get("accepted_metres"),
                "rejected_taka": rejected_taka,
                "rejected_roll": rejected_roll,
                "rejected_metres": line.get("rejected_metres"),
                "reason": reason,
            },
        )
        for unit_type, count in (("TAKA", accepted_taka), ("ROLL", accepted_roll)):
            for _ in range(count):
                unit_id = uuid4()
                internal_code = (
                    f"{context.company_id.hex[:8]}-{receipt_id.hex[:8]}-{accepted_units + 1:06d}"
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO public.inventory_unit
                          (unit_id, company_id, design_id, shade_id, unit_type,
                           internal_code, measured_metres, source_receipt_line_id,
                           unit_status, created_at)
                        VALUES
                          (:unit_id, :company_id, :design_id, :shade_id, :unit_type,
                           :internal_code, :measured_metres, :receipt_line_id,
                          'QUARANTINED', :created_at)
                        """
                    ),
                    {
                        "unit_id": unit_id,
                        "company_id": context.company_id,
                        "design_id": po_line["design_id"],
                        "shade_id": po_line["shade_id"],
                        "unit_type": unit_type,
                        "internal_code": internal_code,
                        "measured_metres": Decimal("1.6")
                        if unit_type == "TAKA"
                        else Decimal("2.5"),
                        "receipt_line_id": receipt_line_id,
                        "created_at": now,
                    },
                )
                accepted_units += 1
    row = (
        connection.execute(
            text(
                """
                SELECT receipt_id, company_id, po_id, received_at, status, notes
                FROM public.goods_receipt
                WHERE receipt_id = :receipt_id
                """
            ),
            {"receipt_id": receipt_id},
        )
        .mappings()
        .one()
    )
    return jsonify(_row(row)), 201


@operations_bp.get("/inventory/availability")
@require_internal_company(permission=("inventory", "read"))
def inventory_availability():
    company_id = get_security_context().company_id
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            WITH unit_balance AS (
              SELECT unit_id, SUM(taka_delta) AS takas, SUM(roll_delta) AS rolls,
                     SUM(COALESCE(quantity_metres, 0)) AS metres
              FROM public.stock_movement
              WHERE company_id = :company_id AND unit_id IS NOT NULL
              GROUP BY unit_id
            ), active_reservations AS (
              SELECT ru.unit_id, COUNT(*) AS reservation_count
              FROM public.reservation_unit ru
              JOIN public.inventory_reservation r USING (reservation_id)
              WHERE r.company_id = :company_id AND r.status = 'ACTIVE'
              GROUP BY ru.unit_id
            )
            SELECT d.design_id, d.design_number, d.design_name, u.shade_id,
                   sh.shade_name, u.location_id, loc.location_name, u.unit_type,
                   SUM(CASE WHEN u.unit_type='TAKA' THEN ub.takas ELSE ub.rolls END)
                     AS on_hand_units,
                   SUM(CASE WHEN u.unit_status='RESERVED'
                            THEN COALESCE(ar.reservation_count, 0) ELSE 0 END) AS reserved_units,
                   SUM(CASE WHEN u.unit_type='TAKA' THEN ub.takas ELSE ub.rolls END)
                     - SUM(CASE WHEN u.unit_status='RESERVED'
                                THEN COALESCE(ar.reservation_count, 0) ELSE 0 END)
                     AS available_units,
                   SUM(ub.metres) AS on_hand_metres,
                   SUM(ub.metres) - SUM(CASE WHEN u.unit_status='RESERVED'
                                             THEN ub.metres ELSE 0 END) AS available_metres
            FROM unit_balance ub
            JOIN public.inventory_unit u ON u.unit_id=ub.unit_id AND u.company_id=:company_id
            JOIN public.fabric_design d ON d.design_id=u.design_id
            LEFT JOIN public.fabric_shade sh ON sh.shade_id=u.shade_id
            LEFT JOIN public.inventory_location loc ON loc.location_id=u.location_id
            LEFT JOIN active_reservations ar ON ar.unit_id=u.unit_id
            GROUP BY d.design_id, d.design_number, d.design_name, u.shade_id,
                     sh.shade_name, u.location_id, loc.location_name, u.unit_type
            HAVING SUM(CASE WHEN u.unit_type='TAKA' THEN ub.takas ELSE ub.rolls END) > 0
            ORDER BY d.design_number, sh.shade_name, loc.location_name, u.unit_type
            """
            ),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.get("/inventory/movements")
@require_internal_company(permission=("inventory", "read"))
def inventory_movements():
    company_id = get_security_context().company_id
    limit = min(max(request.args.get("limit", 100, type=int), 1), 500)
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT m.movement_id, m.company_id, m.unit_id, m.design_id,
                   d.design_number, d.design_name, u.shade_id, u.location_id,
                   m.movement_type, m.quantity_metres, m.taka_delta, m.roll_delta,
                   m.source_type, m.source_id, m.idempotency_key, m.occurred_at,
                   m.actor_user_id, m.reason
            FROM public.stock_movement m
            JOIN public.fabric_design d ON d.design_id=m.design_id
            LEFT JOIN public.inventory_unit u ON u.unit_id=m.unit_id
            WHERE m.company_id=:company_id
            ORDER BY m.occurred_at DESC, m.movement_id DESC
            LIMIT :limit
        """),
            {"company_id": company_id, "limit": limit},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.get("/inventory/locations")
@require_internal_company(permission=("inventory", "read"))
def inventory_locations():
    company_id = get_security_context().company_id
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT location_id, parent_location_id, location_code, location_name, status
            FROM public.inventory_location WHERE company_id=:company_id
            ORDER BY location_code
        """),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.post("/inventory/locations")
@require_internal_company(permission=("inventory", "write"))
def create_inventory_location():
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("location_code", "")).strip()
    name = str(payload.get("location_name", "")).strip()
    if not code or not name:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "location_code and location_name are required",
            }
        ), 400
    context = get_security_context()
    parent = payload.get("parent_location_id")
    if parent is not None:
        valid_parent = (
            get_db_connection()
            .execute(
                text(
                    "SELECT 1 FROM public.inventory_location "
                    "WHERE location_id=:id AND company_id=:company_id AND status='ACTIVE'"
                ),
                {"id": parent, "company_id": context.company_id},
            )
            .scalar_one_or_none()
        )
        if valid_parent is None:
            return jsonify(
                error={
                    "code": "INVALID_PARENT",
                    "message": "Parent location is outside this company",
                }
            ), 409
    location_id = uuid4()
    get_db_connection().execute(
        text("""
            INSERT INTO public.inventory_location
              (location_id, company_id, parent_location_id, location_code, location_name, status)
            VALUES (:id, :company_id, :parent_id, :code, :name, 'ACTIVE')
        """),
        {
            "id": location_id,
            "company_id": context.company_id,
            "parent_id": parent,
            "code": code,
            "name": name,
        },
    )
    return jsonify(
        {
            "location_id": str(location_id),
            "location_code": code,
            "location_name": name,
            "status": "ACTIVE",
        }
    ), 201


@operations_bp.post("/inventory/adjustments")
@require_internal_company(permission=("inventory", "write"))
def adjust_inventory():
    payload = request.get_json(silent=True) or {}
    context = get_security_context()
    key = request.headers.get("Idempotency-Key", "")
    try:
        request_key = str(UUID(key))
    except (ValueError, TypeError, AttributeError):
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    design_id = payload.get("design_id")
    shade_id = payload.get("shade_id")
    location_id = payload.get("location_id")
    unit_type = str(payload.get("unit_type", ""))
    direction = str(payload.get("direction", "")).upper()
    quantity = payload.get("quantity_units")
    reason = str(payload.get("reason", "")).strip()
    if (
        not design_id
        or unit_type not in {"TAKA", "ROLL"}
        or direction not in {"ADD", "REMOVE"}
        or not isinstance(quantity, int)
        or isinstance(quantity, bool)
        or quantity <= 0
        or not reason
    ):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": (
                    "design, unit type, direction, positive quantity and reason are required"
                ),
            }
        ), 400
    connection = get_db_connection()
    design = connection.execute(
        text("SELECT design_id FROM public.fabric_design WHERE design_id=:id AND status='ACTIVE'"),
        {"id": design_id},
    ).scalar_one_or_none()
    if design is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Fabric design not found"}), 404
    if location_id is not None:
        location = connection.execute(
            text(
                "SELECT 1 FROM public.inventory_location "
                "WHERE location_id=:id AND company_id=:company_id AND status='ACTIVE'"
            ),
            {"id": location_id, "company_id": context.company_id},
        ).scalar_one_or_none()
        if location is None:
            return jsonify(
                error={"code": "INVALID_LOCATION", "message": "Location is outside this company"}
            ), 409
    idempotency_key = f"inventory-adjustment:{context.company_id}:{request_key}"
    prior = (
        connection.execute(
            text(
                "SELECT source_id, source_type, payload FROM public.business_event "
                "WHERE idempotency_key=:key"
            ),
            {"key": idempotency_key},
        )
        .mappings()
        .one_or_none()
    )
    request_body = {
        "design_id": str(design_id),
        "shade_id": str(shade_id) if shade_id else None,
        "location_id": str(location_id) if location_id else None,
        "unit_type": unit_type,
        "direction": direction,
        "quantity_units": quantity,
        "reason": reason,
    }
    if prior is not None:
        if prior["source_type"] != "INVENTORY_ADJUSTMENT" or prior["payload"] != request_body:
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_CONFLICT",
                    "message": "Key was already used for another adjustment",
                }
            ), 409
        return jsonify(
            {"adjustment_id": str(prior["source_id"]), "status": "POSTED", "duplicate": True}
        )
    adjustment_id = uuid4()
    inserted_event = connection.execute(
        text("""
            INSERT INTO public.business_event
              (event_id, company_id, event_type, source_type, source_id, occurred_at,
               correlation_id, idempotency_key, payload)
            VALUES (:event_id, :company_id, 'INVENTORY_ADJUSTED', 'INVENTORY_ADJUSTMENT',
                    :source_id, :now, :correlation_id, :key, CAST(:payload AS JSONB))
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING event_id
        """),
        {
            "event_id": uuid4(),
            "company_id": context.company_id,
            "source_id": adjustment_id,
            "now": datetime.now(UTC),
            "correlation_id": uuid4(),
            "key": idempotency_key,
            "payload": json.dumps(request_body),
        },
    ).scalar_one_or_none()
    if inserted_event is None:
        prior = (
            connection.execute(
                text(
                    "SELECT source_id, source_type, payload FROM public.business_event "
                    "WHERE idempotency_key=:key"
                ),
                {"key": idempotency_key},
            )
            .mappings()
            .one_or_none()
        )
        if (
            prior is None
            or prior["source_type"] != "INVENTORY_ADJUSTMENT"
            or prior["payload"] != request_body
        ):
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_CONFLICT",
                    "message": "Key was already used for another adjustment",
                }
            ), 409
        return jsonify(
            {"adjustment_id": str(prior["source_id"]), "status": "POSTED", "duplicate": True}
        )
    metres_per_unit = unit_metres(unit_type)
    if direction == "REMOVE":
        units = list(
            connection.execute(
                text("""
                SELECT u.unit_id FROM public.inventory_unit u
                WHERE u.company_id=:company_id AND u.design_id=:design_id
                  AND (:shade_id IS NULL OR u.shade_id=:shade_id)
                  AND (:location_id IS NULL OR u.location_id=:location_id)
                  AND u.unit_type=:unit_type AND u.unit_status='AVAILABLE'
                  AND (SELECT COALESCE(
                         SUM(CASE WHEN :unit_type='TAKA'
                                  THEN m.taka_delta ELSE m.roll_delta END), 0)
                       FROM public.stock_movement m
                       WHERE m.unit_id=u.unit_id AND m.company_id=:company_id) > 0
                ORDER BY u.created_at, u.unit_id
                LIMIT :quantity FOR UPDATE SKIP LOCKED
            """),
                {
                    "company_id": context.company_id,
                    "design_id": design_id,
                    "shade_id": shade_id,
                    "location_id": location_id,
                    "unit_type": unit_type,
                    "quantity": quantity,
                },
            ).scalars()
        )
        if len(units) != quantity:
            return jsonify(
                error={
                    "code": "INSUFFICIENT_AVAILABLE_STOCK",
                    "message": "Adjustment would make stock negative or remove reserved stock",
                }
            ), 409
    else:
        units = [uuid4() for _ in range(quantity)]
    for index, unit_id in enumerate(units):
        if direction == "ADD":
            connection.execute(
                text("""
                    INSERT INTO public.inventory_unit
                      (unit_id, company_id, design_id, shade_id, unit_type, internal_code,
                       measured_metres, location_id, source_receipt_line_id,
                       unit_status, created_at)
                    VALUES (:unit_id, :company_id, :design_id, :shade_id, :unit_type,
                            :internal_code, :metres, :location_id, NULL, 'AVAILABLE', :now)
                """),
                {
                    "unit_id": unit_id,
                    "company_id": context.company_id,
                    "design_id": design_id,
                    "shade_id": shade_id,
                    "unit_type": unit_type,
                    "internal_code": f"ADJ-{adjustment_id.hex[:12]}-{index + 1:04d}",
                    "metres": metres_per_unit,
                    "location_id": location_id,
                    "now": datetime.now(UTC),
                },
            )
        else:
            connection.execute(
                text(
                    "UPDATE public.inventory_unit SET unit_status='WRITTEN_OFF' "
                    "WHERE unit_id=:unit_id AND company_id=:company_id "
                    "AND unit_status='AVAILABLE'"
                ),
                {"unit_id": unit_id, "company_id": context.company_id},
            )
        delta = 1 if direction == "ADD" else -1
        connection.execute(
            text("""
                INSERT INTO public.stock_movement
                  (movement_id, company_id, unit_id, design_id, movement_type,
                   quantity_metres, taka_delta, roll_delta, source_type, source_id,
                   idempotency_key, occurred_at, actor_user_id, reason)
                VALUES (:movement_id, :company_id, :unit_id, :design_id, :movement_type,
                        :metres, :taka_delta, :roll_delta, 'INVENTORY_ADJUSTMENT', :source_id,
                        :idempotency_key, :now, :actor_id, :reason)
            """),
            {
                "movement_id": uuid4(),
                "company_id": context.company_id,
                "unit_id": unit_id,
                "design_id": design_id,
                "movement_type": "ADJUSTMENT_IN" if delta > 0 else "ADJUSTMENT_OUT",
                "metres": metres_per_unit * delta,
                "taka_delta": delta if unit_type == "TAKA" else 0,
                "roll_delta": delta if unit_type == "ROLL" else 0,
                "source_id": adjustment_id,
                "idempotency_key": f"{idempotency_key}:{index}",
                "now": datetime.now(UTC),
                "actor_id": context.user_id,
                "reason": reason,
            },
        )
    return jsonify(
        {
            "adjustment_id": str(adjustment_id),
            "status": "POSTED",
            "direction": direction,
            "quantity_units": quantity,
            "quantity_metres": str(metres_per_unit * quantity),
        }
    ), 201


@operations_bp.get("/sales/orders")
@require_internal_company(permission=("sales", "read"))
def list_sales_orders():
    company_id = get_security_context().company_id
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT sales_order_id, company_id, customer_account_id,
                   agent_id, status, created_at
            FROM public.sales_order
            WHERE company_id = :company_id
            ORDER BY created_at DESC
            """
            ),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.get("/sales/orders/<uuid:order_id>")
@require_internal_company(permission=("sales", "read"))
def get_sales_order(order_id):
    context = get_security_context()
    connection = get_db_connection()
    order = (
        connection.execute(
            text("""
            SELECT sales_order_id, company_id, customer_account_id, status, created_at
            FROM public.sales_order WHERE sales_order_id=:id AND company_id=:company_id
        """),
            {"id": order_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if order is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Sales order not found"}), 404
    lines = connection.execute(
        text("""
            SELECT sol.order_line_id, sol.design_id, sol.shade_id, sol.ordered_metres,
                   sol.ordered_taka_count, sol.ordered_roll_count, sol.rate,
                   d.design_number, d.design_name
            FROM public.sales_order_version sov
            JOIN public.sales_order_line sol USING (order_version_id)
            LEFT JOIN public.fabric_design d USING (design_id)
            WHERE sov.sales_order_id=:id AND sov.version_no=(
                SELECT MAX(latest.version_no) FROM public.sales_order_version latest
                WHERE latest.sales_order_id=:id
            )
            ORDER BY sol.order_line_id
        """),
        {"id": order_id},
    ).mappings()
    return jsonify({"order": _row(order), "lines": [_row(line) for line in lines]})


@operations_bp.post("/sales/orders")
@require_internal_company(permission=("sales", "write"))
def create_sales_order():
    payload = request.get_json(silent=True) or {}
    customer_account_id = payload.get("customer_account_id")
    enquiry_id = payload.get("enquiry_id")
    lines = payload.get("lines")
    if (not customer_account_id and not enquiry_id) or not isinstance(lines, list) or not lines:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "customer_account_id and lines are required",
            }
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    enquiry = None
    if enquiry_id:
        enquiry = (
            connection.execute(
                text("""
                SELECT enquiry_id, customer_account_id, status, source_reference
                FROM public.sales_enquiry
                WHERE enquiry_id=:enquiry_id AND company_id=:company_id
            """),
                {"enquiry_id": enquiry_id, "company_id": context.company_id},
            )
            .mappings()
            .one_or_none()
        )
        if enquiry is None:
            return jsonify(
                error={"code": "NOT_FOUND", "message": "Customer enquiry not found"}
            ), 404
        if customer_account_id and str(customer_account_id) != str(enquiry["customer_account_id"]):
            return jsonify(
                error={
                    "code": "ENQUIRY_CUSTOMER_MISMATCH",
                    "message": "Order customer differs from enquiry customer",
                }
            ), 409
        customer_account_id = enquiry["customer_account_id"]
    account = connection.execute(
        text(
            """
            SELECT customer_account_id
            FROM public.customer_company_account
            WHERE customer_account_id = :account_id AND company_id = :company_id
              AND account_status = 'ACTIVE'
            """
        ),
        {"account_id": customer_account_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if account is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Customer account not found"}), 404

    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="SALES_ORDER_CREATED",
        source_type="SALES_ORDER",
        payload=payload,
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for a different operation",
            }
        ), 409
    order_id = claim.source_id
    if claim.replay:
        row = (
            connection.execute(
                text(
                    "SELECT sales_order_id, company_id, customer_account_id, agent_id, "
                    "status, created_at "
                    "FROM public.sales_order WHERE sales_order_id=:id AND company_id=:company_id"
                ),
                {"id": order_id, "company_id": context.company_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_RECORD_MISSING",
                    "message": "Order replay target is missing",
                }
            ), 409
        return jsonify(_row(row))
    if enquiry is not None and enquiry["status"] != "OPEN":
        return jsonify(
            error={"code": "ENQUIRY_NOT_OPEN", "message": "Only open enquiries can be converted"}
        ), 409
    version_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO public.sales_order
              (sales_order_id, company_id, customer_account_id, agent_id, status, created_at)
            VALUES
              (:order_id, :company_id, :customer_account_id, :agent_id, 'DRAFT', :created_at)
            """
        ),
        {
            "order_id": order_id,
            "company_id": context.company_id,
            "customer_account_id": customer_account_id,
            "agent_id": payload.get("agent_id"),
            "created_at": datetime.now(UTC),
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO public.sales_order_version
              (order_version_id, sales_order_id, version_no, approval_status)
            VALUES (:version_id, :order_id, 1, 'PENDING')
            """
        ),
        {"version_id": version_id, "order_id": order_id},
    )
    for line in lines:
        design = connection.execute(
            text("SELECT 1 FROM public.fabric_design WHERE design_id=:id AND status='ACTIVE'"),
            {"id": line.get("design_id")},
        ).scalar_one_or_none()
        if not line.get("design_id") or design is None:
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Every sales line requires an active canonical design_id",
                }
            ), 400
        quantities = []
        try:
            for name in ("ordered_metres", "ordered_taka_count", "ordered_roll_count"):
                raw = line.get(name)
                quantities.append(Decimal(str(raw)) if raw is not None else Decimal("0"))
            rate = Decimal(str(line.get("rate", "0")))
            if (
                any(not value.is_finite() or value < 0 for value in quantities)
                or not rate.is_finite()
                or rate < 0
            ):
                raise ValueError
        except (TypeError, ValueError):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Quantities and rate must be finite non-negative numbers",
                }
            ), 400
        if sum(value > 0 for value in quantities) != 1:
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "A sales line requires exactly one positive quantity basis",
                }
            ), 400
        if (
            quantities[1] != quantities[1].to_integral_value()
            or quantities[2] != quantities[2].to_integral_value()
        ):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Taka and roll quantities must be whole counts",
                }
            ), 400
        if line.get("shade_id"):
            shade = connection.execute(
                text(
                    "SELECT 1 FROM public.fabric_shade "
                    "WHERE shade_id=:shade_id AND design_id=:design_id"
                ),
                {"shade_id": line["shade_id"], "design_id": line["design_id"]},
            ).scalar_one_or_none()
            if shade is None:
                return jsonify(
                    error={
                        "code": "INVALID_SHADE",
                        "message": "Shade does not belong to the selected design",
                    }
                ), 400
        connection.execute(
            text(
                """
                INSERT INTO public.sales_order_line
                  (order_line_id, order_version_id, design_id, shade_id,
                   ordered_metres, ordered_taka_count, ordered_roll_count,
                   rate, rate_unit, description_snapshot)
                VALUES
                  (:line_id, :version_id, :design_id, :shade_id,
                   :ordered_metres, :ordered_taka_count, :ordered_roll_count,
                   :rate, :rate_unit, :description)
                """
            ),
            {
                "line_id": uuid4(),
                "version_id": version_id,
                "design_id": line["design_id"],
                "shade_id": line.get("shade_id"),
                "ordered_metres": line.get("ordered_metres"),
                "ordered_taka_count": line.get("ordered_taka_count"),
                "ordered_roll_count": line.get("ordered_roll_count"),
                "rate": line.get("rate"),
                "rate_unit": line.get("rate_unit", "PER_METRE"),
                "description": line.get("description", ""),
            },
        )
    if enquiry is not None:
        reference = enquiry["source_reference"] or {}
        if isinstance(reference, str):
            reference = json.loads(reference)
        connection.execute(
            text("""
                UPDATE public.sales_enquiry
                SET status='CONVERTED', source_reference=CAST(:reference AS JSONB)
                WHERE enquiry_id=:enquiry_id AND company_id=:company_id AND status='OPEN'
            """),
            {
                "reference": json.dumps({**reference, "converted_sales_order_id": str(order_id)}),
                "enquiry_id": enquiry_id,
                "company_id": context.company_id,
            },
        )
    row = (
        connection.execute(
            text(
                """
                SELECT sales_order_id, company_id, customer_account_id, status, created_at
                FROM public.sales_order
                WHERE sales_order_id = :order_id
                """
            ),
            {"order_id": order_id},
        )
        .mappings()
        .one()
    )
    return jsonify(_row(row)), 201


@operations_bp.post("/sales/orders/<uuid:order_id>/approve")
@require_internal_company(permission=("sales", "approve"))
def approve_sales_order(order_id):
    connection = get_db_connection()
    context = get_security_context()
    order = (
        connection.execute(
            text(
                """
                SELECT sales_order_id, status
                FROM public.sales_order
                WHERE sales_order_id = :order_id AND company_id = :company_id
                """
            ),
            {"order_id": order_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if order is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Sales order not found"}), 404
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="SALES_ORDER_APPROVED",
        source_type="SALES_ORDER",
        payload={"sales_order_id": str(order_id)},
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for a different operation",
            }
        ), 409
    if claim.replay:
        return jsonify(
            {"sales_order_id": str(order_id), "status": order["status"], "duplicate": True}
        )
    if order["status"] != "DRAFT":
        return jsonify(
            error={"code": "INVALID_STATUS", "message": "Only draft orders can be approved"}
        ), 409

    now = datetime.now(UTC)
    version = connection.execute(
        text(
            """
            SELECT order_version_id
            FROM public.sales_order_version
            WHERE sales_order_id = :order_id
            ORDER BY version_no DESC
            LIMIT 1
            """
        ),
        {"order_id": order_id},
    ).scalar_one()
    connection.execute(
        text(
            """
            UPDATE public.sales_order_version
            SET approval_status = 'APPROVED', approved_by = :user_id, approved_at = :approved_at
            WHERE order_version_id = :version_id
            """
        ),
        {"user_id": context.user_id, "approved_at": now, "version_id": version},
    )
    reservation_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO public.inventory_reservation
              (reservation_id, company_id, sales_order_id, status, created_at, created_by)
            VALUES
              (:reservation_id, :company_id, :order_id, 'ACTIVE', :created_at, :created_by)
            """
        ),
        {
            "reservation_id": reservation_id,
            "company_id": context.company_id,
            "order_id": order_id,
            "created_at": now,
            "created_by": context.user_id,
        },
    )
    result = _reserve_sales_order_stock(connection, context, order_id, version, reservation_id)
    status = (
        "PARTIAL"
        if (
            result["backordered_takas"]
            or result["backordered_rolls"]
            or result["backordered_metres"] > 0
        )
        else "APPROVED"
    )
    connection.execute(
        text(
            "UPDATE public.sales_order SET status = :status "
            "WHERE sales_order_id = :order_id AND company_id=:company_id"
        ),
        {"status": status, "order_id": order_id, "company_id": context.company_id},
    )
    return jsonify(
        {
            "sales_order_id": str(order_id),
            "status": status,
            "reserved_units": result["added_units"],
            "reserved_metres": str(result["added_metres"]),
            "backordered_takas": result["backordered_takas"],
            "backordered_rolls": result["backordered_rolls"],
            "backordered_metres": str(result["backordered_metres"]),
        }
    )


@operations_bp.post("/sales/orders/<uuid:order_id>/reserve-backorder")
@require_internal_company(permission=("sales", "approve"))
def reserve_sales_order_backorder(order_id):
    connection = get_db_connection()
    context = get_security_context()
    order = (
        connection.execute(
            text("""
            SELECT sales_order_id, status FROM public.sales_order
            WHERE sales_order_id=:order_id AND company_id=:company_id
            FOR UPDATE
        """),
            {"order_id": order_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if order is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Sales order not found"}), 404
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="SALES_BACKORDER_RESERVED",
        source_type="SALES_ORDER",
        payload={"sales_order_id": str(order_id)},
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for a different operation",
            }
        ), 409
    if claim.replay:
        return jsonify(
            {"sales_order_id": str(order_id), "status": order["status"], "duplicate": True}
        )
    if order["status"] != "PARTIAL":
        return jsonify(
            error={
                "code": "INVALID_STATUS",
                "message": "Only partially reserved orders have backorders",
            }
        ), 409
    version_id = connection.execute(
        text("""
            SELECT order_version_id FROM public.sales_order_version
            WHERE sales_order_id=:order_id ORDER BY version_no DESC LIMIT 1
        """),
        {"order_id": order_id},
    ).scalar_one()
    reservation_id = connection.execute(
        text("""
            SELECT reservation_id FROM public.inventory_reservation
            WHERE company_id=:company_id AND sales_order_id=:order_id AND status='ACTIVE'
            ORDER BY created_at DESC LIMIT 1
        """),
        {"company_id": context.company_id, "order_id": order_id},
    ).scalar_one_or_none()
    if reservation_id is None:
        reservation_id = uuid4()
        connection.execute(
            text("""
                INSERT INTO public.inventory_reservation
                  (reservation_id, company_id, sales_order_id, status, created_at, created_by)
                VALUES (:id, :company_id, :order_id, 'ACTIVE', now(), :user_id)
            """),
            {
                "id": reservation_id,
                "company_id": context.company_id,
                "order_id": order_id,
                "user_id": context.user_id,
            },
        )
    result = _reserve_sales_order_stock(connection, context, order_id, version_id, reservation_id)
    still_backordered = (
        result["backordered_takas"]
        or result["backordered_rolls"]
        or result["backordered_metres"] > 0
    )
    status = "PARTIAL" if still_backordered else "APPROVED"
    connection.execute(
        text(
            "UPDATE public.sales_order SET status=:status "
            "WHERE sales_order_id=:id AND company_id=:company_id"
        ),
        {"status": status, "id": order_id, "company_id": context.company_id},
    )
    return jsonify({"sales_order_id": str(order_id), "status": status, **result})


@operations_bp.get("/sales/invoices")
@require_internal_company(permission=("billing", "read"))
def list_sales_invoices():
    company_id = get_security_context().company_id
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT invoice_id, company_id, sales_order_id, customer_account_id,
                   financial_year, invoice_number, issue_date, due_date, status,
                   taxable_total, tax_total, rounding_adjustment, grand_total
            FROM public.sales_invoice
            WHERE company_id = :company_id
            ORDER BY issue_date DESC NULLS LAST, invoice_number DESC
            """
            ),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.get("/sales/invoices/<uuid:invoice_id>/pdf")
@require_internal_company(permission=("billing", "read"))
def download_invoice_pdf(invoice_id):
    connection = get_db_connection()
    context = get_security_context()
    invoice = (
        connection.execute(
            text("""
            SELECT invoice_number, issue_date, due_date, grand_total, customer_snapshot
            FROM public.sales_invoice
            WHERE invoice_id=:id AND company_id=:company_id
        """),
            {"id": invoice_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if invoice is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Invoice not found"}), 404
    lines = connection.execute(
        text("""
            SELECT description_snapshot, billed_metres, rate, line_total
            FROM public.sales_invoice_line WHERE invoice_id=:id ORDER BY invoice_line_id
        """),
        {"id": invoice_id},
    ).mappings()
    labels = [
        "LoomStack Invoice",
        f"Invoice: {invoice['invoice_number']}",
        f"Issue date: {invoice['issue_date']}",
        f"Due date: {invoice['due_date'] or '30 days from issue'}",
        f"Customer: {invoice['customer_snapshot']}",
        "Items:",
    ]
    labels.extend(
        f"{line['description_snapshot'] or 'Fabric'} | {line['billed_metres'] or 0} m | "
        f"Rate {line['rate']} | Total {line['line_total']}"
        for line in lines
    )
    labels.append(f"Grand total: {invoice['grand_total']}")
    return Response(
        _simple_pdf(labels),
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={invoice['invoice_number']}.pdf"},
    )


@operations_bp.post("/sales/invoices")
@require_internal_company(permission=("billing", "write"))
def issue_invoice():
    payload = request.get_json(silent=True) or {}
    order_id = payload.get("sales_order_id")
    issue_date_value = payload.get("issue_date")
    try:
        issue_date = date.fromisoformat(issue_date_value) if issue_date_value else date.today()
    except (TypeError, ValueError):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "issue_date must be an ISO date"}
        ), 400
    if not order_id:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "sales_order_id is required"}
        ), 400
    try:
        gst_rate = Decimal(str(payload["gst_rate_percent"]))
        if not gst_rate.is_finite() or gst_rate < 0:
            raise ValueError
    except (KeyError, ValueError, TypeError):
        return jsonify(
            error={
                "code": "TAX_POLICY_REQUIRED",
                "message": "Supply a non-negative GST rate explicitly; no tax rate is assumed.",
            }
        ), 409
    if not payload.get("tax_policy_confirmed") or not str(payload.get("hsn") or "").strip():
        return jsonify(
            error={
                "code": "TAX_POLICY_REQUIRED",
                "message": "Confirm tax policy and supply the verified HSN before invoicing.",
            }
        ), 409
    if (
        not str(payload.get("seller_state_code") or "").strip()
        or not str(payload.get("place_of_supply_state_code") or "").strip()
    ):
        return jsonify(
            error={
                "code": "TAX_POLICY_REQUIRED",
                "message": "Seller and place of supply state codes are required for GST split.",
            }
        ), 409
    discounts = payload.get("discounts")
    if discounts and payload.get("discount_confirmed") is not True:
        return jsonify(
            error={
                "code": "DISCOUNT_CONFIRMATION_REQUIRED",
                "message": "Bill-wise discounts require explicit confirmation",
            }
        ), 409

    connection = get_db_connection()
    context = get_security_context()
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="SALES_INVOICE_ISSUED",
        source_type="SALES_ORDER",
        payload=payload,
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for a different operation",
            }
        ), 409
    if claim.replay:
        replay = (
            connection.execute(
                text(
                    "SELECT invoice_id, invoice_number, financial_year, grand_total "
                    "FROM public.sales_invoice WHERE invoice_id=:id AND company_id=:company_id"
                ),
                {"id": claim.source_id, "company_id": context.company_id},
            )
            .mappings()
            .one_or_none()
        )
        if replay is None:
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_RECORD_MISSING",
                    "message": "Invoice replay target is missing",
                }
            ), 409
        return jsonify(_row(replay))
    order = (
        connection.execute(
            text(
                """
            SELECT so.sales_order_id, so.customer_account_id, so.status,
                   cca.credit_days
            FROM public.sales_order so
            JOIN public.customer_company_account cca
              ON cca.customer_account_id=so.customer_account_id
             AND cca.company_id=so.company_id
            WHERE so.sales_order_id = :order_id AND so.company_id = :company_id
            FOR UPDATE OF so
            """
            ),
            {"order_id": order_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if order is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Sales order not found"}), 404
    if order["status"] != "APPROVED":
        return jsonify(
            error={
                "code": "NOT_APPROVED",
                "message": "Sales order must be approved before invoicing",
            }
        ), 409
    existing_invoice = connection.execute(
        text(
            "SELECT invoice_id FROM public.sales_invoice "
            "WHERE sales_order_id=:order_id AND company_id=:company_id"
        ),
        {"order_id": order_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if existing_invoice is not None:
        return jsonify(
            error={
                "code": "ORDER_ALREADY_INVOICED",
                "message": "This order already has an invoice.",
            }
        ), 409

    company = connection.execute(
        text("SELECT company_code FROM public.company WHERE company_id = :company_id"),
        {"company_id": context.company_id},
    ).scalar_one()
    prefix = invoice_prefix(company)
    if not prefix:
        return jsonify(
            error={
                "code": "CONFIGURATION_ERROR",
                "message": "Company invoice prefix is not configured",
            }
        ), 409
    fy = financial_year(issue_date)
    connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"{context.company_id}:{fy}"},
    )
    sequence_count = connection.execute(
        text(
            """
            SELECT COUNT(*)
            FROM public.sales_invoice
            WHERE company_id = :company_id AND financial_year = :fy
            """
        ),
        {"company_id": context.company_id, "fy": fy},
    ).scalar_one()
    invoice_number = format_invoice_number(fy, prefix, int(sequence_count) + 1)

    invoice_id = claim.source_id
    taxable_total = Decimal("0")
    tax_total = Decimal("0")
    version_id = connection.execute(
        text(
            """
            SELECT order_version_id
            FROM public.sales_order_version
            WHERE sales_order_id = :order_id
            ORDER BY version_no DESC
            LIMIT 1
            """
        ),
        {"order_id": order_id},
    ).scalar_one()
    lines = connection.execute(
        text(
            """
            SELECT order_line_id, design_id, ordered_metres, ordered_taka_count,
                   ordered_roll_count, rate, description_snapshot
            FROM public.sales_order_line
            WHERE order_version_id = :version_id
            """
        ),
        {"version_id": version_id},
    ).mappings()
    line_rows = list(lines)
    allowed_line_ids = {str(line["order_line_id"]) for line in line_rows}
    if not isinstance(discounts, (dict, type(None))):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "discounts must map order line IDs to amounts",
            }
        ), 400
    if any(str(key) not in allowed_line_ids for key in (discounts or {})):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "Discount refers to an order line outside this order",
            }
        ), 400
    connection.execute(
        text(
            """
            INSERT INTO public.sales_invoice
              (invoice_id, company_id, sales_order_id, customer_account_id,
               financial_year, invoice_number, issue_date, due_date, status,
               seller_snapshot, customer_snapshot, tax_snapshot,
               taxable_total, tax_total, rounding_adjustment, grand_total)
            VALUES
              (:invoice_id, :company_id, :order_id, :customer_account_id,
               :fy, :invoice_number, :issue_date, :due_date, 'ISSUED',
               CAST(:seller AS JSONB), CAST(:customer AS JSONB), CAST(:tax AS JSONB),
               :taxable_total, :tax_total, :rounding, :grand_total)
            """
        ),
        {
            "invoice_id": invoice_id,
            "company_id": context.company_id,
            "order_id": order_id,
            "customer_account_id": order["customer_account_id"],
            "fy": fy,
            "invoice_number": invoice_number,
            "issue_date": issue_date,
            "due_date": issue_date
            + timedelta(days=order["credit_days"] if order["credit_days"] is not None else 30),
            "seller": "{}",
            "customer": "{}",
            "tax": json.dumps(
                {
                    "gst_rate_percent": str(gst_rate),
                    "seller_state_code": str(payload["seller_state_code"]).strip(),
                    "place_of_supply_state_code": str(
                        payload["place_of_supply_state_code"]
                    ).strip(),
                    "hsn": str(payload["hsn"]).strip(),
                    "policy_confirmed": True,
                }
            ),
            "taxable_total": Decimal("0"),
            "tax_total": Decimal("0"),
            "rounding": Decimal("0"),
            "grand_total": Decimal("0"),
        },
    )
    discount_map = discounts if isinstance(discounts, dict) else {}
    for line in line_rows:
        quantity = Decimal(
            str(
                line["ordered_metres"]
                or line["ordered_taka_count"]
                or line["ordered_roll_count"]
                or 0
            )
        )
        rate = Decimal(str(line["rate"] or 0))
        try:
            discount = Decimal(str(discount_map.get(str(line["order_line_id"]), 0)))
            gross = quantity * rate
            if not discount.is_finite() or discount < 0 or discount > gross:
                raise ValueError
        except (ValueError, TypeError):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Each line discount must be between zero and the line amount",
                }
            ), 400
        taxable = round_up(gross - discount)
        tax_components = gst_tax_split(
            taxable,
            gst_rate,
            str(payload.get("seller_state_code", "")),
            str(payload.get("place_of_supply_state_code", "")),
        )
        line_tax = sum(
            (
                Decimal(tax_components["CGST"]),
                Decimal(tax_components["SGST"]),
                Decimal(tax_components["IGST"]),
            )
        )
        line_total = round_up(taxable + line_tax)
        taxable_total += taxable
        tax_total += line_tax
        connection.execute(
            text(
                """
                INSERT INTO public.sales_invoice_line
                  (invoice_line_id, invoice_id, order_line_id, design_id,
                   description_snapshot, hsn, billed_metres, billed_taka_count,
                   billed_roll_count, rate, discount_amount, taxable_value,
                   tax_components, line_total)
                VALUES
                  (:line_id, :invoice_id, :order_line_id, :design_id,
                   :description, :hsn, :billed_metres, :billed_taka,
                   :billed_roll, :rate, :discount, :taxable,
                   CAST(:tax_components AS JSONB), :line_total)
                """
            ),
            {
                "line_id": uuid4(),
                "invoice_id": invoice_id,
                "order_line_id": line["order_line_id"],
                "design_id": line["design_id"],
                "description": line["description_snapshot"],
                "hsn": payload.get("hsn"),
                "billed_metres": line["ordered_metres"],
                "billed_taka": line["ordered_taka_count"],
                "billed_roll": line["ordered_roll_count"],
                "rate": rate,
                "discount": discount,
                "taxable": taxable,
                "tax_components": json.dumps(tax_components),
                "line_total": line_total,
            },
        )
    raw_grand = taxable_total + tax_total
    grand_total = round_up(raw_grand, 0)
    rounding = grand_total - raw_grand
    connection.execute(
        text(
            """
            UPDATE public.sales_invoice
            SET taxable_total = :taxable_total, tax_total = :tax_total,
                rounding_adjustment = :rounding, grand_total = :grand_total
            WHERE invoice_id = :invoice_id
            """
        ),
        {
            "taxable_total": taxable_total,
            "tax_total": tax_total,
            "rounding": rounding,
            "grand_total": grand_total,
            "invoice_id": invoice_id,
        },
    )
    accounting_status = post_sales_invoice(connection, context.company_id, invoice_id)
    return jsonify(
        {
            "invoice_id": str(invoice_id),
            "invoice_number": invoice_number,
            "financial_year": fy,
            "grand_total": str(grand_total),
            "accounting_status": accounting_status,
        }
    ), 201


@operations_bp.get("/sales/enquiries")
@require_customer_portal
def list_customer_enquiries():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT enquiry_id, company_id, customer_account_id,
                   source_channel, source_reference, status
            FROM public.sales_enquiry
            WHERE company_id = :company_id
              AND customer_account_id = :customer_account_id
            ORDER BY enquiry_id
            """
            ),
            {
                "company_id": context.company_id,
                "customer_account_id": context.customer_account_id,
            },
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.get("/internal/sales/enquiries")
@require_internal_company(permission=("sales", "read"))
def list_internal_enquiries():
    company_id = get_security_context().company_id
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT e.enquiry_id, e.company_id, e.customer_account_id,
                   i.display_name AS customer_name, e.source_channel,
                   e.source_reference, e.status
            FROM public.sales_enquiry e
            JOIN public.customer_company_account a
              ON a.customer_account_id=e.customer_account_id
             AND a.company_id=e.company_id
            JOIN public.customer_identity i USING (customer_identity_id)
            WHERE e.company_id=:company_id
            ORDER BY e.enquiry_id DESC
        """),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@operations_bp.post("/internal/sales/enquiries")
@require_internal_company(permission=("sales", "write"))
def create_internal_enquiry():
    payload = request.get_json(silent=True) or {}
    customer_id = payload.get("customer_account_id")
    design_id = payload.get("design_id")
    quantity = payload.get("quantity")
    unit = str(payload.get("unit", "METRE")).upper()
    unit = str(payload.get("unit", "METRE")).upper()
    if not customer_id or not design_id or unit not in {"TAKA", "ROLL", "METRE"}:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "customer, design and supported quantity unit are required",
            }
        ), 400
    try:
        amount = Decimal(str(quantity))
        if not amount.is_finite() or amount <= 0:
            raise ValueError
    except Exception:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "quantity must be a positive number"}
        ), 400
    if unit in {"TAKA", "ROLL"} and amount != amount.to_integral_value():
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "Taka and roll quantities must be whole units",
            }
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    account = connection.execute(
        text(
            "SELECT 1 FROM public.customer_company_account "
            "WHERE customer_account_id=:id AND company_id=:company_id "
            "AND account_status='ACTIVE'"
        ),
        {"id": customer_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    design = connection.execute(
        text("SELECT 1 FROM public.fabric_design WHERE design_id=:id AND status='ACTIVE'"),
        {"id": design_id},
    ).scalar_one_or_none()
    if account is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Customer account not found"}), 404
    if design is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Fabric design not found"}), 404
    source = {
        "design_id": str(design_id),
        "quantity": str(amount),
        "unit": unit,
        "note": str(payload.get("note", "")).strip(),
    }
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="SALES_ENQUIRY_CREATED",
        source_type="SALES_ENQUIRY",
        payload=payload,
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for a different operation",
            }
        ), 409
    if claim.replay:
        return jsonify({"enquiry_id": str(claim.source_id), "status": "OPEN", "duplicate": True})
    connection.execute(
        text("""
            INSERT INTO public.sales_enquiry
              (enquiry_id, company_id, customer_account_id, source_channel,
               source_reference, status)
            VALUES (:id, :company_id, :customer_id, 'INTERNAL', CAST(:reference AS JSONB), 'OPEN')
        """),
        {
            "id": claim.source_id,
            "company_id": context.company_id,
            "customer_id": customer_id,
            "reference": json.dumps(source),
        },
    )
    return jsonify({"enquiry_id": str(claim.source_id), "status": "OPEN"}), 201


@operations_bp.post("/internal/sales/enquiries/<uuid:enquiry_id>/close")
@require_internal_company(permission=("sales", "write"))
def close_internal_enquiry(enquiry_id):
    context = get_security_context()
    changed = (
        get_db_connection()
        .execute(
            text("""
            UPDATE public.sales_enquiry SET status='CLOSED'
            WHERE enquiry_id=:id AND company_id=:company_id AND status='OPEN'
            RETURNING enquiry_id
        """),
            {"id": enquiry_id, "company_id": context.company_id},
        )
        .scalar_one_or_none()
    )
    if changed is None:
        return jsonify(
            error={"code": "NOT_FOUND_OR_CLOSED", "message": "Open enquiry not found"}
        ), 404
    return jsonify({"enquiry_id": str(enquiry_id), "status": "CLOSED"})


@operations_bp.post("/sales/enquiries")
@require_customer_portal
def create_customer_enquiry():
    payload = request.get_json(silent=True) or {}
    design_id = payload.get("design_id")
    quantity = payload.get("quantity")
    unit = str(payload.get("unit", "METRE")).upper()
    if not design_id or quantity is None:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "design_id and quantity are required",
            }
        ), 400
    try:
        quantity = Decimal(str(quantity))
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "quantity must be a positive finite number",
            }
        ), 400
    if unit not in {"METRE", "TAKA", "ROLL"} or (
        unit in {"TAKA", "ROLL"} and quantity != quantity.to_integral_value()
    ):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "Unit must be METRE, TAKA or ROLL; roll and taka counts must be whole.",
            }
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    design = connection.execute(
        text(
            """
            SELECT design_id
            FROM public.fabric_design
            WHERE design_id = :design_id
              AND status = 'ACTIVE'
            """
        ),
        {"design_id": design_id},
    ).scalar_one_or_none()
    if design is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Fabric design not found"}), 404
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="CUSTOMER_ENQUIRY_CREATED",
        source_type="SALES_ENQUIRY",
        payload={"design_id": str(design_id), "quantity": str(quantity), "unit": unit},
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": "Key was already used for a different operation",
            }
        ), 409
    if claim.replay:
        return jsonify({"enquiry_id": str(claim.source_id), "status": "OPEN", "duplicate": True})
    enquiry_id = claim.source_id
    connection.execute(
        text(
            """
            INSERT INTO public.sales_enquiry
              (enquiry_id, company_id, customer_account_id,
               source_channel, source_reference, status)
            VALUES
              (:enquiry_id, :company_id, :customer_account_id,
               'CUSTOMER_PORTAL', :source_reference, 'OPEN')
            """
        ),
        {
            "enquiry_id": enquiry_id,
            "company_id": context.company_id,
            "customer_account_id": context.customer_account_id,
            "source_reference": json.dumps(
                {"design_id": str(design_id), "quantity": str(quantity), "unit": unit}
            ),
        },
    )
    return jsonify(
        {
            "enquiry_id": str(enquiry_id),
            "status": "OPEN",
            "source_channel": "CUSTOMER_PORTAL",
        }
    ), 201


@operations_bp.get("/customers/<uuid:customer_account_id>/history")
@require_internal_company(permission=("sales", "read"))
def customer_order_history(customer_account_id):
    context = get_security_context()
    connection = get_db_connection()
    account = connection.execute(
        text(
            "SELECT customer_account_id FROM public.customer_company_account "
            "WHERE customer_account_id=:id AND company_id=:company_id"
        ),
        {"id": customer_account_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if account is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Customer account not found"}), 404
    orders = connection.execute(
        text("""
            SELECT so.sales_order_id, so.status, so.created_at,
                   si.invoice_id, si.invoice_number, si.issue_date, si.grand_total,
                   COALESCE(SUM(pa.amount) FILTER (WHERE pa.reversed_at IS NULL), 0) AS paid_total,
                   si.grand_total - COALESCE(
                       SUM(pa.amount) FILTER (WHERE pa.reversed_at IS NULL), 0
                   ) AS outstanding
            FROM public.sales_order so
            LEFT JOIN public.sales_invoice si
              ON si.sales_order_id=so.sales_order_id AND si.company_id=so.company_id
            LEFT JOIN public.payment_allocation pa
              ON pa.invoice_id=si.invoice_id AND pa.company_id=si.company_id
            WHERE so.company_id=:company_id AND so.customer_account_id=:customer_id
            GROUP BY so.sales_order_id, si.invoice_id
            ORDER BY so.created_at DESC
        """),
        {"company_id": context.company_id, "customer_id": customer_account_id},
    ).mappings()
    return jsonify([_row(row) for row in orders])
