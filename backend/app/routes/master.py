from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.domain.customer_onboarding import (
    generate_invite_token,
    hash_invite_token,
    normalize_optional_email,
    normalize_optional_phone,
    normalize_pan_gstin,
)
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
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


def _find_or_create_customer_record(
    connection,
    company_id,
    *,
    display_name: str,
    legal_name: str | None,
    pan: str | None,
    gstin: str | None,
    credit_days: int,
    credit_limit,
    email: str | None,
    phone: str | None,
    contact_name: str | None,
    contact_type: str = "PRIMARY",
) -> tuple[dict, str]:
    """Create or link customer identity & company account without duplicating masters."""
    existing_identity = None
    if gstin:
        existing_identity = connection.execute(
            text(
                """
                SELECT customer_identity_id
                FROM public.customer_identity
                WHERE upper(btrim(gstin)) = :gstin
                LIMIT 1
                """
            ),
            {"gstin": gstin},
        ).scalar_one_or_none()
    if existing_identity is None and pan:
        existing_identity = connection.execute(
            text(
                """
                SELECT customer_identity_id
                FROM public.customer_identity
                WHERE upper(btrim(pan)) = :pan
                LIMIT 1
                """
            ),
            {"pan": pan},
        ).scalar_one_or_none()

    if existing_identity is None:
        identity_id = uuid4()
        connection.execute(
            text(
                """
                INSERT INTO public.customer_identity
                  (customer_identity_id, display_name, legal_name, pan, gstin, identity_status)
                VALUES
                  (:identity_id, :display_name, :legal_name, :pan, :gstin, 'UNVERIFIED')
                """
            ),
            {
                "identity_id": identity_id,
                "display_name": display_name,
                "legal_name": legal_name,
                "pan": pan,
                "gstin": gstin,
            },
        )
    else:
        identity_id = existing_identity

    existing_account = connection.execute(
        text(
            """
            SELECT customer_account_id
            FROM public.customer_company_account
            WHERE company_id = :company_id
              AND customer_identity_id = :identity_id
            """
        ),
        {"company_id": company_id, "identity_id": identity_id},
    ).scalar_one_or_none()

    if existing_account is not None:
        account_id = existing_account
        outcome = "duplicate"
    else:
        account_id = uuid4()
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
                "credit_limit": credit_limit,
            },
        )
        outcome = "linked_existing" if existing_identity is not None else "created"

    # Store real contact details only when supplied; missing email/phone stay NULL, never dummy.
    if outcome != "duplicate" and (email is not None or phone is not None or contact_name):
        connection.execute(
            text(
                """
                INSERT INTO public.customer_contact
                  (contact_id, customer_account_id, contact_type, contact_name,
                   phone, email, is_primary, consent_status)
                VALUES
                  (:contact_id, :account_id, :contact_type, :contact_name,
                   :phone, :email, TRUE, 'UNKNOWN')
                """
            ),
            {
                "contact_id": uuid4(),
                "account_id": account_id,
                "contact_type": contact_type,
                "contact_name": contact_name or display_name,
                "phone": phone,
                "email": email,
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
    return _json_row(row), outcome


@master_bp.post("/customers")
@require_internal_company(permission=("customers", "write"))
def create_customer():
    payload = request.get_json(silent=True) or {}
    display_name = str(payload.get("display_name", "")).strip()
    if not display_name:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "display_name is required"}
        ), 400
    credit_days = payload.get("credit_days", 30)
    if not isinstance(credit_days, int) or isinstance(credit_days, bool) or credit_days < 0:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "credit_days must be non-negative"}
        ), 400
    try:
        pan, gstin = normalize_pan_gstin(payload.get("pan"), payload.get("gstin"))
        email = normalize_optional_email(payload.get("email"))
        phone = normalize_optional_phone(payload.get("phone"))
    except ValueError as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    connection = get_db_connection()
    company_id = get_security_context().company_id
    contact_name = str(payload.get("contact_name", "")).strip() or None
    row, outcome = _find_or_create_customer_record(
        connection,
        company_id,
        display_name=display_name,
        legal_name=str(payload.get("legal_name", "")).strip() or None,
        pan=pan,
        gstin=gstin,
        credit_days=credit_days,
        credit_limit=payload.get("credit_limit"),
        email=email,
        phone=phone,
        contact_name=contact_name,
    )
    if outcome == "duplicate":
        return jsonify(
            error={
                "code": "DUPLICATE_CUSTOMER",
                "message": "Customer master already exists for this company",
                "customer_account_id": row["customer_account_id"],
            }
        ), 409
    row["email"] = email
    row["phone"] = phone
    row["linked_existing_identity"] = outcome == "linked_existing"
    return jsonify(row), 201


