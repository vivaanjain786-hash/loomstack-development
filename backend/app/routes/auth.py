from flask import Blueprint, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from werkzeug.security import check_password_hash

from app.domain.customer_onboarding import (
    evaluate_onboarding_state,
    hash_invite_token,
    require_onboarding_contacts,
)
from app.extensions import get_engine
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_customer_portal,
    require_internal_company,
)

auth_bp = Blueprint("auth", __name__)

_session_salt = "loomstack-session-v1"


def register_auth(app):
    app.extensions["loomstack_auth_serializer"] = URLSafeTimedSerializer(
        app.config["SECRET_KEY"] or "loomstack-development-secret",
        salt=_session_salt,
    )

    def authenticate_internal():
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return None
        token = authorization.removeprefix("Bearer ").strip()
        if not token:
            return None
        try:
            payload = app.extensions["loomstack_auth_serializer"].loads(token, max_age=28800)
        except (BadSignature, SignatureExpired):
            return None
        if payload.get("principal_type") != "internal":
            return None
        return payload.get("user_id")

    if not callable(app.config.get("AUTHENTICATE_REQUEST")):
        app.config["INTERNAL_AUTHENTICATOR"] = authenticate_internal

    def authenticate_customer():
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return None
        token = authorization.removeprefix("Bearer ").strip()
        try:
            payload = app.extensions["loomstack_auth_serializer"].loads(token, max_age=28800)
        except (BadSignature, SignatureExpired):
            return None
        if payload.get("principal_type") != "customer":
            return None
        return payload.get("user_id")

    if not callable(app.config.get("AUTHENTICATE_REQUEST")):
        app.config["CUSTOMER_AUTHENTICATOR"] = authenticate_customer


def _get_engine_connection(app, use_transaction=True):
    engine = app.extensions["loomstack_engine"]
    if engine is None:
        engine = get_engine(app)
    connection = engine.connect()
    if use_transaction:
        connection.begin()
    return connection


@auth_bp.post("/login")
def login():
    from flask import current_app

    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    principal_type = str(payload.get("principal_type", "internal")).lower()
    if not email or not password:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Email and password are required"}
        ), 400
    if principal_type not in {"internal", "customer"}:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid principal type"}), 400

    engine = current_app.extensions["loomstack_engine"]
    if engine is None:
        engine = get_engine(current_app)
    with engine.connect() as connection:
        user = (
            connection.execute(
                text(
                    """
                SELECT user_id, email, password_hash, status
                FROM public.app_user
                WHERE lower(email) = :email
                """
                ),
                {"email": email},
            )
            .mappings()
            .one_or_none()
        )
        if user is None or user["status"] != "ACTIVE":
            return jsonify(
                error={"code": "INVALID_CREDENTIALS", "message": "Invalid email or password"}
            ), 401
        if not user["password_hash"] or not check_password_hash(
            str(user["password_hash"]), password
        ):
            return jsonify(
                error={"code": "INVALID_CREDENTIALS", "message": "Invalid email or password"}
            ), 401

        if principal_type == "customer":
            memberships = connection.execute(
                text(
                    """
                    SELECT membership.membership_id,
                           membership.customer_account_id,
                           account.company_id,
                           account.portal_status,
                           account.account_status,
                           membership.onboarding_status,
                           membership.mfa_required,
                           membership.mfa_verified_at
                    FROM public.customer_portal_membership membership
                    JOIN public.customer_company_account account
                      ON account.customer_account_id = membership.customer_account_id
                    WHERE membership.user_id = :user_id
                      AND membership.status = 'ACTIVE'
                      AND membership.revoked_at IS NULL
                      AND account.portal_status = 'ACTIVE'
                      AND account.account_status = 'ACTIVE'
                    ORDER BY account.company_id
                    """
                ),
                {"user_id": user["user_id"]},
            ).mappings()
        else:
            memberships = connection.execute(
                text(
                    """
                    SELECT access.company_id, company.company_code,
                           company.display_name, company.tenant_id
                    FROM public.user_company_access access
                    JOIN public.company company USING (company_id)
                    WHERE access.user_id = :user_id
                      AND access.access_status = 'ACTIVE'
                      AND access.revoked_at IS NULL
                      AND company.status = 'ACTIVE'
                    ORDER BY company.display_name
                    """
                ),
                {"user_id": user["user_id"]},
            ).mappings()
        membership_rows = [dict(row) for row in memberships]

    if not membership_rows:
        return jsonify(
            error={"code": "NO_COMPANY_ACCESS", "message": "No active company access is available"}
        ), 403

    serializer = current_app.extensions["loomstack_auth_serializer"]
    token = serializer.dumps(
        {
            "user_id": str(user["user_id"]),
            "principal_type": principal_type,
        }
    )
    response_memberships = []
    for row in membership_rows:
        response_memberships.append(
            {key: str(value) if hasattr(value, "hex") else value for key, value in row.items()}
        )
    return jsonify(
        {
            "session": token,
            "principal_type": principal_type,
            "user": {"user_id": str(user["user_id"]), "email": user["email"]},
            "companies": response_memberships,
        }
    )


