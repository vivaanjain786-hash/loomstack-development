import json
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.domain.business_rules import (
    financial_year,
    gst_tax_split,
    invoice_prefix,
    round_up,
)
from app.domain.procurement import (
    discrepancy_flags,
    purchase_validation_error,
    validate_purchase_quantity,
    validate_receipt_quantities,
)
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

    po_id = uuid4()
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

    receipt_id = uuid4()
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
            for sequence in range(count):
                unit_id = uuid4()
                internal_code = (
                    f"{context.company_id.hex[:8]}-{receipt_id.hex[:8]}"
                    f"-{accepted_units + sequence + 1:06d}"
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
                           'QUARANTINE', :created_at)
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
        accepted_units += accepted_taka + accepted_roll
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
            SELECT d.design_id, d.design_number, u.unit_type,
                   COUNT(*) FILTER (WHERE u.unit_status = 'AVAILABLE') AS available_units,
                   COUNT(*) FILTER (WHERE u.unit_status = 'RESERVED') AS reserved_units
            FROM public.inventory_unit u
            JOIN public.fabric_design d ON d.design_id = u.design_id
            WHERE u.company_id = :company_id
            GROUP BY d.design_id, d.design_number, u.unit_type
            ORDER BY d.design_number
            """
            ),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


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


@operations_bp.post("/sales/orders")
@require_internal_company(permission=("sales", "write"))
def create_sales_order():
    payload = request.get_json(silent=True) or {}
    customer_account_id = payload.get("customer_account_id")
    lines = payload.get("lines")
    if not customer_account_id or not isinstance(lines, list) or not lines:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "customer_account_id and lines are required",
            }
        ), 400

    connection = get_db_connection()
    context = get_security_context()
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

    order_id = uuid4()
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
        if not line.get("design_id"):
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Every sales line requires design_id"}
            ), 400
        if (
            not line.get("ordered_taka_count")
            and not line.get("ordered_metres")
            and not line.get("ordered_roll_count")
        ):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Every sales line requires a quantity",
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
    reserved = 0
    lines = connection.execute(
        text(
            """
            SELECT order_line_id, design_id, shade_id, ordered_taka_count, ordered_roll_count
            FROM public.sales_order_line
            WHERE order_version_id = :version_id
            """
        ),
        {"version_id": version},
    ).mappings()
    for line in lines:
        needed = int(line["ordered_taka_count"] or 0) + int(line["ordered_roll_count"] or 0)
        units = connection.execute(
            text(
                """
                SELECT unit_id
                FROM public.inventory_unit
                WHERE company_id = :company_id
                  AND design_id = :design_id
                  AND (:shade_id IS NULL OR shade_id = :shade_id)
                  AND unit_status = 'AVAILABLE'
                ORDER BY created_at
                LIMIT :needed
                """
            ),
            {
                "company_id": context.company_id,
                "design_id": line["design_id"],
                "shade_id": line["shade_id"],
                "needed": needed,
            },
        ).scalars()
        for unit_id in units:
            connection.execute(
                text(
                    """
                    INSERT INTO public.reservation_unit (reservation_id, unit_id)
                    VALUES (:reservation_id, :unit_id)
                    """
                ),
                {"reservation_id": reservation_id, "unit_id": unit_id},
            )
            connection.execute(
                text(
                    """
                    UPDATE public.inventory_unit
                    SET unit_status = 'RESERVED'
                    WHERE unit_id = :unit_id
                    """
                ),
                {"unit_id": unit_id},
            )
            reserved += 1
    connection.execute(
        text("UPDATE public.sales_order SET status = 'APPROVED' WHERE sales_order_id = :order_id"),
        {"order_id": order_id},
    )
    return jsonify(
        {"sales_order_id": str(order_id), "status": "APPROVED", "reserved_units": reserved}
    )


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
                   financial_year, invoice_number, issue_date, status,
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


@operations_bp.post("/sales/invoices")
@require_internal_company(permission=("billing", "write"))
def issue_invoice():
    payload = request.get_json(silent=True) or {}
    order_id = payload.get("sales_order_id")
    issue_date_value = payload.get("issue_date")
    issue_date = date.fromisoformat(issue_date_value) if issue_date_value else date.today()
    if not order_id:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "sales_order_id is required"}
        ), 400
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
    order = (
        connection.execute(
            text(
                """
            SELECT sales_order_id, customer_account_id, status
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
    if order["status"] != "APPROVED":
        return jsonify(
            error={
                "code": "NOT_APPROVED",
                "message": "Sales order must be approved before invoicing",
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
    last = connection.execute(
        text(
            """
            SELECT invoice_number
            FROM public.sales_invoice
            WHERE company_id = :company_id AND financial_year = :fy
            ORDER BY invoice_number DESC
            LIMIT 1
            """
        ),
        {"company_id": context.company_id, "fy": fy},
    ).scalar_one_or_none()
    next_number = 1
    if last:
        try:
            next_number = int(last.rsplit("-", 1)[-1]) + 1
        except (ValueError, IndexError):
            next_number = 1
    invoice_number = f"{prefix}-{next_number:06d}"

    invoice_id = uuid4()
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
    connection.execute(
        text(
            """
            INSERT INTO public.sales_invoice
              (invoice_id, company_id, sales_order_id, customer_account_id,
               financial_year, invoice_number, issue_date, status,
               seller_snapshot, customer_snapshot, tax_snapshot,
               taxable_total, tax_total, rounding_adjustment, grand_total)
            VALUES
              (:invoice_id, :company_id, :order_id, :customer_account_id,
               :fy, :invoice_number, :issue_date, 'ISSUED',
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
            "seller": "{}",
            "customer": "{}",
            "tax": "{}",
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
        discount = Decimal(str(discount_map.get(str(line["order_line_id"]), 0)))
        taxable = round_up(quantity * rate - discount)
        tax_components = gst_tax_split(
            taxable,
            payload.get("gst_rate_percent", "0"),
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
    grand_total = round_up(raw_grand)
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
    return jsonify(
        {
            "invoice_id": str(invoice_id),
            "invoice_number": invoice_number,
            "financial_year": fy,
            "grand_total": str(grand_total),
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


@operations_bp.post("/sales/enquiries")
@require_customer_portal
def create_customer_enquiry():
    payload = request.get_json(silent=True) or {}
    design_id = payload.get("design_id")
    quantity = payload.get("quantity")
    if not design_id or quantity is None:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "design_id and quantity are required",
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
    enquiry_id = uuid4()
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
            "source_reference": __import__("json").dumps(
                {"design_id": design_id, "quantity": quantity}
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