@master_bp.post("/customers/import")
@require_internal_company(permission=("customers", "write"))
def bulk_import_customers():
    payload = request.get_json(silent=True) or {}
    items = payload.get("customers")
    if not isinstance(items, list) or not items:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "customers must be a non-empty list"}
        ), 400
    if len(items) > 500:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Maximum 500 customers per import batch"}
        ), 400

    connection = get_db_connection()
    company_id = get_security_context().company_id
    created = 0
    linked_existing = 0
    skipped_duplicate = 0
    results = []
    errors = []

    for index, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            errors.append({"row": index, "error": "Row must be an object"})
            continue
        display_name = str(raw.get("display_name", "")).strip()
        if not display_name:
            errors.append({"row": index, "error": "display_name is required"})
            continue
        credit_days = raw.get("credit_days", 30)
        if not isinstance(credit_days, int) or isinstance(credit_days, bool) or credit_days < 0:
            errors.append({"row": index, "error": "credit_days must be non-negative integer"})
            continue
        try:
            pan, gstin = normalize_pan_gstin(raw.get("pan"), raw.get("gstin"))
            email = normalize_optional_email(raw.get("email"))
            phone = normalize_optional_phone(raw.get("phone"))
        except ValueError as exc:
            errors.append({"row": index, "error": str(exc)})
            continue

        row, outcome = _find_or_create_customer_record(
            connection,
            company_id,
            display_name=display_name,
            legal_name=str(raw.get("legal_name", "")).strip() or None,
            pan=pan,
            gstin=gstin,
            credit_days=credit_days,
            credit_limit=raw.get("credit_limit"),
            email=email,
            phone=phone,
            contact_name=str(raw.get("contact_name", "")).strip() or None,
        )
        if outcome == "created":
            created += 1
        elif outcome == "linked_existing":
            linked_existing += 1
        else:
            skipped_duplicate += 1
        results.append(
            {
                "row": index,
                "outcome": outcome,
                "customer_account_id": row["customer_account_id"],
                "customer_identity_id": row["customer_identity_id"],
                "email": email,
                "phone": phone,
            }
        )

    return jsonify(
        {
            "created": created,
            "linked_existing": linked_existing,
            "skipped_duplicate": skipped_duplicate,
            "error_count": len(errors),
            "errors": errors,
            "results": results,
        }
    ), 200