@auth_bp.get("/me")
@require_internal_company
def me():
    context = get_security_context()
    return jsonify(
        {
            "user_id": str(context.user_id),
            "company_id": str(context.company_id),
            "tenant_id": str(context.tenant_id) if context.tenant_id else None,
        }
    )


def _fetch_onboarding_row(connection, user_id, customer_account_id):
    return (
        connection.execute(
            text(
                """
                SELECT
                  membership.membership_id,
                  membership.customer_account_id,
                  membership.onboarding_status,
                  membership.onboarding_completed_at,
                  membership.mfa_required,
                  membership.mfa_verified_at,
                  usr.email AS login_email,
                  usr.email_verified_at,
                  usr.phone_verified_at,
                  contact.email AS primary_email,
                  contact.phone AS primary_phone
                FROM public.customer_portal_membership AS membership
                JOIN public.app_user AS usr
                  ON usr.user_id = membership.user_id
                LEFT JOIN LATERAL (
                  SELECT c.email, c.phone
                  FROM public.customer_contact AS c
                  WHERE c.customer_account_id = membership.customer_account_id
                    AND c.is_primary = TRUE
                  ORDER BY c.contact_id
                  LIMIT 1
                ) AS contact ON TRUE
                WHERE membership.user_id = :user_id
                  AND membership.customer_account_id = :customer_account_id
                  AND membership.status = 'ACTIVE'
                  AND membership.revoked_at IS NULL
                """
            ),
            {"user_id": user_id, "customer_account_id": customer_account_id},
        )
        .mappings()
        .one_or_none()
    )


@auth_bp.post("/portal/claim-invitation")
@require_customer_portal(allow_incomplete_onboarding=True)
def portal_claim_invitation():
    """Claim a staff-authorized customer portal invitation using a cryptographic token.

    Rejects claims attempting to match solely on business_name, pan, or gstin.
    Requires both a valid non-dummy email address and primary mobile number.
    """
    payload = request.get_json(silent=True) or {}
    raw_token = str(payload.get("claim_token") or "").strip()
    if not raw_token:
        return jsonify(
            error={
                "code": "CLAIM_TOKEN_REQUIRED",
                "message": (
                    "A staff-issued invitation claim token is required. "
                    "Accounts cannot be claimed using business name, PAN, or GSTIN alone."
                ),
            }
        ), 403
    try:
        token_hash = hash_invite_token(raw_token)
        email, phone = require_onboarding_contacts(payload.get("email"), payload.get("phone"))
    except ValueError as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    context = get_security_context()
    connection = get_db_connection()
    try:
        with connection.begin_nested():
            row = (
                connection.execute(
                    text(
                        """
                        SELECT invitation_id, company_id, customer_account_id,
                               customer_identity_id, membership_id, onboarding_status
                        FROM public.claim_customer_portal_invitation(
                          :token_hash, :user_id, :email, :phone
                        )
                        """
                    ),
                    {
                        "token_hash": token_hash,
                        "user_id": context.user_id,
                        "email": email,
                        "phone": phone,
                    },
                )
                .mappings()
                .one()
            )
    except DBAPIError:
        return jsonify(
            error={
                "code": "INVITATION_INVALID",
                "message": "Invitation token is invalid, expired, revoked, or already claimed.",
            }
        ), 403

    return jsonify(
        {
            "invitation_id": str(row["invitation_id"]),
            "company_id": str(row["company_id"]),
            "customer_account_id": str(row["customer_account_id"]),
            "customer_identity_id": str(row["customer_identity_id"]),
            "membership_id": str(row["membership_id"]),
            "onboarding_status": row["onboarding_status"],
            "onboarding_complete": row["onboarding_status"] == "COMPLETE",
            "portal_access_allowed": row["onboarding_status"] == "COMPLETE",
        }
    ), 200


@auth_bp.get("/portal/onboarding/status")
@require_customer_portal(allow_incomplete_onboarding=True)
def portal_onboarding_status():
    context = get_security_context()
    connection = get_db_connection()
    row = _fetch_onboarding_row(connection, context.user_id, context.customer_account_id)
    if row is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Membership not found"}), 404
    state = evaluate_onboarding_state(
        primary_email=row["primary_email"],
        primary_phone=row["primary_phone"],
        email_verified_at=row["email_verified_at"],
        phone_verified_at=row["phone_verified_at"],
        mfa_required=bool(row["mfa_required"]),
        mfa_verified_at=row["mfa_verified_at"],
    )
    return jsonify(
        {
            "customer_account_id": str(context.customer_account_id),
            "company_id": str(context.company_id),
            "email": row["primary_email"],
            "phone": row["primary_phone"],
            "mfa_required": bool(row["mfa_required"]),
            "portal_access_allowed": state["onboarding_complete"],
            **state,
        }
    )


