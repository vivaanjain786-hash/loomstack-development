from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.security.tenant_context import (
    get_db_connection,
    require_customer_portal,
    require_internal_company,
)

master_bp = Blueprint("master", __name__)


def _json_row(row):
    result = dict(row)
    for key, value in result.items():
        if hasattr(value, "isoformat"):
            result[key] = value.isoformat()
        elif isinstance(value, Decimal):
            result[key] = str(value)
        elif isinstance(value, bytes):
            result[key] = value.decode("utf-8", errors="replace")
    return result


@master_bp.get("/mills")
@require_internal_company(permission=("catalogue", "read"))
def list_mills():
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT mill_id, mill_code, mill_name, procurement_status, status
            FROM public.mill
            WHERE status = 'ACTIVE'
            ORDER BY mill_name
            """
            )
        )
        .mappings()
    )
    return jsonify([_json_row(row) for row in rows])


@master_bp.post("/mills")
@require_internal_company(permission=("catalogue", "write"))
def create_mill():
    payload = request.get_json(silent=True) or {}
    mill_code = str(payload.get("mill_code", "")).strip()
    mill_name = str(payload.get("mill_name", "")).strip()
    if not mill_code or not mill_name:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "mill_code and mill_name are required"}
        ), 400
    if mill_name not in {"Valiant", "Cadini", "Jtex", "Raymond", "Grado"}:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Unknown canonical mill"}), 400

    procurement_status = "NO_NEW_PURCHASE" if mill_name in {"Cadini", "Jtex"} else "ACTIVE"
    mill_id = uuid4()
    get_db_connection().execute(
        text(
            """
            INSERT INTO public.mill
              (mill_id, mill_code, mill_name, procurement_status, status, created_at)
            VALUES
              (:mill_id, :mill_code, :mill_name, :procurement_status, 'ACTIVE', :created_at)
            ON CONFLICT (mill_code) DO UPDATE
              SET mill_name = EXCLUDED.mill_name,
                  procurement_status = EXCLUDED.procurement_status
            RETURNING mill_id, mill_code, mill_name, procurement_status, status
            """
        ),
        {
            "mill_id": mill_id,
            "mill_code": mill_code,
            "mill_name": mill_name,
            "procurement_status": procurement_status,
            "created_at": datetime.now(UTC),
        },
    ).mappings()
    row = (
        get_db_connection()
        .execute(
            text(
                """
                SELECT mill_id, mill_code, mill_name, procurement_status, status
                FROM public.mill
                WHERE mill_code = :mill_code
                """
            ),
            {"mill_code": mill_code},
        )
        .mappings()
        .one()
    )
    return jsonify(_json_row(row)), 201


@master_bp.get("/suppliers")
@require_internal_company(permission=("procurement", "read"))
def list_suppliers():
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT supplier_id, supplier_code, supplier_name, supplier_type,
                   primary_phone, email, gstin, city, credit_days, status
            FROM public.supplier
            WHERE status = 'ACTIVE'
            ORDER BY supplier_name
            """
            )
        )
        .mappings()
    )
    return jsonify([_json_row(row) for row in rows])


