from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.domain.accounting_repository import (
    post_credit_debit_note,
    post_customer_payment,
)
from app.domain.business_rules import financial_year, round_up
from app.domain.dispatch import delivery_status_error, dispatch_quantity_error
from app.security.idempotency import claim_business_event
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_internal_company,
)

core_bp = Blueprint("core_workflows", __name__)


def _row(row):
    result = dict(row)
    for key, value in result.items():
        if hasattr(value, "isoformat"):
            result[key] = value.isoformat()
        elif isinstance(value, Decimal):
            result[key] = str(value)
    return result


@core_bp.get("/dispatches")
@require_internal_company(permission=("dispatch", "read"))
def list_dispatches():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT d.dispatch_id, d.company_id, d.sales_order_id, d.invoice_id,
                   d.status, d.dispatched_at, d.delivery_status, d.delivered_at,
                   d.transporter_id, challan.challan_number, lr.lr_number,
                   lr.lr_date, lr.handed_to_customer_at
            FROM public.sales_dispatch d
            LEFT JOIN public.customer_delivery_challan challan
              ON challan.dispatch_id=d.dispatch_id AND challan.company_id=d.company_id
            LEFT JOIN public.lr_record lr
              ON lr.dispatch_id=d.dispatch_id AND lr.company_id=d.company_id
            WHERE d.company_id=:company_id
            ORDER BY d.dispatched_at DESC NULLS LAST, d.dispatch_id DESC
        """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@core_bp.get("/transporters")
@require_internal_company(permission=("dispatch", "read"))
def list_transporters():
    rows = (
        get_db_connection()
        .execute(
            text(
                "SELECT transporter_id, name FROM public.transporter "
                "WHERE status='ACTIVE' ORDER BY name"
            )
        )
        .mappings()
    )
    return jsonify([_row(row) for row in rows])


@core_bp.post("/receipts/<uuid:receipt_id>/verify")
@require_internal_company(permission=("receiving", "approve"))
def verify_receipt(receipt_id):
    payload = request.get_json(silent=True) or {}
    connection = get_db_connection()
    context = get_security_context()
    receipt = (
        connection.execute(
            text(
                """
            SELECT receipt_id, status
            FROM public.goods_receipt
            WHERE receipt_id = :receipt_id AND company_id = :company_id
            """
            ),
            {"receipt_id": receipt_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if receipt is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Receipt not found"}), 404
    if receipt["status"] == "VERIFIED":
        return jsonify(
            error={"code": "ALREADY_VERIFIED", "message": "Receipt is already verified"}
        ), 409
    if receipt["status"] != "PENDING_VERIFICATION":
        return jsonify(
            error={"code": "INVALID_STATUS", "message": "Receipt cannot be verified"}
        ), 409

    now = datetime.now(UTC)

    units = connection.execute(
        text(
            """
            SELECT u.unit_id, u.design_id, u.measured_metres, u.unit_type,
                   gl.accepted_taka_count, gl.accepted_roll_count
            FROM public.inventory_unit u
            JOIN public.goods_receipt_line gl
              ON gl.receipt_line_id = u.source_receipt_line_id
            JOIN public.goods_receipt gr ON gr.receipt_id = gl.receipt_id
            WHERE gr.receipt_id = :receipt_id
              AND gr.company_id = :company_id
              AND u.unit_status = 'QUARANTINED'
            """
        ),
        {"receipt_id": receipt_id, "company_id": context.company_id},
    ).mappings()
    verified_units = 0
    for unit in units:
        connection.execute(
            text(
                """
                UPDATE public.inventory_unit
                SET unit_status = 'AVAILABLE'
                WHERE unit_id = :unit_id AND company_id = :company_id
                """
            ),
            {"unit_id": unit["unit_id"], "company_id": context.company_id},
        )
        taka_delta = 1 if unit["unit_type"] == "TAKA" else 0
        roll_delta = 1 if unit["unit_type"] == "ROLL" else 0
        connection.execute(
            text(
                """
                INSERT INTO public.stock_movement
                  (movement_id, company_id, unit_id, design_id, movement_type,
                   quantity_metres, taka_delta, roll_delta, source_type, source_id,
                   idempotency_key, occurred_at, actor_user_id, reason)
                VALUES
                  (:movement_id, :company_id, :unit_id, :design_id, 'RECEIPT_IN',
                   :quantity_metres, :taka_delta, :roll_delta, 'GOODS_RECEIPT',
                   :source_id, :idempotency_key, :occurred_at, :actor_user_id, :reason)
                """
            ),
            {
                "movement_id": uuid4(),
                "company_id": context.company_id,
                "unit_id": unit["unit_id"],
                "design_id": unit["design_id"],
                "quantity_metres": unit["measured_metres"],
                "taka_delta": taka_delta,
                "roll_delta": roll_delta,
                "source_id": receipt_id,
                "idempotency_key": f"receipt:{receipt_id}:{unit['unit_id']}",
                "occurred_at": now,
                "actor_user_id": context.user_id,
                "reason": str(payload.get("reason", "Receipt verified")),
            },
        )
        verified_units += 1
    connection.execute(
        text(
            """
            UPDATE public.goods_receipt
            SET status = 'VERIFIED', notes = COALESCE(:reason, notes)
            WHERE receipt_id = :receipt_id AND company_id = :company_id
            """
        ),
        {
            "reason": payload.get("reason"),
            "receipt_id": receipt_id,
            "company_id": context.company_id,
        },
    )
    return jsonify(
        {"receipt_id": str(receipt_id), "status": "VERIFIED", "verified_units": verified_units}
    )


@core_bp.post("/payments")
@require_internal_company(permission=("billing", "write"))
def create_payment():
    payload = request.get_json(silent=True) or {}
    customer_account_id = payload.get("customer_account_id")
    try:
        amount = Decimal(str(payload.get("amount", "0")))
        if not amount.is_finite():
            raise ValueError
    except (ValueError, TypeError):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "amount must be a finite number"}
        ), 400
    allocations = payload.get("allocations", [])
    if not customer_account_id or amount <= 0:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "customer_account_id and positive amount are required",
            }
        ), 400
    if not isinstance(allocations, list):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "allocations must be a list"}
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    account = connection.execute(
        text(
            """
            SELECT customer_account_id
            FROM public.customer_company_account
            WHERE customer_account_id = :account_id
              AND company_id = :company_id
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
        event_type="CUSTOMER_PAYMENT_RECORDED",
        source_type="PAYMENT_RECEIPT",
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
        receipt = (
            connection.execute(
                text(
                    "SELECT payment_receipt_id, amount FROM public.payment_receipt "
                    "WHERE payment_receipt_id=:id AND company_id=:company_id"
                ),
                {"id": claim.source_id, "company_id": context.company_id},
            )
            .mappings()
            .one_or_none()
        )
        if receipt is None:
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_RECORD_MISSING",
                    "message": "Payment replay target is missing",
                }
            ), 409
        return jsonify(
            {
                "payment_receipt_id": str(receipt["payment_receipt_id"]),
                "amount": str(receipt["amount"]),
                "duplicate": True,
            }
        )

    allocated_total = Decimal("0")
    for allocation in allocations:
        try:
            allocation_amount = Decimal(str(allocation.get("amount", "0")))
            if not allocation_amount.is_finite():
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Allocation amounts must be finite numbers",
                }
            ), 400
        if allocation_amount <= 0:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Allocation amounts must be positive"}
            ), 400
        allocated_total += allocation_amount
    if allocated_total > amount:
        return jsonify(
            error={"code": "OVER_ALLOCATION", "message": "Allocations exceed receipt amount"}
        ), 409

    receipt_id = claim.source_id
    now = datetime.now(UTC)
    connection.execute(
        text(
            """
            INSERT INTO public.payment_receipt
              (payment_receipt_id, company_id, customer_account_id, receipt_date,
               amount, payment_mode, reference, status)
            VALUES
              (:receipt_id, :company_id, :customer_account_id, :receipt_date,
               :amount, :payment_mode, :reference, 'POSTED')
            """
        ),
        {
            "receipt_id": receipt_id,
            "company_id": context.company_id,
            "customer_account_id": customer_account_id,
            "receipt_date": payload.get("receipt_date", date.today()),
            "amount": round_up(amount),
            "payment_mode": payload.get("payment_mode", "BANK"),
            "reference": payload.get("reference"),
        },
    )
    for allocation in allocations:
        invoice_id = allocation.get("invoice_id")
        allocation_amount = round_up(Decimal(str(allocation["amount"])))
        invoice = (
            connection.execute(
                text(
                    """
                SELECT invoice_id, customer_account_id, grand_total
                FROM public.sales_invoice
                WHERE invoice_id = :invoice_id
                  AND company_id = :company_id
                  AND customer_account_id = :customer_account_id
                FOR UPDATE
                """
                ),
                {
                    "invoice_id": invoice_id,
                    "company_id": context.company_id,
                    "customer_account_id": customer_account_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if invoice is None:
            return jsonify(
                error={"code": "NOT_FOUND", "message": "Invoice not found for customer"}
            ), 404
        paid = connection.execute(
            text(
                """
                SELECT COALESCE(SUM(amount), 0)
                FROM public.payment_allocation
                WHERE invoice_id = :invoice_id
                  AND company_id = :company_id
                  AND reversed_at IS NULL
                """
            ),
            {"invoice_id": invoice_id, "company_id": context.company_id},
        ).scalar_one()
        outstanding = Decimal(str(invoice["grand_total"] or 0)) - Decimal(str(paid))
        if allocation_amount > outstanding:
            return (
                jsonify(
                    error={
                        "code": "OVER_ALLOCATION",
                        "message": "Allocation exceeds invoice outstanding",
                    }
                ),
                409,
            )
        connection.execute(
            text(
                """
                INSERT INTO public.payment_allocation
                  (payment_allocation_id, company_id, payment_receipt_id,
                   invoice_id, amount, allocated_at)
                VALUES
                  (:allocation_id, :company_id, :receipt_id,
                   :invoice_id, :amount, :allocated_at)
                """
            ),
            {
                "allocation_id": uuid4(),
                "company_id": context.company_id,
                "receipt_id": receipt_id,
                "invoice_id": invoice_id,
                "amount": allocation_amount,
                "allocated_at": now,
            },
        )
    accounting_status = post_customer_payment(connection, context.company_id, receipt_id)
    return jsonify(
        {
            "payment_receipt_id": str(receipt_id),
            "amount": str(round_up(amount)),
            "allocated": str(round_up(allocated_total)),
            "accounting_status": accounting_status,
        }
    ), 201


@core_bp.get("/customers/<uuid:customer_account_id>/outstanding")
@require_internal_company(permission=("billing", "read"))
def customer_outstanding(customer_account_id):
    connection = get_db_connection()
    context = get_security_context()
    account = connection.execute(
        text(
            """
            SELECT customer_account_id
            FROM public.customer_company_account
            WHERE customer_account_id = :account_id
              AND company_id = :company_id
            """
        ),
        {"account_id": customer_account_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if account is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Customer account not found"}), 404
    rows = connection.execute(
        text(
            """
            SELECT i.invoice_id, i.invoice_number, i.issue_date, i.grand_total,
                   COALESCE(SUM(pa.amount), 0) AS allocated
            FROM public.sales_invoice i
            LEFT JOIN public.payment_allocation pa
              ON pa.invoice_id = i.invoice_id
             AND pa.company_id = i.company_id
             AND pa.reversed_at IS NULL
            WHERE i.company_id = :company_id
              AND i.customer_account_id = :account_id
              AND i.status = 'ISSUED'
            GROUP BY i.invoice_id, i.invoice_number, i.issue_date, i.grand_total
            HAVING i.grand_total > COALESCE(SUM(pa.amount), 0)
            ORDER BY i.issue_date, i.invoice_number
            """
        ),
        {"company_id": context.company_id, "account_id": customer_account_id},
    ).mappings()
    invoices = []
    total = Decimal("0")
    for row in rows:
        outstanding = Decimal(str(row["grand_total"] or 0)) - Decimal(str(row["allocated"] or 0))
        total += outstanding
        invoices.append(_row({**row, "outstanding": outstanding}))
    return jsonify(
        {
            "customer_account_id": str(customer_account_id),
            "outstanding": str(round_up(total)),
            "invoices": invoices,
        }
    )


@core_bp.post("/dispatches")
@require_internal_company(permission=("dispatch", "write"))
def create_dispatch():
    payload = request.get_json(silent=True) or {}
    sales_order_id = payload.get("sales_order_id")
    invoice_id = payload.get("invoice_id")
    lines = payload.get("lines")
    if not sales_order_id or not invoice_id or not isinstance(lines, list) or not lines:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "sales_order_id, invoice_id and lines are required",
            }
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="SALES_DISPATCH_CREATED",
        source_type="SALES_DISPATCH",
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
                    "SELECT dispatch_id, status FROM public.sales_dispatch "
                    "WHERE dispatch_id=:id AND company_id=:company_id"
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
                    "message": "Dispatch replay target is missing",
                }
            ), 409
        return jsonify(
            {"dispatch_id": str(claim.source_id), "status": replay["status"], "duplicate": True}
        )
    order = connection.execute(
        text(
            """
            SELECT sales_order_id
            FROM public.sales_order
            WHERE sales_order_id = :order_id
              AND company_id = :company_id
              AND status = 'APPROVED'
            """
        ),
        {"order_id": sales_order_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if order is None:
        return jsonify(
            error={"code": "NOT_FOUND", "message": "Approved sales order not found"}
        ), 404
    invoice = connection.execute(
        text(
            """
                SELECT invoice_id
                FROM public.sales_invoice
                WHERE invoice_id = :invoice_id
                  AND sales_order_id = :order_id
                  AND company_id = :company_id
                  AND status = 'ISSUED'
                """
        ),
        {
            "invoice_id": invoice_id,
            "order_id": sales_order_id,
            "company_id": context.company_id,
        },
    ).scalar_one_or_none()
    if invoice is None:
        return jsonify(
            error={"code": "NOT_FOUND", "message": "Invoice not found for sales order"}
        ), 404

    dispatch_id = claim.source_id
    connection.execute(
        text(
            """
            INSERT INTO public.sales_dispatch
              (dispatch_id, company_id, sales_order_id, invoice_id, status,
               dispatched_at, transporter_id, destination_snapshot,
               approved_by, approved_at)
            VALUES
              (:dispatch_id, :company_id, :order_id, :invoice_id, 'DRAFT',
               NULL, :transporter_id, CAST(:destination AS JSONB),
               NULL, NULL)
            """
        ),
        {
            "dispatch_id": dispatch_id,
            "company_id": context.company_id,
            "order_id": sales_order_id,
            "invoice_id": invoice_id,
            "transporter_id": payload.get("transporter_id"),
            "destination": __import__("json").dumps(payload.get("destination", {})),
        },
    )
    used_unit_ids = set()
    for line in lines:
        try:
            dispatched_taka = int(line.get("dispatched_taka_count", 0))
            dispatched_roll = int(line.get("dispatched_roll_count", 0))
            dispatched_metres = Decimal(str(line.get("dispatched_metres", "0")))
            if (
                dispatched_taka < 0
                or dispatched_roll < 0
                or not dispatched_metres.is_finite()
                or dispatched_metres < 0
            ):
                raise ValueError
        except (ValueError, TypeError):
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Dispatch quantities must be non-negative numbers",
                }
            ), 400
        quantity_error = dispatch_quantity_error(
            dispatched_taka, dispatched_roll, dispatched_metres
        )
        if quantity_error:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": quantity_error}), 400
        order_line = (
            connection.execute(
                text("""
                SELECT sol.design_id, sol.shade_id
                FROM public.sales_order_version sov
                JOIN public.sales_order_line sol USING (order_version_id)
                WHERE sov.sales_order_id=:order_id AND sol.order_line_id=:line_id
            """),
                {"order_id": sales_order_id, "line_id": line.get("order_line_id")},
            )
            .mappings()
            .one_or_none()
        )
        invoice_line = (
            connection.execute(
                text("""
                SELECT il.invoice_line_id, il.design_id
                FROM public.sales_invoice_line il
                JOIN public.sales_invoice invoice USING (invoice_id)
                WHERE invoice.invoice_id=:invoice_id AND invoice.sales_order_id=:order_id
                  AND invoice.company_id=:company_id AND il.order_line_id=:line_id
            """),
                {
                    "invoice_id": invoice_id,
                    "order_id": sales_order_id,
                    "company_id": context.company_id,
                    "line_id": line.get("order_line_id"),
                },
            )
            .mappings()
            .one_or_none()
        )
        if (
            order_line is None
            or invoice_line is None
            or order_line["design_id"] != invoice_line["design_id"]
        ):
            return jsonify(
                error={
                    "code": "INVALID_DISPATCH_LINE",
                    "message": "Each dispatch line must match the selected order and invoice",
                }
            ), 400
        select_units = """
                SELECT u.unit_id, u.unit_type, u.measured_metres
                FROM public.inventory_unit u
                JOIN public.reservation_unit ru ON ru.unit_id = u.unit_id
                JOIN public.inventory_reservation r ON r.reservation_id = ru.reservation_id
                WHERE r.company_id = :company_id
                  AND r.sales_order_id = :order_id
                  AND r.status = 'ACTIVE'
                  AND u.design_id = :design_id
                  AND u.unit_status = 'RESERVED'
                  AND (:shade_id IS NULL OR u.shade_id = :shade_id)
                  AND (:unit_type IS NULL OR u.unit_type=:unit_type)
                ORDER BY u.created_at
                """
        selected_units = []
        for unit_type, needed_count in (("TAKA", dispatched_taka), ("ROLL", dispatched_roll)):
            if needed_count == 0:
                continue
            candidates = connection.execute(
                text(select_units + " LIMIT :candidate_limit FOR UPDATE OF u SKIP LOCKED"),
                {
                    "company_id": context.company_id,
                    "order_id": sales_order_id,
                    "design_id": order_line["design_id"],
                    "shade_id": order_line["shade_id"],
                    "unit_type": unit_type,
                    "candidate_limit": needed_count + len(used_unit_ids),
                },
            ).mappings()
            chosen = 0
            for candidate in candidates:
                if candidate["unit_id"] in used_unit_ids:
                    continue
                selected_units.append(candidate)
                chosen += 1
                if chosen == needed_count:
                    break
        if dispatched_taka == 0 and dispatched_roll == 0 and dispatched_metres > 0:
            candidates = connection.execute(
                text(select_units + " FOR UPDATE OF u SKIP LOCKED"),
                {
                    "company_id": context.company_id,
                    "order_id": sales_order_id,
                    "design_id": order_line["design_id"],
                    "shade_id": order_line["shade_id"],
                    "unit_type": None,
                },
            ).mappings()
            total_metres = Decimal("0")
            for candidate in candidates:
                if candidate["unit_id"] in used_unit_ids:
                    continue
                selected_units.append(candidate)
                total_metres += Decimal(str(candidate["measured_metres"] or 0))
                if total_metres >= dispatched_metres:
                    break
            if total_metres < dispatched_metres:
                selected_units = []
        expected_typed = dispatched_taka + dispatched_roll
        typed_count = sum(1 for unit in selected_units if unit["unit_type"] in {"TAKA", "ROLL"})
        selected_metres = sum(
            (Decimal(str(unit["measured_metres"] or 0)) for unit in selected_units), Decimal("0")
        )
        if typed_count < expected_typed or not selected_units:
            return jsonify(
                error={
                    "code": "INSUFFICIENT_RESERVATION",
                    "message": "No exact reserved stock for dispatch line",
                }
            ), 409
        used_unit_ids.update(unit["unit_id"] for unit in selected_units)
        connection.execute(
            text(
                """
                INSERT INTO public.dispatch_line
                  (dispatch_line_id, dispatch_id, invoice_line_id, order_line_id,
                   design_id, shade_id, dispatched_metres, dispatched_taka_count,
                   dispatched_roll_count)
                VALUES
                  (:dispatch_line_id, :dispatch_id, :invoice_line_id, :order_line_id,
                   :design_id, :shade_id, :dispatched_metres, :dispatched_taka,
                   :dispatched_roll)
                """
            ),
            {
                "dispatch_line_id": uuid4(),
                "dispatch_id": dispatch_id,
                "invoice_line_id": line["invoice_line_id"],
                "order_line_id": line["order_line_id"],
                "design_id": order_line["design_id"],
                "shade_id": order_line["shade_id"],
                "dispatched_metres": selected_metres,
                "dispatched_taka": dispatched_taka,
                "dispatched_roll": dispatched_roll,
            },
        )
    packaging = payload.get("packaging")
    if packaging:
        connection.execute(
            text(
                """
                INSERT INTO public.dispatch_packaging
                  (packaging_id, dispatch_id, bale_count,
                   takka_count_if_known, loose_takka_count, notes)
                VALUES
                  (:packaging_id, :dispatch_id, :bale_count,
                   :takka_count_if_known, :loose_takka_count, :notes)
                """
            ),
            {
                "packaging_id": uuid4(),
                "dispatch_id": dispatch_id,
                "bale_count": int(packaging["bale_count"]),
                "takka_count_if_known": packaging.get("takka_count_if_known"),
                "loose_takka_count": packaging.get("loose_takka_count"),
                "notes": packaging.get("notes"),
            },
        )
    return jsonify({"dispatch_id": str(dispatch_id), "status": "DRAFT"}), 201


@core_bp.post("/dispatches/<uuid:dispatch_id>/finalize")
@require_internal_company(permission=("dispatch", "approve"))
def finalize_dispatch(dispatch_id):
    payload = request.get_json(silent=True) or {}
    connection = get_db_connection()
    context = get_security_context()
    dispatch = (
        connection.execute(
            text(
                """
            SELECT dispatch_id, sales_order_id, invoice_id, status
            FROM public.sales_dispatch
            WHERE dispatch_id = :dispatch_id
              AND company_id = :company_id
            FOR UPDATE
            """
            ),
            {"dispatch_id": dispatch_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if dispatch is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Dispatch not found"}), 404
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="SALES_DISPATCH_FINALIZED",
        source_type="SALES_DISPATCH",
        payload={"dispatch_id": str(dispatch_id), "reason": payload.get("reason", "")},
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
        challan = connection.execute(
            text(
                "SELECT challan_number FROM public.customer_delivery_challan "
                "WHERE dispatch_id=:id AND company_id=:company_id"
            ),
            {"id": dispatch_id, "company_id": context.company_id},
        ).scalar_one_or_none()
        return jsonify(
            {
                "dispatch_id": str(dispatch_id),
                "status": dispatch["status"],
                "challan_number": challan,
                "duplicate": True,
            }
        )
    if dispatch["status"] == "FINAL":
        return jsonify(error={"code": "ALREADY_FINAL", "message": "Dispatch is already final"}), 409
    if dispatch["status"] != "DRAFT":
        return jsonify(
            error={"code": "INVALID_STATUS", "message": "Dispatch cannot be finalized"}
        ), 409

    now = datetime.now(UTC)
    fy = financial_year(now.date())
    allocated = (
        connection.execute(
            text(
                """
            SELECT *
            FROM public.allocate_challan_number(:company_id, :financial_year)
            """
            ),
            {"company_id": context.company_id, "financial_year": fy},
        )
        .mappings()
        .one()
    )
    allocated_data = dict(allocated)
    challan_number = allocated_data.get("challan_number")
    sequence_no = allocated_data.get("sequence_no")
    if not challan_number:
        prefix = allocated_data.get("prefix", "")
        sequence_no = allocated_data.get("next_number") or allocated_data.get("sequence_no")
        challan_number = f"{prefix}-{int(sequence_no):03d}"
    if sequence_no is None:
        sequence_no = int(str(challan_number).rsplit("-", 1)[-1])

    challan_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO public.customer_delivery_challan
              (customer_challan_id, dispatch_id, company_id, financial_year,
               sequence_no, challan_number, finalised_at, status)
            VALUES
              (:challan_id, :dispatch_id, :company_id, :financial_year,
               :sequence_no, :challan_number, :finalised_at, 'FINAL')
            """
        ),
        {
            "challan_id": challan_id,
            "dispatch_id": dispatch_id,
            "company_id": context.company_id,
            "financial_year": fy,
            "sequence_no": sequence_no,
            "challan_number": challan_number,
            "finalised_at": now,
        },
    )
    dispatch_lines = connection.execute(
        text(
            """
            SELECT dispatch_line_id, design_id, shade_id,
                   dispatched_taka_count, dispatched_roll_count,
                   dispatched_metres
            FROM public.dispatch_line
            WHERE dispatch_id = :dispatch_id
            """
        ),
        {"dispatch_id": dispatch_id},
    ).mappings()
    stock_out_units = 0
    for line in dispatch_lines:
        selected_units = []
        for unit_type, needed_count in (
            ("TAKA", int(line["dispatched_taka_count"])),
            ("ROLL", int(line["dispatched_roll_count"])),
        ):
            if needed_count == 0:
                continue
            units = connection.execute(
                text("""
                SELECT u.unit_id, u.unit_type, u.measured_metres
                FROM public.inventory_unit u
                JOIN public.reservation_unit ru ON ru.unit_id = u.unit_id
                JOIN public.inventory_reservation r ON r.reservation_id = ru.reservation_id
                WHERE r.company_id = :company_id
                  AND r.sales_order_id = :order_id
                  AND r.status = 'ACTIVE'
                  AND u.design_id = :design_id
                  AND u.unit_status = 'RESERVED'
                  AND u.unit_type=:unit_type
                  AND (:shade_id IS NULL OR u.shade_id = :shade_id)
                ORDER BY u.created_at
                LIMIT :needed FOR UPDATE OF u SKIP LOCKED
                """),
                {
                    "company_id": context.company_id,
                    "order_id": dispatch["sales_order_id"],
                    "design_id": line["design_id"],
                    "shade_id": line["shade_id"],
                    "unit_type": unit_type,
                    "needed": needed_count,
                },
            ).mappings()
            selected_units.extend(list(units))
        if not selected_units and Decimal(str(line["dispatched_metres"] or 0)) > 0:
            units = connection.execute(
                text("""
                    SELECT u.unit_id, u.unit_type, u.measured_metres
                    FROM public.inventory_unit u
                    JOIN public.reservation_unit ru ON ru.unit_id=u.unit_id
                    JOIN public.inventory_reservation r ON r.reservation_id=ru.reservation_id
                    WHERE r.company_id=:company_id AND r.sales_order_id=:order_id
                      AND r.status='ACTIVE' AND u.design_id=:design_id
                      AND u.unit_status='RESERVED'
                      AND (:shade_id IS NULL OR u.shade_id=:shade_id)
                    ORDER BY u.created_at FOR UPDATE OF u SKIP LOCKED
                """),
                {
                    "company_id": context.company_id,
                    "order_id": dispatch["sales_order_id"],
                    "design_id": line["design_id"],
                    "shade_id": line["shade_id"],
                },
            ).mappings()
            actual_metres = Decimal("0")
            for unit in units:
                selected_units.append(unit)
                actual_metres += Decimal(str(unit["measured_metres"] or 0))
                if actual_metres >= Decimal(str(line["dispatched_metres"])):
                    break
            if actual_metres < Decimal(str(line["dispatched_metres"])):
                selected_units = []
        expected_typed = int(line["dispatched_taka_count"]) + int(line["dispatched_roll_count"])
        if len(selected_units) < expected_typed or not selected_units:
            return jsonify(
                error={
                    "code": "INSUFFICIENT_RESERVATION",
                    "message": "Final dispatch stock is no longer reserved",
                }
            ), 409
        for unit in selected_units:
            connection.execute(
                text(
                    """
                    UPDATE public.inventory_unit
                    SET unit_status = 'DISPATCHED'
                    WHERE unit_id = :unit_id
                      AND company_id = :company_id
                      AND unit_status = 'RESERVED'
                    """
                ),
                {"unit_id": unit["unit_id"], "company_id": context.company_id},
            )
            taka_delta = -1 if unit["unit_type"] == "TAKA" else 0
            roll_delta = -1 if unit["unit_type"] == "ROLL" else 0
            connection.execute(
                text(
                    """
                    INSERT INTO public.stock_movement
                      (movement_id, company_id, unit_id, design_id, movement_type,
                       quantity_metres, taka_delta, roll_delta, source_type, source_id,
                       idempotency_key, occurred_at, actor_user_id, reason)
                    VALUES
                      (:movement_id, :company_id, :unit_id, :design_id, 'DISPATCH_OUT',
                       :quantity_metres, :taka_delta, :roll_delta, 'SALES_DISPATCH',
                       :source_id, :idempotency_key, :occurred_at, :actor_user_id, :reason)
                    """
                ),
                {
                    "movement_id": uuid4(),
                    "company_id": context.company_id,
                    "unit_id": unit["unit_id"],
                    "design_id": line["design_id"],
                    "quantity_metres": unit["measured_metres"],
                    "taka_delta": taka_delta,
                    "roll_delta": roll_delta,
                    "source_id": dispatch_id,
                    "idempotency_key": f"dispatch:{dispatch_id}:{unit['unit_id']}",
                    "occurred_at": now,
                    "actor_user_id": context.user_id,
                    "reason": str(payload.get("reason", "Father-finalised challan")),
                },
            )
            stock_out_units += 1
    connection.execute(
        text(
            """
            UPDATE public.sales_dispatch
            SET status = 'FINAL', dispatched_at = :dispatched_at,
                approved_by = :approved_by, approved_at = :approved_at
            WHERE dispatch_id = :dispatch_id
              AND company_id = :company_id
            """
        ),
        {
            "dispatched_at": now,
            "approved_by": context.user_id,
            "approved_at": now,
            "dispatch_id": dispatch_id,
            "company_id": context.company_id,
        },
    )
    return jsonify(
        {
            "dispatch_id": str(dispatch_id),
            "status": "FINAL",
            "challan_number": challan_number,
            "stock_out_units": stock_out_units,
        }
    )


@core_bp.post("/dispatches/<uuid:dispatch_id>/tracking")
@require_internal_company(permission=("dispatch", "write"))
def record_dispatch_tracking(dispatch_id):
    payload = request.get_json(silent=True) or {}
    transporter_id = payload.get("transporter_id")
    lr_number = str(payload.get("lr_number", "")).strip()
    if not transporter_id or not lr_number:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "transporter_id and lr_number are required",
            }
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    dispatch = (
        connection.execute(
            text(
                "SELECT dispatch_id, status FROM public.sales_dispatch "
                "WHERE dispatch_id=:id AND company_id=:company_id"
            ),
            {"id": dispatch_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if dispatch is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Dispatch not found"}), 404
    if dispatch["status"] != "FINAL":
        return jsonify(
            error={
                "code": "INVALID_STATUS",
                "message": "Finalise dispatch before recording transport tracking",
            }
        ), 409
    transporter = connection.execute(
        text(
            "SELECT transporter_id FROM public.transporter "
            "WHERE transporter_id=:id AND status='ACTIVE'"
        ),
        {"id": transporter_id},
    ).scalar_one_or_none()
    if transporter is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Active transporter not found"}), 404
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="DISPATCH_TRACKING_RECORDED",
        source_type="LR_RECORD",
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
        return jsonify({"lr_id": str(claim.source_id), "lr_number": lr_number, "duplicate": True})
    connection.execute(
        text("""
            INSERT INTO public.lr_record
              (lr_id, company_id, dispatch_id, transporter_id, lr_number, lr_date)
            VALUES (:id, :company_id, :dispatch_id, :transporter_id, :lr_number, :lr_date)
        """),
        {
            "id": claim.source_id,
            "company_id": context.company_id,
            "dispatch_id": dispatch_id,
            "transporter_id": transporter_id,
            "lr_number": lr_number,
            "lr_date": payload.get("lr_date"),
        },
    )
    connection.execute(
        text(
            "UPDATE public.sales_dispatch SET delivery_status='IN_TRANSIT' "
            "WHERE dispatch_id=:id AND company_id=:company_id"
        ),
        {"id": dispatch_id, "company_id": context.company_id},
    )
    return jsonify(
        {"lr_id": str(claim.source_id), "lr_number": lr_number, "delivery_status": "IN_TRANSIT"}
    ), 201


@core_bp.post("/dispatches/<uuid:dispatch_id>/delivery-status")
@require_internal_company(permission=("dispatch", "write"))
def set_dispatch_delivery_status(dispatch_id):
    payload = request.get_json(silent=True) or {}
    status = str(payload.get("status", "")).upper()
    if status not in {"IN_TRANSIT", "DELIVERED", "EXCEPTION"}:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "status must be IN_TRANSIT, DELIVERED or EXCEPTION",
            }
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    dispatch = connection.execute(
        text(
            "SELECT status FROM public.sales_dispatch "
            "WHERE dispatch_id=:id AND company_id=:company_id"
        ),
        {"id": dispatch_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if dispatch is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Dispatch not found"}), 404
    status_error = delivery_status_error(dispatch, status)
    if status_error:
        return jsonify(error={"code": "INVALID_STATUS", "message": status_error}), 409
    document_id = payload.get("proof_document_id")
    if status == "DELIVERED" and not document_id:
        return jsonify(
            error={
                "code": "PROOF_REQUIRED",
                "message": "Attach proof of delivery before marking delivered",
            }
        ), 409
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="DISPATCH_DELIVERY_STATUS_CHANGED",
        source_type="SALES_DISPATCH",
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
        return jsonify(
            {"dispatch_id": str(dispatch_id), "delivery_status": status, "duplicate": True}
        )
    if document_id:
        document = connection.execute(
            text("SELECT storage_key FROM public.document_asset WHERE document_id=:id"),
            {"id": document_id},
        ).scalar_one_or_none()
        if not document or not document.startswith(f"companies/{context.company_id}/documents/"):
            return jsonify(
                error={
                    "code": "DOCUMENT_COMPANY_MISMATCH",
                    "message": "Proof document is not owned by the active company",
                }
            ), 403
        connection.execute(
            text("""
                INSERT INTO public.dispatch_document
                  (dispatch_document_id, company_id, dispatch_id, document_id, document_kind)
                VALUES (:id, :company_id, :dispatch_id, :document_id, 'PROOF_OF_DELIVERY')
                ON CONFLICT (company_id, dispatch_id, document_id) DO NOTHING
            """),
            {
                "id": uuid4(),
                "company_id": context.company_id,
                "dispatch_id": dispatch_id,
                "document_id": document_id,
            },
        )
    connection.execute(
        text("""
            UPDATE public.sales_dispatch
            SET delivery_status=:status,
                delivered_at=CASE WHEN :status='DELIVERED' THEN now() ELSE delivered_at END,
                delivery_acknowledged_by=CASE WHEN :status='DELIVERED' THEN :user_id
                  ELSE delivery_acknowledged_by END
            WHERE dispatch_id=:id AND company_id=:company_id
        """),
        {
            "status": status,
            "user_id": context.user_id,
            "id": dispatch_id,
            "company_id": context.company_id,
        },
    )
    if status == "DELIVERED":
        connection.execute(
            text("""
                UPDATE public.lr_record SET handed_to_customer_at=now()
                WHERE company_id=:company_id AND dispatch_id=:dispatch_id
                  AND handed_to_customer_at IS NULL
            """),
            {"company_id": context.company_id, "dispatch_id": dispatch_id},
        )
    return jsonify({"dispatch_id": str(dispatch_id), "delivery_status": status})


@core_bp.post("/dispatches/<uuid:dispatch_id>/documents")
@require_internal_company(permission=("dispatch", "write"))
def attach_dispatch_document(dispatch_id):
    payload = request.get_json(silent=True) or {}
    document_id = payload.get("document_id")
    kind = str(payload.get("document_kind", "OTHER")).upper()
    if not document_id or kind not in {"DELIVERY_CHALLAN", "PROOF_OF_DELIVERY", "OTHER"}:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "document_id and supported document_kind are required",
            }
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    dispatch = connection.execute(
        text(
            "SELECT dispatch_id FROM public.sales_dispatch "
            "WHERE dispatch_id=:id AND company_id=:company_id"
        ),
        {"id": dispatch_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if dispatch is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Dispatch not found"}), 404
    document_key = connection.execute(
        text("SELECT storage_key FROM public.document_asset WHERE document_id=:id"),
        {"id": document_id},
    ).scalar_one_or_none()
    if not document_key or not document_key.startswith(
        f"companies/{context.company_id}/documents/"
    ):
        return jsonify(
            error={
                "code": "DOCUMENT_COMPANY_MISMATCH",
                "message": "Document is not owned by the active company",
            }
        ), 403
    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="DISPATCH_DOCUMENT_ATTACHED",
        source_type="SALES_DISPATCH",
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
    connection.execute(
        text("""
            INSERT INTO public.dispatch_document
              (dispatch_document_id, company_id, dispatch_id, document_id, document_kind)
            VALUES (:id, :company_id, :dispatch_id, :document_id, :kind)
            ON CONFLICT (company_id, dispatch_id, document_id) DO NOTHING
        """),
        {
            "id": uuid4(),
            "company_id": context.company_id,
            "dispatch_id": dispatch_id,
            "document_id": document_id,
            "kind": kind,
        },
    )
    return jsonify(
        {"dispatch_id": str(dispatch_id), "document_id": str(document_id), "document_kind": kind}
    )


@core_bp.post("/customer-returns")
@require_internal_company(permission=("returns", "write"))
def create_customer_return():
    payload = request.get_json(silent=True) or {}
    dispatch_id = payload.get("dispatch_id")
    invoice_id = payload.get("invoice_id")
    lines = payload.get("lines")
    if not dispatch_id or not invoice_id or not isinstance(lines, list) or not lines:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "dispatch_id, invoice_id and lines are required",
            }
        ), 400
    connection = get_db_connection()
    context = get_security_context()
    dispatch = connection.execute(
        text(
            """
            SELECT dispatch_id
            FROM public.sales_dispatch
            WHERE dispatch_id = :dispatch_id
              AND company_id = :company_id
              AND status = 'FINAL'
            """
        ),
        {"dispatch_id": dispatch_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if dispatch is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Final dispatch not found"}), 404
    invoice = connection.execute(
        text(
            """
            SELECT invoice_id
            FROM public.sales_invoice
            WHERE invoice_id = :invoice_id
              AND company_id = :company_id
              AND status = 'ISSUED'
            """
        ),
        {"invoice_id": invoice_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if invoice is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Invoice not found"}), 404

    return_id = uuid4()
    now = datetime.now(UTC)
    connection.execute(
        text(
            """
            INSERT INTO public.customer_return_case
              (return_case_id, company_id, dispatch_id, invoice_id,
               requested_at, received_at, status)
            VALUES
              (:return_id, :company_id, :dispatch_id, :invoice_id,
               :requested_at, NULL, 'REQUESTED')
            """
        ),
        {
            "return_id": return_id,
            "company_id": context.company_id,
            "dispatch_id": dispatch_id,
            "invoice_id": invoice_id,
            "requested_at": now,
        },
    )
    for line in lines:
        dispatch_line = connection.execute(
            text(
                """
                SELECT dispatch_line_id
                FROM public.dispatch_line
                WHERE dispatch_line_id = :dispatch_line_id
                  AND dispatch_id = :dispatch_id
                """
            ),
            {"dispatch_line_id": line["dispatch_line_id"], "dispatch_id": dispatch_id},
        ).scalar_one_or_none()
        if dispatch_line is None:
            return jsonify(
                error={"code": "INVALID_RETURN_LINE", "message": "Return line is not from dispatch"}
            ), 409
        returned_taka = int(line.get("returned_taka_count", 0))
        returned_roll = int(line.get("returned_roll_count", 0))
        if returned_taka < 0 or returned_roll < 0:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Returned counts cannot be negative"}
            ), 400
        connection.execute(
            text(
                """
                INSERT INTO public.customer_return_line
                  (return_line_id, return_case_id, dispatch_line_id,
                   inventory_unit_id, returned_metres, returned_taka_count,
                   returned_roll_count, condition, saleable_metres,
                   saleable_taka_count, saleable_roll_count, disposition)
                VALUES
                  (:line_id, :return_id, :dispatch_line_id,
                   :inventory_unit_id, :returned_metres, :returned_taka,
                   :returned_roll, :condition, NULL,
                   0, 0, 'PENDING_INSPECTION')
                """
            ),
            {
                "line_id": uuid4(),
                "return_id": return_id,
                "dispatch_line_id": line["dispatch_line_id"],
                "inventory_unit_id": line.get("inventory_unit_id"),
                "returned_metres": line.get("returned_metres"),
                "returned_taka": returned_taka,
                "returned_roll": returned_roll,
                "condition": line.get("condition"),
            },
        )
    return jsonify({"return_case_id": str(return_id), "status": "REQUESTED"}), 201


@core_bp.post("/customer-returns/<uuid:return_id>/approve")
@require_internal_company(permission=("returns", "approve"))
def approve_customer_return(return_id):
    payload = request.get_json(silent=True) or {}
    lines = payload.get("lines")
    if not isinstance(lines, list):
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "lines are required"}), 400
    connection = get_db_connection()
    context = get_security_context()
    return_case = (
        connection.execute(
            text(
                """
            SELECT return_case_id, status
            FROM public.customer_return_case
            WHERE return_case_id = :return_id
              AND company_id = :company_id
            """
            ),
            {"return_id": return_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if return_case is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Return case not found"}), 404
    if return_case["status"] == "APPROVED":
        return jsonify(
            error={"code": "ALREADY_APPROVED", "message": "Return case is already approved"}
        ), 409

    now = datetime.now(UTC)
    restored_units = 0
    for line in lines:
        line_id = line["return_line_id"]
        saleable_taka = int(line.get("saleable_taka_count", 0))
        saleable_roll = int(line.get("saleable_roll_count", 0))
        disposition = str(line.get("disposition", "BLOCKED"))
        if disposition not in {"SALEABLE", "BLOCKED", "DAMAGED"}:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Invalid return disposition"}
            ), 400
        unit_id = line.get("inventory_unit_id")
        connection.execute(
            text(
                """
                UPDATE public.customer_return_line
                SET saleable_metres = :saleable_metres,
                    saleable_taka_count = :saleable_taka,
                    saleable_roll_count = :saleable_roll,
                    disposition = :disposition
                WHERE return_line_id = :line_id
                  AND return_case_id = :return_id
                """
            ),
            {
                "saleable_metres": line.get("saleable_metres"),
                "saleable_taka": saleable_taka,
                "saleable_roll": saleable_roll,
                "disposition": disposition,
                "line_id": line_id,
                "return_id": return_id,
            },
        )
        if disposition == "SALEABLE" and unit_id:
            unit = (
                connection.execute(
                    text(
                        """
                    SELECT unit_id, company_id, design_id, measured_metres, unit_type
                    FROM public.inventory_unit
                    WHERE unit_id = :unit_id
                      AND company_id = :company_id
                      AND unit_status = 'DISPATCHED'
                    """
                    ),
                    {"unit_id": unit_id, "company_id": context.company_id},
                )
                .mappings()
                .one_or_none()
            )
            if unit is None:
                return jsonify(
                    error={"code": "INVALID_RETURN_UNIT", "message": "Unit is not dispatched stock"}
                ), 409
            connection.execute(
                text(
                    """
                    UPDATE public.inventory_unit
                    SET unit_status = 'AVAILABLE'
                    WHERE unit_id = :unit_id
                      AND company_id = :company_id
                    """
                ),
                {"unit_id": unit_id, "company_id": context.company_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO public.stock_movement
                      (movement_id, company_id, unit_id, design_id, movement_type,
                       quantity_metres, taka_delta, roll_delta, source_type, source_id,
                       idempotency_key, occurred_at, actor_user_id, reason)
                    VALUES
                      (:movement_id, :company_id, :unit_id, :design_id, 'CUSTOMER_RETURN_IN',
                       :quantity_metres, :taka_delta, :roll_delta, 'CUSTOMER_RETURN',
                       :source_id, :idempotency_key, :occurred_at, :actor_user_id, :reason)
                    """
                ),
                {
                    "movement_id": uuid4(),
                    "company_id": context.company_id,
                    "unit_id": unit_id,
                    "design_id": unit["design_id"],
                    "quantity_metres": unit["measured_metres"],
                    "taka_delta": 1 if unit["unit_type"] == "TAKA" else 0,
                    "roll_delta": 1 if unit["unit_type"] == "ROLL" else 0,
                    "source_id": return_id,
                    "idempotency_key": f"customer_return:{return_id}:{unit_id}",
                    "occurred_at": now,
                    "actor_user_id": context.user_id,
                    "reason": str(payload.get("reason", "Father-approved saleable return")),
                },
            )
            restored_units += 1
    connection.execute(
        text(
            """
            UPDATE public.customer_return_case
            SET status = 'APPROVED',
                inspected_by = :inspected_by,
                approved_at = :approved_at,
                received_at = COALESCE(received_at, :received_at)
            WHERE return_case_id = :return_id
              AND company_id = :company_id
            """
        ),
        {
            "inspected_by": context.user_id,
            "approved_at": now,
            "received_at": now,
            "return_id": return_id,
            "company_id": context.company_id,
        },
    )
    return jsonify(
        {"return_case_id": str(return_id), "status": "APPROVED", "restored_units": restored_units}
    )


@core_bp.post("/credit-debit-notes")
@require_internal_company(permission=("billing", "write"))
def create_credit_debit_note():
    payload = request.get_json(silent=True) or {}
    invoice_id = payload.get("invoice_id")
    note_type = str(payload.get("note_type", "")).upper()
    amount = Decimal(str(payload.get("amount", "0")))
    reason = str(payload.get("reason", "")).strip()
    if not invoice_id or note_type not in {"CREDIT", "DEBIT"} or amount <= 0 or not reason:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "invoice_id, CREDIT/DEBIT type, positive amount and reason are required",
            }
        ), 400
    connection = get_db_connection()
    context = get_security_context()
    invoice = connection.execute(
        text(
            """
            SELECT invoice_id
            FROM public.sales_invoice
            WHERE invoice_id = :invoice_id
              AND company_id = :company_id
              AND status = 'ISSUED'
            """
        ),
        {"invoice_id": invoice_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if invoice is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Issued invoice not found"}), 404

    note_id = uuid4()
    note_number = f"{note_type}-{uuid4().hex[:10].upper()}"
    connection.execute(
        text(
            """
            INSERT INTO public.credit_debit_note
              (note_id, company_id, invoice_id, note_type, note_number,
               reason, amount, status)
            VALUES
              (:note_id, :company_id, :invoice_id, :note_type, :note_number,
               :reason, :amount, 'PENDING_APPROVAL')
            """
        ),
        {
            "note_id": note_id,
            "company_id": context.company_id,
            "invoice_id": invoice_id,
            "note_type": note_type,
            "note_number": note_number,
            "reason": reason,
            "amount": round_up(amount),
        },
    )
    return jsonify(
        {
            "note_id": str(note_id),
            "note_number": note_number,
            "note_type": note_type,
            "status": "PENDING_APPROVAL",
        }
    ), 201


@core_bp.post("/credit-debit-notes/<uuid:note_id>/approve")
@require_internal_company(permission=("billing", "approve"))
def approve_credit_debit_note(note_id):
    connection = get_db_connection()
    context = get_security_context()
    note = (
        connection.execute(
            text(
                """
            SELECT note_id, status
            FROM public.credit_debit_note
            WHERE note_id = :note_id
              AND company_id = :company_id
            """
            ),
            {"note_id": note_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if note is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Credit/debit note not found"}), 404
    if note["status"] == "APPROVED":
        return jsonify(
            error={"code": "ALREADY_APPROVED", "message": "Note is already approved"}
        ), 409
    connection.execute(
        text(
            """
            UPDATE public.credit_debit_note
            SET status = 'APPROVED', approved_by = :approved_by
            WHERE note_id = :note_id
              AND company_id = :company_id
            """
        ),
        {
            "approved_by": context.user_id,
            "note_id": note_id,
            "company_id": context.company_id,
        },
    )
    accounting_status = post_credit_debit_note(connection, context.company_id, note_id)
    return jsonify(
        {
            "note_id": str(note_id),
            "status": "APPROVED",
            "accounting_status": accounting_status,
        }
    )