@auth_bp.post("/portal/onboarding/complete-contact")
@require_customer_portal(allow_incomplete_onboarding=True)
def portal_onboarding_complete_contact():
    payload = request.get_json(silent=True) or {}
    try:
        email, phone = require_onboarding_contacts(payload.get("email"), payload.get("phone"))
    except ValueError as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    context = get_security_context()
    connection = get_db_connection()
    existing_contact = connection.execute(
        text(
            """
            SELECT contact_id FROM public.customer_contact
            WHERE customer_account_id = :account_id AND is_primary = TRUE
            ORDER BY contact_id LIMIT 1
            """
        ),
        {"account_id": context.customer_account_id},
    ).scalar_one_or_none()
    if existing_contact is not None:
        connection.execute(
            text(
                """
                UPDATE public.customer_contact
                SET email = :email, phone = :phone,
                    consent_status = CASE WHEN consent_status = 'UNKNOWN'
                                          THEN 'PENDING' ELSE consent_status END
                WHERE contact_id = :contact_id
                """
            ),
            {"email": email, "phone": phone, "contact_id": existing_contact},
        )
    else:
        from uuid import uuid4

        connection.execute(
            text(
                """
                INSERT INTO public.customer_contact
                  (contact_id, customer_account_id, contact_type, contact_name,
                   phone, email, is_primary, consent_status)
                VALUES
                  (:contact_id, :account_id, 'PORTAL_PRIMARY', :name,
                   :phone, :email, TRUE, 'PENDING')
                """
            ),
            {
                "contact_id": uuid4(),
                "account_id": context.customer_account_id,
                "name": str(payload.get("contact_name") or email).strip(),
                "phone": phone,
                "email": email,
            },
        )

    row = _fetch_onboarding_row(connection, context.user_id, context.customer_account_id)
    if row is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Membership not found"}), 404
    state = evaluate_onboarding_state(
        primary_email=email,
        primary_phone=phone,
        email_verified_at=row["email_verified_at"],
        phone_verified_at=row["phone_verified_at"],
        mfa_required=bool(row["mfa_required"]),
        mfa_verified_at=row["mfa_verified_at"],
    )
    connection.execute(
        text(
            """
            UPDATE public.customer_portal_membership
            SET onboarding_status = :status,
                onboarding_completed_at = CASE WHEN :status = 'COMPLETE'
                                               THEN now() ELSE NULL END
            WHERE membership_id = :membership_id
            """
        ),
        {"status": state["onboarding_status"], "membership_id": row["membership_id"]},
    )
    return jsonify(
        {
            "customer_account_id": str(context.customer_account_id),
            "email": email,
            "phone": phone,
            "portal_access_allowed": state["onboarding_complete"],
            **state,
        }
    )


@auth_bp.post("/portal/onboarding/confirm-mfa")
@require_customer_portal(allow_incomplete_onboarding=True)
def portal_onboarding_confirm_mfa():
    """Confirm MFA step only after contacts and email/phone verification are complete."""
    payload = request.get_json(silent=True) or {}
    if not str(payload.get("mfa_challenge_id") or "").strip():
        return jsonify(
            error={
                "code": "MFA_CHALLENGE_REQUIRED",
                "message": "A verified MFA challenge is required.",
            }
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    row = _fetch_onboarding_row(connection, context.user_id, context.customer_account_id)
    if row is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Membership not found"}), 404
    pre = evaluate_onboarding_state(
        primary_email=row["primary_email"],
        primary_phone=row["primary_phone"],
        email_verified_at=row["email_verified_at"],
        phone_verified_at=row["phone_verified_at"],
        mfa_required=False,
        mfa_verified_at=None,
    )
    if not pre["onboarding_complete"]:
        return jsonify(
            error={
                "code": "VERIFICATION_INCOMPLETE",
                "message": (
                    "Email, primary mobile number, and both verifications must be "
                    "completed before MFA confirmation."
                ),
            }
        ), 409
    connection.execute(
        text(
            """
            UPDATE public.customer_portal_membership
            SET mfa_verified_at = now(),
                onboarding_status = 'COMPLETE',
                onboarding_completed_at = now()
            WHERE membership_id = :membership_id
            """
        ),
        {"membership_id": row["membership_id"]},
    )
    return jsonify(
        {
            "customer_account_id": str(context.customer_account_id),
            "onboarding_status": "COMPLETE",
            "onboarding_complete": True,
            "portal_access_allowed": True,
        }
    )