@master_bp.post("/suppliers")
@require_internal_company(permission=("procurement", "write"))
def create_supplier():
    payload = request.get_json(silent=True) or {}
    required = [
        "supplier_code",
        "supplier_name",
        "supplier_type",
        "primary_phone",
        "email",
        "gstin",
        "address_line_1",
        "city",
    ]
    missing = [key for key in required if not str(payload.get(key, "")).strip()]
    if missing:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": f"Missing fields: {', '.join(missing)}"}
        ), 400

    supplier_id = uuid4()
    credit_days = payload.get("credit_days", 30)
    if not isinstance(credit_days, int) or credit_days < 0:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "credit_days must be non-negative"}
        ), 400
    get_db_connection().execute(
        text(
            """
            INSERT INTO public.supplier (
              supplier_id, supplier_code, supplier_name, supplier_type,
              primary_phone, alternate_phone, email, gstin,
              address_line_1, address_line_2, city, state_code, pin_code,
              credit_days, status, created_at
            ) VALUES (
              :supplier_id, :supplier_code, :supplier_name, :supplier_type,
              :primary_phone, :alternate_phone, :email, :gstin,
              :address_line_1, :address_line_2, :city, :state_code, :pin_code,
              :credit_days, 'ACTIVE', :created_at
            )
            RETURNING supplier_id, supplier_code, supplier_name, supplier_type,
                      primary_phone, email, gstin, city, credit_days, status
            """
        ),
        {
            "supplier_id": supplier_id,
            "supplier_code": payload["supplier_code"].strip(),
            "supplier_name": payload["supplier_name"].strip(),
            "supplier_type": payload["supplier_type"].strip(),
            "primary_phone": payload["primary_phone"].strip(),
            "alternate_phone": str(payload.get("alternate_phone", "")).strip(),
            "email": payload["email"].strip(),
            "gstin": payload["gstin"].strip(),
            "address_line_1": payload["address_line_1"].strip(),
            "address_line_2": str(payload.get("address_line_2", "")).strip() or None,
            "city": payload["city"].strip(),
            "state_code": str(payload.get("state_code", "")).strip() or None,
            "pin_code": str(payload.get("pin_code", "")).strip() or None,
            "credit_days": credit_days,
            "created_at": datetime.now(UTC),
        },
    ).mappings()
    row = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT supplier_id, supplier_code, supplier_name, supplier_type,
                   primary_phone, email, gstin, city, credit_days, status
            FROM public.supplier
            WHERE supplier_id = :supplier_id
            """
            ),
            {"supplier_id": supplier_id},
        )
        .mappings()
        .one()
    )
    return jsonify(_json_row(row)), 201


@master_bp.get("/catalogue/designs")
@require_internal_company(permission=("catalogue", "read"))
def list_catalogue_designs():
    mill = request.args.get("mill")
    query = """
        SELECT d.design_id, d.design_number, d.design_name, d.status,
               d.mill_id, m.mill_name, d.quality_id,
               q.quality_name, q.grade
        FROM public.fabric_design d
        JOIN public.mill m ON m.mill_id = d.mill_id
        JOIN public.fabric_quality q ON q.quality_id = d.quality_id
        WHERE d.status = 'ACTIVE'
    """
    params = {}
    if mill:
        query += " AND m.mill_name = :mill"
        params["mill"] = mill
    query += " ORDER BY m.mill_name, d.design_number"
    rows = get_db_connection().execute(text(query), params).mappings()
    return jsonify([_json_row(row) for row in rows])


@master_bp.get("/customers")
@require_internal_company(permission=("customers", "read"))
def list_customers():
    connection = get_db_connection()
    from app.security.tenant_context import get_security_context

    company_id = get_security_context().company_id
    rows = connection.execute(
        text(
            """
            SELECT a.customer_account_id, a.company_id, a.account_status,
                   a.credit_days, a.credit_limit, a.portal_status,
                   i.customer_identity_id, i.display_name, i.legal_name,
                   i.pan, i.gstin, i.identity_status
            FROM public.customer_company_account a
            JOIN public.customer_identity i USING (customer_identity_id)
            WHERE a.company_id = :company_id
            ORDER BY i.display_name
            """
        ),
        {"company_id": company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@master_bp.get("/portal/catalogue")
@require_customer_portal
def customer_catalogue():
    from app.security.tenant_context import get_security_context

    company_id = get_security_context().company_id
    rows = (
        get_db_connection()
        .execute(
            text(
                """
            SELECT d.design_id, d.design_number, d.design_name, d.status,
                   d.quality_id, q.quality_name, q.grade,
                   m.mill_name,
                   (SELECT CASE WHEN COUNT(*) = 1
                                THEN MIN(cp.catalogue_product_id::text) END
                    FROM public.catalogue_product cp
                    WHERE cp.company_id = :company_id
                      AND cp.design_id = d.design_id
                      AND cp.status = 'PUBLISHED') AS catalogue_product_id,
                   COUNT(*) FILTER (WHERE u.company_id = :company_id
                                     AND u.unit_status = 'AVAILABLE') AS available_units
            FROM public.fabric_design d
            JOIN public.fabric_quality q ON q.quality_id = d.quality_id
            JOIN public.mill m ON m.mill_id = d.mill_id
            LEFT JOIN public.inventory_unit u ON u.design_id = d.design_id
            WHERE d.status = 'ACTIVE'
            GROUP BY d.design_id, d.design_number, d.design_name, d.status,
                     d.quality_id, q.quality_name, q.grade, m.mill_name
            HAVING COUNT(*) FILTER (WHERE u.company_id = :company_id
                                     AND u.unit_status = 'AVAILABLE') > 0
            ORDER BY m.mill_name, d.design_number
            """
            ),
            {"company_id": company_id},
        )
        .mappings()
    )
    return jsonify([_json_row(row) for row in rows])


@master_bp.post("/customers")
@require_internal_company(permission=("customers", "write"))
def create_customer():
    from app.security.tenant_context import get_security_context

    payload = request.get_json(silent=True) or {}
    display_name = str(payload.get("display_name", "")).strip()
    if not display_name:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "display_name is required"}
        ), 400
    credit_days = payload.get("credit_days", 30)
    if not isinstance(credit_days, int) or credit_days < 0:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "credit_days must be non-negative"}
        ), 400

    connection = get_db_connection()
    company_id = get_security_context().company_id
    identity_id = uuid4()
    account_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO public.customer_identity
              (customer_identity_id, display_name, legal_name, pan, gstin, identity_status)
            VALUES
              (:identity_id, :display_name, :legal_name, :pan, :gstin, 'PENDING')
            """
        ),
        {
            "identity_id": identity_id,
            "display_name": display_name,
            "legal_name": str(payload.get("legal_name", "")).strip() or None,
            "pan": str(payload.get("pan", "")).strip() or None,
            "gstin": str(payload.get("gstin", "")).strip() or None,
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO public.customer_company_account
              (customer_account_id, customer_identity_id, company_id,
               account_status, credit_days, credit_limit, portal_status)
            VALUES
              (:account_id, :identity_id, :company_id,
               'ACTIVE', :credit_days, :credit_limit, 'INACTIVE')
            """
        ),
        {
            "account_id": account_id,
            "identity_id": identity_id,
            "company_id": company_id,
            "credit_days": credit_days,
            "credit_limit": payload.get("credit_limit"),
        },
    )
    row = (
        connection.execute(
            text(
                """
            SELECT a.customer_account_id, a.company_id, a.account_status,
                   a.credit_days, a.credit_limit, a.portal_status,
                   i.customer_identity_id, i.display_name, i.legal_name,
                   i.pan, i.gstin, i.identity_status
            FROM public.customer_company_account a
            JOIN public.customer_identity i USING (customer_identity_id)
            WHERE a.customer_account_id = :account_id
            """
            ),
            {"account_id": account_id},
        )
        .mappings()
        .one()
    )
    return jsonify(_json_row(row)), 201
