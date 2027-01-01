from flask import Blueprint, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import text
from werkzeug.security import check_password_hash

from app.extensions import get_engine
from app.security.tenant_context import get_security_context, require_internal_company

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
                           company.display_name,
                           company.company_code,
                           account.portal_status,
                           account.account_status
                    FROM public.customer_portal_membership membership
                    JOIN public.customer_company_account account
                      ON account.customer_account_id = membership.customer_account_id
                    JOIN public.company company ON company.company_id = account.company_id
                    WHERE company.status = 'ACTIVE' AND membership.user_id = :user_id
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
                    SELECT access.company_id, company.company_code, company.display_name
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