@master_bp.get("/customers/<uuid:customer_account_id>/contacts")
@require_internal_company(permission=("customers", "read"))
def list_customer_contacts(customer_account_id):
    connection = get_db_connection()
    company_id = get_security_context().company_id
    exists = connection.execute(
        text(
            """
            SELECT 1 FROM public.customer_company_account
            WHERE company_id = :company_id AND customer_account_id = :account_id
            """
        ),
        {"company_id": company_id, "account_id": customer_account_id},
    ).scalar_one_or_none()
    if exists is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Customer account not found"}), 404
    rows = connection.execute(
        text(
            """
            SELECT contact_id, customer_account_id, contact_type, contact_name,
                   phone, email, is_primary, consent_status
            FROM public.customer_contact
            WHERE customer_account_id = :account_id
            ORDER BY is_primary DESC, contact_name
            """
        ),
        {"account_id": customer_account_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@master_bp.get("/customers/portal-invitations")
@require_internal_company(permission=("customers", "read"))
def list_customer_portal_invitations():
    """List company portal invitations and onboarding completion (never token hashes)."""
    connection = get_db_connection()
    context = get_security_context()
    rows = connection.execute(
        text("SELECT * FROM public.loomstack_list_company_invitations(:company_id)"),
        {"company_id": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@master_bp.post("/customers/<uuid:customer_account_id>/portal-invitations")
@require_internal_company(permission=("customers", "write"))
def create_customer_portal_invitation(customer_account_id):
    """Staff-authorized invitation bound to an existing customer identity & company account."""
    payload = request.get_json(silent=True) or {}
    expires_hours = payload.get("expires_hours", 72)
    if (
        not isinstance(expires_hours, int)
        or isinstance(expires_hours, bool)
        or not (1 <= expires_hours <= 336)
    ):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "expires_hours must be an integer between 1 and 336",
            }
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    account = (
        connection.execute(
            text(
                """
                SELECT customer_account_id, customer_identity_id, account_status
                FROM public.customer_company_account
                WHERE company_id = :company_id
                  AND customer_account_id = :account_id
                """
            ),
            {"company_id": context.company_id, "account_id": customer_account_id},
        )
        .mappings()
        .one_or_none()
    )
    if account is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Customer account not found"}), 404

    # Revoke any previously pending invitation for this account so only one token is active.
    connection.execute(
        text(
            """
            UPDATE public.customer_portal_invitation
            SET status = 'REVOKED', revoked_by = :actor, revoked_at = now()
            WHERE company_id = :company_id
              AND customer_account_id = :account_id
              AND status = 'PENDING'
            """
        ),
        {
            "company_id": context.company_id,
            "account_id": customer_account_id,
            "actor": context.user_id,
        },
    )

    raw_token = generate_invite_token()
    token_hash = hash_invite_token(raw_token)
    invitation_id = uuid4()
    now = datetime.now(UTC)
    expires_at = now + timedelta(hours=expires_hours)

    connection.execute(
        text(
            """
            INSERT INTO public.customer_portal_invitation
              (invitation_id, company_id, customer_account_id, customer_identity_id,
               token_sha256, status, issued_by, issued_at, expires_at, notes)
            VALUES
              (:invitation_id, :company_id, :account_id, :identity_id,
               :token_hash, 'PENDING', :issued_by, :issued_at, :expires_at, :notes)
            """
        ),
        {
            "invitation_id": invitation_id,
            "company_id": context.company_id,
            "account_id": customer_account_id,
            "identity_id": account["customer_identity_id"],
            "token_hash": token_hash,
            "issued_by": context.user_id,
            "issued_at": now,
            "expires_at": expires_at,
            "notes": str(payload.get("notes", "")).strip() or None,
        },
    )
    return jsonify(
        {
            "invitation_id": str(invitation_id),
            "company_id": str(context.company_id),
            "customer_account_id": str(customer_account_id),
            "customer_identity_id": str(account["customer_identity_id"]),
            "status": "PENDING",
            "expires_at": expires_at.isoformat(),
            "claim_token": raw_token,
            "delivery_mode": "MANUAL",
            "message": (
                "Invitation created. Email/WhatsApp providers are not configured for live "
                "sending; share this activation code securely with the customer."
            ),
        }
    ), 201


@master_bp.post("/customers/portal-invitations/<uuid:invitation_id>/revoke")
@require_internal_company(permission=("customers", "write"))
def revoke_customer_portal_invitation(invitation_id):
    connection = get_db_connection()
    context = get_security_context()
    row = (
        connection.execute(
            text(
                """
                UPDATE public.customer_portal_invitation
                SET status = 'REVOKED', revoked_by = :actor, revoked_at = now()
                WHERE company_id = :company_id
                  AND invitation_id = :invitation_id
                  AND status = 'PENDING'
                RETURNING invitation_id, customer_account_id, status
                """
            ),
            {
                "company_id": context.company_id,
                "invitation_id": invitation_id,
                "actor": context.user_id,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return jsonify(
            error={"code": "NOT_FOUND", "message": "Pending invitation not found for company"}
        ), 404
    return jsonify(_json_row(row))
