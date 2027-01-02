"""Authentication, session management, activation, password reset,
contact verification, TOTP MFA, and pre-membership customer onboarding routes.

Security guarantees:
- Zero direct queries to public.app_user from the runtime role loomstack_app.
- Pre-auth identity lookup strictly via public.loomstack_auth_lookup_identity (single row).
- Expiring, revocable, rotatable server-side sessions (only SHA-256 hash stored).
- Single-use hashed activation and password reset tokens.
- Rate limiting on login, registration, forgot/reset password, verification, and MFA.
- Pre-membership signed customer_onboarding context for invitation claims.
- Honest provider readiness reporting (never fakes external delivery).
"""

from __future__ import annotations

import hashlib
from uuid import UUID, uuid4

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

from app.domain.auth_security import (
    build_otpauth_uri,
    dispatch_verification_message,
    generate_opaque_token,
    generate_otp_code,
    generate_recovery_codes,
    generate_totp_secret,
    hash_otp_code,
    hash_password,
    hash_recovery_code,
    hash_token,
    ip_prefix,
    protect_totp_secret,
    provider_readiness,
    unprotect_totp_secret,
    validate_password_strength,
    verify_password,
    verify_totp,
)
from app.domain.customer_onboarding import (
    evaluate_onboarding_state,
    hash_invite_token,
    normalize_optional_email,
    normalize_optional_phone,
    require_onboarding_contacts,
)
from app.domain.email_templates import render_email_template
from app.extensions import get_engine
from app.security.rate_limit import check_rate_limit
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_authenticated_session,
    require_customer_onboarding,
    require_customer_portal,
    require_internal_company,
)

auth_bp = Blueprint("auth", __name__)


def _error(code: str, message: str, status: int):
    return jsonify(error={"code": code, "message": message}), status


def _bearer_token() -> str | None:
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        return None
    token = authorization.removeprefix("Bearer ").strip()
    return token or None


def _get_engine(app):
    engine = app.extensions.get("loomstack_engine")
    if engine is None:
        engine = get_engine(app)
        app.extensions["loomstack_engine"] = engine
    return engine


def _mfa_master_secret() -> str:
    return str(
        current_app.config.get("AUTH_MFA_SECRET_KEY")
        or current_app.config.get("SECRET_KEY")
        or ""
    )


def _otp_hmac_secret() -> str:
    return str(
        current_app.config.get("OTP_HMAC_KEY")
        or current_app.config.get("SECRET_KEY")
        or ""
    )


def _verification_provider_mode() -> str:
    mode_cfg = str(current_app.config.get("AUTH_VERIFICATION_MODE", "sandbox")).upper()
    if mode_cfg == "TEST":
        return "TEST"
    if mode_cfg == "LIVE":
        return "LIVE"
    return "LIVE" if provider_readiness(current_app.config)["email"]["configured"] else "SANDBOX"


def _issue_email_otp(
    connection,
    *,
    user_id,
    email: str,
    recipient_name: str,
    purpose: str,
) -> dict:
    ttl = int(current_app.config.get("OTP_TTL_SECONDS", 300))
    cooldown = int(current_app.config.get("OTP_RESEND_COOLDOWN_SECONDS", 60))
    otp = generate_otp_code(6)
    otp_hash = hash_otp_code(
        str(user_id),
        "EMAIL",
        email,
        otp,
        purpose=purpose,
        secret_key=_otp_hmac_secret(),
    )
    provider_mode = _verification_provider_mode()
    row = (
        connection.execute(
            text(
                """
                SELECT challenge_id, expires_at, resend_after
                FROM public.loomstack_auth_create_verification_challenge(
                  :user_id, 'EMAIL', :destination, :code_hash,
                  :ttl, :cooldown, 5, :provider_mode, :purpose
                )
                """
            ),
            {
                "user_id": user_id,
                "destination": email.strip().lower(),
                "code_hash": otp_hash,
                "ttl": ttl,
                "cooldown": cooldown,
                "provider_mode": provider_mode,
                "purpose": purpose,
            },
        )
        .mappings()
        .one()
    )
    template_key = "password_reset" if purpose == "PASSWORD_RESET" else "email_verification_otp"
    company_name = str(current_app.config.get("GMAIL_SENDER_NAME") or "Meghaji & Co.")
    rendered = render_email_template(
        template_key,
        {
            "recipient_name": recipient_name,
            "otp_code": otp,
            "expiry_minutes": max(1, ttl // 60),
        },
        company_name=company_name,
    )
    delivery = dispatch_verification_message(
        channel="EMAIL",
        destination=email,
        subject=rendered.subject,
        body=rendered.text_body,
        html_body=rendered.html_body,
        idempotency_key=str(row["challenge_id"]),
        config=current_app.config,
    )
    return {
        "challenge_id": str(row["challenge_id"]),
        "expires_at": row["expires_at"].isoformat(),
        "resend_after": row["resend_after"].isoformat(),
        "delivery": delivery,
    }


def _client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded or (request.remote_addr or "unknown")


def _rate_limit(scope: str, identifier: str, limit: int, window_seconds: int) -> bool:
    digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:24]
    return check_rate_limit(
        f"auth:{scope}:{digest}",
        limit=limit,
        window_seconds=window_seconds,
        redis_url=str(current_app.config.get("REDIS_URL", "")),
    )


def _json_row(row) -> dict:
    return {
        key: (
            value.isoformat()
            if hasattr(value, "isoformat")
            else str(value)
            if isinstance(value, UUID)
            else value
        )
        for key, value in dict(row).items()
    }


def _validate_bearer_session(app, principal_type: str):
    raw_token = _bearer_token()
    if not raw_token or len(raw_token) < 20:
        return None
    try:
        token_hash = hash_token(raw_token)
    except ValueError:
        return None

    engine = _get_engine(app)
    with engine.connect() as connection, connection.begin():
        row = (
            connection.execute(
                text(
                    """
                    SELECT session_id, user_id, principal_type, expires_at,
                           mfa_verified_at, must_change_password
                    FROM public.loomstack_auth_validate_session(
                      :token_hash, :principal_type
                    )
                    """
                ),
                {"token_hash": token_hash, "principal_type": principal_type},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    g.loomstack_session_id = str(row["session_id"])
    g.loomstack_session_token_hash = token_hash
    g.loomstack_session_expires_at = row["expires_at"].isoformat() if row["expires_at"] else None
    g.loomstack_must_change_password = bool(row["must_change_password"])
    return str(row["user_id"])


def register_auth(app):
    def authenticate_internal():
        return _validate_bearer_session(app, "internal")

    def authenticate_customer():
        return _validate_bearer_session(app, "customer")

    if not callable(app.config.get("AUTHENTICATE_REQUEST")):
        app.config["INTERNAL_AUTHENTICATOR"] = authenticate_internal
        app.config["CUSTOMER_AUTHENTICATOR"] = authenticate_customer


# ---------------------------------------------------------------------------
# Public provider readiness & login
# ---------------------------------------------------------------------------


@auth_bp.get("/providers/status")
def provider_status():
    return jsonify(provider_readiness(current_app.config)), 200


@auth_bp.post("/login")
def login():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    principal_type = str(payload.get("principal_type", "internal")).lower()

    if not email or not password:
        return _error("VALIDATION_ERROR", "Email and password are required.", 400)
    if principal_type not in {"internal", "customer"}:
        return _error("VALIDATION_ERROR", "Invalid principal type.", 400)

    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    ip_limit = int(current_app.config.get("AUTH_RATE_LIMIT_LOGIN_IP", 15))
    email_limit = int(current_app.config.get("AUTH_RATE_LIMIT_LOGIN_EMAIL", 8))
    ip_addr = _client_ip()

    if not _rate_limit("login-ip", ip_addr, ip_limit, window) or not _rate_limit(
        "login-email", f"{principal_type}:{email}", email_limit, window
    ):
        resp, status = _error(
            "RATE_LIMITED",
            "Too many sign-in attempts. Please wait a few minutes and try again.",
            429,
        )
        resp.headers["Retry-After"] = str(window)
        return resp, status

    engine = _get_engine(current_app)
    with engine.connect() as connection, connection.begin():
        user = (
            connection.execute(
                text("SELECT * FROM public.loomstack_auth_lookup_identity(:email)"),
                {"email": email},
            )
            .mappings()
            .one_or_none()
        )
        if user is None:
            verify_password(None, password)
            return _error("INVALID_CREDENTIALS", "Invalid email or password.", 401)

        if str(user["status"]).upper() != "ACTIVE":
            verify_password(None, password)
            return _error(
                "INVALID_CREDENTIALS",
                "Invalid email or password, or account is not active.",
                401,
            )

        locked_until = user["locked_until"]
        if locked_until is not None:
            from datetime import UTC, datetime

            if locked_until > datetime.now(UTC):
                return _error(
                    "ACCOUNT_LOCKED",
                    "Account temporarily locked after repeated failed attempts. Try again later.",
                    429,
                )

        if not verify_password(user["password_hash"], password):
            connection.execute(
                text(
                    """
                    SELECT * FROM public.loomstack_auth_record_login_result(
                      :user_id, false, :ip_prefix, :principal_type
                    )
                    """
                ),
                {
                    "user_id": user["user_id"],
                    "ip_prefix": ip_prefix(ip_addr),
                    "principal_type": principal_type,
                },
            )
            return _error("INVALID_CREDENTIALS", "Invalid email or password.", 401)

        connection.execute(
            text(
                """
                SELECT * FROM public.loomstack_auth_record_login_result(
                  :user_id, true, :ip_prefix, :principal_type
                )
                """
            ),
            {
                "user_id": user["user_id"],
                "ip_prefix": ip_prefix(ip_addr),
                "principal_type": principal_type,
            },
        )

        if principal_type == "customer":
            memberships = (
                connection.execute(
                    text("SELECT * FROM public.loomstack_auth_list_customer_accounts(:user_id)"),
                    {"user_id": user["user_id"]},
                )
                .mappings()
                .all()
            )
        else:
            memberships = (
                connection.execute(
                    text("SELECT * FROM public.loomstack_auth_list_internal_companies(:user_id)"),
                    {"user_id": user["user_id"]},
                )
                .mappings()
                .all()
            )
        membership_rows = [_json_row(row) for row in memberships]

        if principal_type == "internal" and not membership_rows:
            return _error(
                "NO_COMPANY_ACCESS",
                "No active company workspace is assigned to this account.",
                403,
            )

        raw_session = generate_opaque_token(32)
        ttl_seconds = int(current_app.config.get("SESSION_TTL_SECONDS", 28800))
        sess = (
            connection.execute(
                text(
                    """
                    SELECT session_id, expires_at
                    FROM public.loomstack_auth_create_session(
                      :user_id, :token_hash, :principal_type,
                      :ttl_seconds, :user_agent, :ip_prefix
                    )
                    """
                ),
                {
                    "user_id": user["user_id"],
                    "token_hash": hash_token(raw_session),
                    "principal_type": principal_type,
                    "ttl_seconds": ttl_seconds,
                    "user_agent": request.headers.get("User-Agent", ""),
                    "ip_prefix": ip_prefix(ip_addr),
                },
            )
            .mappings()
            .one()
        )

    onboarding_required = principal_type == "customer" and (
        not membership_rows
        or any(row.get("onboarding_status") != "COMPLETE" for row in membership_rows)
    )
    return jsonify(
        {
            "session": raw_session,
            "session_id": str(sess["session_id"]),
            "expires_at": sess["expires_at"].isoformat(),
            "principal_type": principal_type,
            "must_change_password": bool(user["must_change_password"]),
            "onboarding_required": onboarding_required,
            "user": {
                "user_id": str(user["user_id"]),
                "email": user["email"],
                "full_name": user["full_name"],
                "phone": user["phone_e164"],
                "email_verified": user["email_verified_at"] is not None,
                "phone_verified": user["phone_verified_at"] is not None,
                "mfa_enabled": bool(user["mfa_enabled"]),
            },
            "companies": membership_rows,
        }
    ), 200


# ---------------------------------------------------------------------------
# Session lifecycle & workspace listing
# ---------------------------------------------------------------------------


@auth_bp.post("/logout")
@require_authenticated_session
def logout():
    connection = get_db_connection()
    token_hash = getattr(g, "loomstack_session_token_hash", None)
    if token_hash:
        connection.execute(
            text("SELECT public.loomstack_auth_revoke_session(:token_hash, 'LOGOUT')"),
            {"token_hash": token_hash},
        )
    return jsonify({"logged_out": True}), 200


@auth_bp.post("/refresh")
@require_authenticated_session
def refresh_session():
    context = get_security_context()
    connection = get_db_connection()
    old_hash = getattr(g, "loomstack_session_token_hash", None)
    old_sid = getattr(g, "loomstack_session_id", None)
    raw_session = generate_opaque_token(32)
    ttl_seconds = int(current_app.config.get("SESSION_TTL_SECONDS", 28800))

    sess = (
        connection.execute(
            text(
                """
                SELECT session_id, expires_at
                FROM public.loomstack_auth_create_session(
                  :user_id, :token_hash, :principal_type,
                  :ttl_seconds, :user_agent, :ip_prefix, NULL, :rotated_from
                )
                """
            ),
            {
                "user_id": context.user_id,
                "token_hash": hash_token(raw_session),
                "principal_type": context.principal_type,
                "ttl_seconds": ttl_seconds,
                "user_agent": request.headers.get("User-Agent", ""),
                "ip_prefix": ip_prefix(_client_ip()),
                "rotated_from": UUID(old_sid) if old_sid else None,
            },
        )
        .mappings()
        .one()
    )
    if old_hash:
        connection.execute(
            text("SELECT public.loomstack_auth_revoke_session(:token_hash, 'ROTATED')"),
            {"token_hash": old_hash},
        )
    return jsonify(
        {
            "session": raw_session,
            "session_id": str(sess["session_id"]),
            "expires_at": sess["expires_at"].isoformat(),
            "principal_type": context.principal_type,
        }
    ), 200


@auth_bp.get("/workspaces")
@require_authenticated_session
def list_workspaces():
    context = get_security_context()
    connection = get_db_connection()
    if context.principal_type == "customer":
        rows = (
            connection.execute(
                text("SELECT * FROM public.loomstack_auth_list_customer_accounts(:user_id)"),
                {"user_id": context.user_id},
            )
            .mappings()
            .all()
        )
    else:
        rows = (
            connection.execute(
                text("SELECT * FROM public.loomstack_auth_list_internal_companies(:user_id)"),
                {"user_id": context.user_id},
            )
            .mappings()
            .all()
        )
    return jsonify(
        {
            "principal_type": context.principal_type,
            "companies": [_json_row(r) for r in rows],
        }
    )


@auth_bp.get("/me")
@require_internal_company
def me():
    context = get_security_context()
    connection = get_db_connection()
    user_state = (
        connection.execute(
            text("SELECT * FROM public.loomstack_auth_get_user_state(:user_id)"),
            {"user_id": context.user_id},
        )
        .mappings()
        .one_or_none()
    )
    is_owner = bool(
        connection.execute(
            text("SELECT public.loomstack_auth_is_owner(:user_id, :company_id)"),
            {"user_id": context.user_id, "company_id": context.company_id},
        ).scalar_one()
    )
    return jsonify(
        {
            "user_id": str(context.user_id),
            "company_id": str(context.company_id),
            "tenant_id": str(context.tenant_id) if context.tenant_id else None,
            "email": user_state["email"] if user_state else None,
            "full_name": user_state["full_name"] if user_state else None,
            "must_change_password": (
                bool(user_state["must_change_password"]) if user_state else False
            ),
            "mfa_enabled": bool(user_state["mfa_enabled"]) if user_state else False,
            "is_owner": is_owner,
        }
    )


# ---------------------------------------------------------------------------
# Staff/User activation, password change, forgot & reset, owner-issued tokens
# ---------------------------------------------------------------------------


@auth_bp.post("/activate")
def activate_account():
    payload = request.get_json(silent=True) or {}
    raw_token = str(payload.get("token", "")).strip()
    new_password = str(payload.get("password", ""))
    purpose = str(payload.get("purpose", "STAFF_ACTIVATION")).upper()
    if purpose not in {"STAFF_ACTIVATION", "CUSTOMER_ACTIVATION"}:
        return _error("VALIDATION_ERROR", "Invalid activation purpose.", 400)

    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    limit = int(current_app.config.get("AUTH_RATE_LIMIT_SENSITIVE", 10))
    if not _rate_limit("activate", _client_ip(), limit, window):
        return _error("RATE_LIMITED", "Too many activation attempts. Try again later.", 429)

    try:
        token_hash = hash_token(raw_token)
        validate_password_strength(new_password)
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)

    pw_hash = hash_password(new_password)
    engine = _get_engine(current_app)
    try:
        with engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        """
                        SELECT user_id, email, must_change_password
                        FROM public.loomstack_auth_consume_action_token(
                          :token_hash, :purpose, :pw_hash
                        )
                        """
                    ),
                    {"token_hash": token_hash, "purpose": purpose, "pw_hash": pw_hash},
                )
                .mappings()
                .one()
            )
    except DBAPIError:
        return _error(
            "TOKEN_INVALID",
            "Activation token is invalid, expired, revoked, or already used.",
            400,
        )

    return jsonify(
        {
            "activated": True,
            "user_id": str(row["user_id"]),
            "email": row["email"],
            "must_change_password": bool(row["must_change_password"]),
            "message": "Account activated. You can now sign in with your password.",
        }
    ), 200


@auth_bp.post("/forgot-password")
def forgot_password():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    if not email or "@" not in email:
        return _error("VALIDATION_ERROR", "A valid email address is required.", 400)

    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    limit = int(current_app.config.get("AUTH_RATE_LIMIT_SENSITIVE", 10))
    if not _rate_limit("forgot", f"{_client_ip()}:{email}", limit, window):
        return _error("RATE_LIMITED", "Too many requests. Try again later.", 429)

    delivery_note = (
        "If an eligible account exists for this email, a 6-digit password reset code "
        "has been sent."
    )
    readiness = provider_readiness(current_app.config)["email"]
    delivery_mode = readiness["mode"]
    email_configured = bool(readiness["configured"])

    engine = _get_engine(current_app)
    with engine.begin() as connection:
        user = (
            connection.execute(
                text("SELECT * FROM public.loomstack_auth_lookup_identity(:email)"),
                {"email": email},
            )
            .mappings()
            .one_or_none()
        )
        if user is not None and str(user["status"]).upper() == "ACTIVE":
            try:
                _issue_email_otp(
                    connection,
                    user_id=user["user_id"],
                    email=email,
                    recipient_name=str(user["full_name"] or email),
                    purpose="PASSWORD_RESET",
                )
            except DBAPIError:
                # Preserve non-enumerating response on active resend cooldown.
                pass

    return jsonify(
        {
            "accepted": True,
            "message": delivery_note,
            "delivery_mode": delivery_mode,
            "email_configured": email_configured,
            "expires_in_seconds": int(current_app.config.get("OTP_TTL_SECONDS", 300)),
            "resend_cooldown_seconds": int(
                current_app.config.get("OTP_RESEND_COOLDOWN_SECONDS", 60)
            ),
            "manual_admin_reset_available": True,
        }
    ), 200


@auth_bp.post("/reset-password")
def reset_password():
    payload = request.get_json(silent=True) or {}
    raw_token = str(payload.get("token", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    otp = str(payload.get("otp", "")).strip()
    new_password = str(payload.get("password", ""))

    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    limit = int(current_app.config.get("AUTH_RATE_LIMIT_SENSITIVE", 10))
    if not _rate_limit("reset", _client_ip(), limit, window):
        return _error("RATE_LIMITED", "Too many reset attempts. Try again later.", 429)

    try:
        validate_password_strength(new_password)
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)

    pw_hash = hash_password(new_password)
    engine = _get_engine(current_app)

    # Path A: Email + 6-digit OTP reset
    if email and otp:
        if not otp.isdigit() or len(otp) != 6:
            return _error("VALIDATION_ERROR", "Enter a valid 6-digit verification code.", 400)
        with engine.begin() as connection:
            user = (
                connection.execute(
                    text(
                        "SELECT user_id, status "
                        "FROM public.loomstack_auth_lookup_identity(:email)"
                    ),
                    {"email": email},
                )
                .mappings()
                .one_or_none()
            )
            if user is None or str(user["status"]).upper() != "ACTIVE":
                return _error(
                    "OTP_INVALID",
                    "Verification code is invalid, expired, or has already been used.",
                    400,
                )
            code_hash = hash_otp_code(
                str(user["user_id"]),
                "EMAIL",
                email,
                otp,
                purpose="PASSWORD_RESET",
                secret_key=_otp_hmac_secret(),
            )
            row = (
                connection.execute(
                    text(
                        """
                        SELECT succeeded, user_id, attempts_remaining, reason
                        FROM public.loomstack_auth_reset_password_with_otp(
                          :email, :code_hash, :pw_hash
                        )
                        """
                    ),
                    {"email": email, "code_hash": code_hash, "pw_hash": pw_hash},
                )
                .mappings()
                .one()
            )
            if not row["succeeded"]:
                status = 429 if row["reason"] == "TOO_MANY_ATTEMPTS" else 400
                return jsonify(
                    error={
                        "code": f"OTP_{row['reason']}",
                        "message": "Verification code is invalid, expired, or exceeded attempts.",
                    },
                    attempts_remaining=int(row["attempts_remaining"]),
                ), status
        return jsonify(
            {
                "reset": True,
                "user_id": str(row["user_id"]),
                "message": "Password updated and all previous sessions have been revoked.",
            }
        ), 200

    # Path B: Single-use owner-issued reset token
    try:
        token_hash = hash_token(raw_token)
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)

    try:
        with engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        """
                        SELECT user_id, email, must_change_password
                        FROM public.loomstack_auth_consume_action_token(
                          :token_hash, 'PASSWORD_RESET', :pw_hash
                        )
                        """
                    ),
                    {"token_hash": token_hash, "pw_hash": pw_hash},
                )
                .mappings()
                .one()
            )
    except DBAPIError:
        return _error(
            "TOKEN_INVALID",
            "Password reset token is invalid, expired, revoked, or already used.",
            400,
        )

    return jsonify(
        {
            "reset": True,
            "user_id": str(row["user_id"]),
            "message": "Password updated and all previous sessions have been revoked.",
        }
    ), 200


@auth_bp.post("/change-password")
@require_authenticated_session
def change_password():
    payload = request.get_json(silent=True) or {}
    current_password = str(payload.get("current_password", ""))
    new_password = str(payload.get("new_password", ""))
    if not current_password or not new_password:
        return _error("VALIDATION_ERROR", "Current and new passwords are required.", 400)
    try:
        validate_password_strength(new_password)
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)
    if current_password == new_password:
        return _error("VALIDATION_ERROR", "New password must differ from current password.", 400)

    context = get_security_context()
    connection = get_db_connection()
    user_state = (
        connection.execute(
            text("SELECT email FROM public.loomstack_auth_get_user_state(:user_id)"),
            {"user_id": context.user_id},
        )
        .mappings()
        .one_or_none()
    )
    if user_state is None:
        return _error("NOT_FOUND", "User account not found.", 404)
    identity = (
        connection.execute(
            text("SELECT password_hash FROM public.loomstack_auth_lookup_identity(:email)"),
            {"email": user_state["email"]},
        )
        .mappings()
        .one_or_none()
    )
    if identity is None or not verify_password(identity["password_hash"], current_password):
        return _error("INVALID_CREDENTIALS", "Current password is incorrect.", 401)

    current_sid = getattr(g, "loomstack_session_id", None)
    connection.execute(
        text(
            """
            SELECT public.loomstack_auth_set_password(
              :user_id, :pw_hash, true, true, :except_sid, :user_id
            )
            """
        ),
        {
            "user_id": context.user_id,
            "pw_hash": hash_password(new_password),
            "except_sid": UUID(current_sid) if current_sid else None,
        },
    )
    return jsonify({"changed": True, "must_change_password": False}), 200


@auth_bp.post("/admin/users/<uuid:target_user_id>/issue-token")
@require_internal_company
def admin_issue_action_token(target_user_id: UUID):
    """Owner-authorized single-use activation or password reset token issuance."""
    context = get_security_context()
    connection = get_db_connection()
    is_owner = bool(
        connection.execute(
            text("SELECT public.loomstack_auth_is_owner(:user_id, :company_id)"),
            {"user_id": context.user_id, "company_id": context.company_id},
        ).scalar_one()
    )
    if not is_owner:
        return _error("FORBIDDEN", "Only an authorized business owner may issue auth tokens.", 403)

    payload = request.get_json(silent=True) or {}
    purpose = str(payload.get("purpose", "PASSWORD_RESET")).upper()
    if purpose not in {"STAFF_ACTIVATION", "PASSWORD_RESET", "CUSTOMER_ACTIVATION"}:
        return _error("VALIDATION_ERROR", "Invalid token purpose.", 400)
    force_change = bool(payload.get("force_password_change", purpose == "PASSWORD_RESET"))
    default_ttl = (
        int(current_app.config.get("ACTIVATION_TOKEN_TTL_SECONDS", 86400))
        if purpose != "PASSWORD_RESET"
        else int(current_app.config.get("PASSWORD_RESET_TOKEN_TTL_SECONDS", 3600))
    )
    ttl = int(payload.get("expires_seconds", default_ttl))
    if ttl < 300 or ttl > 604800:
        return _error("VALIDATION_ERROR", "expires_seconds must be between 300 and 604800.", 400)

    raw_token = generate_opaque_token(32)
    try:
        row = (
            connection.execute(
                text(
                    """
                    SELECT token_id, expires_at
                    FROM public.loomstack_auth_issue_action_token(
                      :target_user_id, :purpose, :token_hash, :ttl,
                      :issued_by, :force_change
                    )
                    """
                ),
                {
                    "target_user_id": target_user_id,
                    "purpose": purpose,
                    "token_hash": hash_token(raw_token),
                    "ttl": ttl,
                    "issued_by": context.user_id,
                    "force_change": force_change,
                },
            )
            .mappings()
            .one()
        )
    except DBAPIError:
        return _error("NOT_ELIGIBLE", "Target user is missing or not eligible for this token.", 404)

    return jsonify(
        {
            "token_id": str(row["token_id"]),
            "purpose": purpose,
            "expires_at": row["expires_at"].isoformat(),
            "token": raw_token,
            "delivery_mode": "MANUAL",
            "message": (
                "Token issued once. Share securely with the user; it cannot be retrieved again."
            ),
        }
    ), 201


# ---------------------------------------------------------------------------
# Customer self-registration (mandatory dual verification before account creation)
# ---------------------------------------------------------------------------


def _pending_reg_token() -> str:
    return (
        request.headers.get("X-Registration-Token", "").strip()
        or str((request.get_json(silent=True) or {}).get("registration_token", "")).strip()
        or str(request.args.get("registration_token", "")).strip()
    )


def _pending_provider_mode(channel: str) -> str:
    mode_cfg = str(current_app.config.get("AUTH_VERIFICATION_MODE", "sandbox")).upper()
    if mode_cfg == "TEST":
        return "TEST"
    ready = provider_readiness(current_app.config)
    key = "email" if channel == "EMAIL" else "whatsapp"
    return "LIVE" if ready[key]["configured"] else "SANDBOX"


_ALLOWED_DELIVERY_STATUSES = frozenset(
    {"PENDING", "SENT", "DELIVERED", "READ", "FAILED", "SANDBOX_QUEUED", "TEST_CAPTURED"}
)


def _normalize_delivery_status(raw_status: object) -> str:
    status = str(raw_status or "").upper().strip()
    if status in _ALLOWED_DELIVERY_STATUSES:
        return status
    if status == "NOT_CONFIGURED":
        return "SANDBOX_QUEUED"
    return "FAILED"


def _db_error_response(exc: DBAPIError, *, default_code: str, default_message: str):
    """Map database exceptions honestly without turning outages into HTTP 400."""
    orig = getattr(exc, "orig", None)
    sqlstate = str(getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "")
    current_app.logger.warning(
        "auth_db_error code=%s sqlstate=%s exc=%s conn_invalidated=%s",
        default_code,
        sqlstate or "none",
        type(orig or exc).__name__,
        bool(getattr(exc, "connection_invalidated", False)),
    )
    if (
        isinstance(exc, OperationalError)
        or getattr(exc, "connection_invalidated", False)
        or sqlstate.startswith(("08", "53", "57"))
    ):
        return _error(
            "DATABASE_UNAVAILABLE",
            "Database is temporarily unreachable. Please check your connection and try again.",
            503,
        )
    if sqlstate == "23505" or "already exists" in str(exc).lower():
        return _error("EMAIL_EXISTS", "An account with this email already exists.", 409)
    if "cooldown" in str(exc).lower():
        return _error(
            "COOLDOWN_ACTIVE",
            "Please wait before requesting another verification code.",
            429,
        )
    if sqlstate == "22023":
        return _error("VALIDATION_ERROR", default_message, 400)
    return _error(default_code, default_message, 500)


def _create_pending_otp_row(
    connection,
    *,
    token_hash: str,
    reg_id: str,
    channel: str,
    destination: str,
) -> dict:
    ttl = int(current_app.config.get("OTP_TTL_SECONDS", 300))
    cooldown = int(current_app.config.get("OTP_RESEND_COOLDOWN_SECONDS", 60))
    mode = _pending_provider_mode(channel)
    otp = generate_otp_code(6)
    purpose = "EMAIL_VERIFY" if channel == "EMAIL" else "PHONE_VERIFY"
    otp_hash = hash_otp_code(
        reg_id,
        channel,
        destination,
        otp,
        purpose=purpose,
        secret_key=_otp_hmac_secret(),
    )
    row = (
        connection.execute(
            text(
                """
                SELECT challenge_id, registration_id, destination, expires_at, resend_after
                FROM public.loomstack_pending_reg_create_otp(
                  :token_hash, :channel, :destination, :code_hash,
                  :ttl, :cooldown, 5, :provider_mode
                )
                """
            ),
            {
                "token_hash": token_hash,
                "channel": channel,
                "destination": destination,
                "code_hash": otp_hash,
                "ttl": ttl,
                "cooldown": cooldown,
                "provider_mode": mode,
            },
        )
        .mappings()
        .one()
    )
    return {
        "challenge_id": str(row["challenge_id"]),
        "destination": row["destination"],
        "expires_at": row["expires_at"].isoformat(),
        "resend_after": row["resend_after"].isoformat(),
        "ttl": ttl,
        "otp": otp,
        "mode": mode,
    }


def _dispatch_and_record_pending_otp(
    engine,
    *,
    challenge: dict,
    channel: str,
    recipient_name: str,
) -> dict:
    """Dispatch OTP outside the registration DB transaction so failures never lose signup."""
    ttl = int(challenge["ttl"])
    otp = str(challenge["otp"])
    destination = str(challenge["destination"])
    challenge_id = str(challenge["challenge_id"])
    try:
        if channel == "EMAIL":
            rendered = render_email_template(
                "email_verification_otp",
                {
                    "recipient_name": recipient_name,
                    "otp_code": otp,
                    "expiry_minutes": max(1, ttl // 60),
                },
                company_name=str(current_app.config.get("GMAIL_SENDER_NAME", "Meghaji & Co.")),
            )
            delivery = dispatch_verification_message(
                channel="EMAIL",
                destination=destination,
                subject=rendered.subject,
                body=rendered.text_body,
                html_body=rendered.html_body,
                idempotency_key=f"pending-otp:{challenge_id}",
                config=current_app.config,
            )
        else:
            delivery = dispatch_verification_message(
                channel="PHONE",
                destination=destination,
                subject="LoomStack verification code",
                body=f"Your verification code expires in {max(1, ttl // 60)} minutes.",
                idempotency_key=f"pending-otp:{challenge_id}",
                config=current_app.config,
                otp_code=otp,
            )
    except Exception as exc:
        current_app.logger.warning(
            "pending_otp_dispatch_error channel=%s exc=%s", channel, type(exc).__name__
        )
        delivery = {
            "mode": challenge["mode"],
            "status": "FAILED",
            "external_reference": None,
            "error_code": "PROVIDER_ERROR",
            "message": "Could not send verification code right now. Tap Resend to retry.",
        }

    norm_status = _normalize_delivery_status(delivery.get("status"))
    delivery["status"] = norm_status
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "SELECT public.loomstack_pending_reg_record_delivery(:cid, :status, :msg_id)"
                ),
                {
                    "cid": UUID(challenge_id),
                    "status": norm_status,
                    "msg_id": delivery.get("external_reference"),
                },
            )
    except DBAPIError as exc:
        orig = getattr(exc, "orig", None)
        sqlstate = str(getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "")
        current_app.logger.warning(
            "pending_otp_record_delivery_failed channel=%s sqlstate=%s",
            channel,
            sqlstate or "none",
        )
    return delivery


def _issue_pending_otp(
    connection,
    *,
    token_hash: str,
    channel: str,
    destination: str,
    recipient_name: str,
) -> dict:
    reg_row = (
        connection.execute(
            text(
                "SELECT registration_id FROM public.loomstack_pending_reg_get_by_token(:token_hash)"
            ),
            {"token_hash": token_hash},
        )
        .mappings()
        .one_or_none()
    )
    if reg_row is None:
        raise ValueError("Pending registration not found.")
    challenge = _create_pending_otp_row(
        connection,
        token_hash=token_hash,
        reg_id=str(reg_row["registration_id"]),
        channel=channel,
        destination=destination,
    )
    if channel == "EMAIL":
        rendered = render_email_template(
            "email_verification_otp",
            {
                "recipient_name": recipient_name,
                "otp_code": challenge["otp"],
                "expiry_minutes": max(1, int(challenge["ttl"]) // 60),
            },
            company_name=str(current_app.config.get("GMAIL_SENDER_NAME", "Meghaji & Co.")),
        )
        delivery = dispatch_verification_message(
            channel="EMAIL",
            destination=destination,
            subject=rendered.subject,
            body=rendered.text_body,
            html_body=rendered.html_body,
            idempotency_key=f"pending-otp:{challenge['challenge_id']}",
            config=current_app.config,
        )
    else:
        ttl_mins = max(1, int(challenge["ttl"]) // 60)
        delivery = dispatch_verification_message(
            channel="PHONE",
            destination=destination,
            subject="LoomStack verification code",
            body=f"Your verification code expires in {ttl_mins} minutes.",
            idempotency_key=f"pending-otp:{challenge['challenge_id']}",
            config=current_app.config,
            otp_code=challenge["otp"],
        )

    norm_status = _normalize_delivery_status(delivery.get("status"))
    delivery["status"] = norm_status
    connection.execute(
        text(
            "SELECT public.loomstack_pending_reg_record_delivery(:cid, :status, :msg_id)"
        ),
        {
            "cid": UUID(challenge["challenge_id"]),
            "status": norm_status,
            "msg_id": delivery.get("external_reference"),
        },
    )
    return {
        "challenge_id": challenge["challenge_id"],
        "destination": challenge["destination"],
        "expires_at": challenge["expires_at"],
        "resend_after": challenge["resend_after"],
        "delivery": delivery,
    }


def _finalize_pending_registration(connection, *, token_hash: str, ip_addr: str) -> dict:
    user = (
        connection.execute(
            text("SELECT * FROM public.loomstack_pending_reg_finalize(:token_hash)"),
            {"token_hash": token_hash},
        )
        .mappings()
        .one()
    )
    raw_session = generate_opaque_token(32)
    ttl = int(current_app.config.get("SESSION_TTL_SECONDS", 28800))
    sess = (
        connection.execute(
            text(
                """
                SELECT session_id, expires_at
                FROM public.loomstack_auth_create_session(
                  :user_id, :token_hash, 'customer', :ttl, :ua, :ip
                )
                """
            ),
            {
                "user_id": user["user_id"],
                "token_hash": hash_token(raw_session),
                "ttl": ttl,
                "ua": request.headers.get("User-Agent", ""),
                "ip": ip_prefix(ip_addr),
            },
        )
        .mappings()
        .one()
    )
    # Send welcome email best-effort (never roll back verified registration on mail failure).
    try:
        rendered = render_email_template(
            "customer_welcome",
            {"recipient_name": str(user["full_name"])},
            company_name=str(current_app.config.get("GMAIL_SENDER_NAME", "Meghaji & Co.")),
        )
        dispatch_verification_message(
            channel="EMAIL",
            destination=str(user["email"]),
            subject=rendered.subject,
            body=rendered.text_body,
            html_body=rendered.html_body,
            idempotency_key=f"welcome:{user['user_id']}",
            config=current_app.config,
        )
    except Exception:
        current_app.logger.warning("Welcome email dispatch skipped or failed.")

    return {
        "account_created": True,
        "dual_verified": True,
        "email_verified": True,
        "phone_verified": True,
        "registration_status": "COMPLETED",
        "session": raw_session,
        "session_id": str(sess["session_id"]),
        "expires_at": sess["expires_at"].isoformat(),
        "principal_type": "customer",
        "onboarding_required": False,
        "account_tier": "SELF_SERVICE",
        "user": {
            "user_id": str(user["user_id"]),
            "email": user["email"],
            "full_name": user["full_name"],
            "phone": user["phone_e164"],
            "email_verified": True,
            "phone_verified": True,
            "mfa_enabled": False,
            "account_tier": "SELF_SERVICE",
        },
        "companies": [],
        "message": (
            "Email and WhatsApp verified! Welcome to your LoomStack customer showroom."
        ),
    }


@auth_bp.post("/customer/register")
def register_customer():
    """Start a temporary 24-hour customer registration requiring BOTH email & WhatsApp OTPs.

    Does NOT create app_user, customer records, memberships, roles, permissions, or sessions
    until both OTPs are independently verified.
    """
    payload = request.get_json(silent=True) or {}
    full_name = str(payload.get("full_name", "")).strip()
    password = str(payload.get("password", ""))

    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    limit = int(current_app.config.get("AUTH_RATE_LIMIT_SENSITIVE", 10))
    ip_addr = _client_ip()
    if not _rate_limit("cust-register", ip_addr, limit, window):
        return _error("RATE_LIMITED", "Too many registration attempts. Try again later.", 429)

    if len(full_name) < 2:
        return _error("VALIDATION_ERROR", "Full name is required.", 400)
    try:
        email = normalize_optional_email(payload.get("email"))
        if not email:
            raise ValueError("A valid email address is required.")
        phone = normalize_optional_phone(payload.get("phone"))
        if not phone:
            raise ValueError("A valid WhatsApp mobile number is required.")
        validate_password_strength(password)
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)

    raw_reg_token = generate_opaque_token(32)
    reg_token_hash = hash_token(raw_reg_token)
    pending_ttl = int(current_app.config.get("PENDING_REGISTRATION_TTL_SECONDS", 86400))

    engine = _get_engine(current_app)
    try:
        with engine.begin() as connection:
            reg = (
                connection.execute(
                    text(
                        """
                        SELECT registration_id, email, phone_e164, full_name, expires_at
                        FROM public.loomstack_pending_reg_create(
                          :full_name, :email, :phone, :pw_hash, :token_hash, :ttl
                        )
                        """
                    ),
                    {
                        "full_name": full_name,
                        "email": email,
                        "phone": phone,
                        "pw_hash": hash_password(password),
                        "token_hash": reg_token_hash,
                        "ttl": pending_ttl,
                    },
                )
                .mappings()
                .one()
            )
            email_ch = _create_pending_otp_row(
                connection,
                token_hash=reg_token_hash,
                reg_id=str(reg["registration_id"]),
                channel="EMAIL",
                destination=email,
            )
            phone_ch = _create_pending_otp_row(
                connection,
                token_hash=reg_token_hash,
                reg_id=str(reg["registration_id"]),
                channel="PHONE",
                destination=phone,
            )
    except DBAPIError as exc:
        return _db_error_response(
            exc,
            default_code="REGISTRATION_FAILED",
            default_message="Could not start registration.",
        )

    # Dispatch external OTP messages OUTSIDE the DB transaction so any Gmail or
    # WhatsApp error still preserves the pending registration for safe retry.
    email_del = _dispatch_and_record_pending_otp(
        engine, challenge=email_ch, channel="EMAIL", recipient_name=full_name
    )
    phone_del = _dispatch_and_record_pending_otp(
        engine, challenge=phone_ch, channel="PHONE", recipient_name=full_name
    )
    return jsonify(
        {
            "registration_token": raw_reg_token,
            "registration_id": str(reg["registration_id"]),
            "registration_status": "PENDING_DUAL_VERIFICATION",
            "account_created": False,
            "dual_verified": False,
            "email": reg["email"],
            "phone": reg["phone_e164"],
            "full_name": reg["full_name"],
            "email_verified": False,
            "phone_verified": False,
            "session": None,
            "expires_at": reg["expires_at"].isoformat(),
            "verification_challenge_id": email_ch["challenge_id"],
            "email_challenge_id": email_ch["challenge_id"],
            "email_resend_after": email_ch["resend_after"],
            "resend_after": email_ch["resend_after"],
            "email_provider_mode": email_del.get("mode", "SANDBOX"),
            "email_delivery_status": email_del.get("status", "FAILED"),
            **(
                {"email_error_code": email_del["error_code"]}
                if email_del.get("error_code")
                else {}
            ),
            "phone_challenge_id": phone_ch["challenge_id"],
            "phone_resend_after": phone_ch["resend_after"],
            "phone_provider_mode": phone_del.get("mode", "SANDBOX"),
            "phone_delivery_status": phone_del.get("status", "FAILED"),
            **(
                {"phone_error_code": phone_del["error_code"]}
                if phone_del.get("error_code")
                else {}
            ),
            "message": (
                "Registration started. Verify BOTH your email and WhatsApp codes "
                "within 24 hours to create your account."
                if email_del.get("status") != "FAILED" and phone_del.get("status") != "FAILED"
                else (
                    "Registration saved. One or more verification codes could not be sent yet; "
                    "you can retry delivery on the next screen."
                )
            ),
        }
    ), 202


@auth_bp.get("/customer/registration/status")
def pending_registration_status():
    raw_token = _pending_reg_token()
    if len(raw_token) < 20:
        return _error("VALIDATION_ERROR", "A valid registration_token is required.", 400)
    engine = _get_engine(current_app)
    with engine.begin() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_get_by_token(:token_hash)"
                ),
                {"token_hash": hash_token(raw_token)},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return _error("NOT_FOUND", "Pending registration not found.", 404)
    ev = row["email_verified_at"] is not None
    pv = row["phone_verified_at"] is not None
    return jsonify(
        {
            "registration_id": str(row["registration_id"]),
            "registration_status": row["status"],
            "account_created": row["status"] == "COMPLETED",
            "full_name": row["full_name"],
            "email": row["email"],
            "phone": row["phone_e164"],
            "email_verified": ev,
            "phone_verified": pv,
            "dual_verified": ev and pv,
            "expires_at": row["expires_at"].isoformat(),
            "providers": provider_readiness(current_app.config),
        }
    ), 200


@auth_bp.post("/customer/registration/resend")
def pending_registration_resend():
    payload = request.get_json(silent=True) or {}
    raw_token = _pending_reg_token()
    channel = str(payload.get("channel", "")).upper().strip()
    if len(raw_token) < 20 or channel not in {"EMAIL", "PHONE"}:
        return _error(
            "VALIDATION_ERROR",
            "registration_token and channel (EMAIL/PHONE) required.",
            400,
        )
    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    limit = int(current_app.config.get("AUTH_RATE_LIMIT_SENSITIVE", 10))
    if not _rate_limit("pending-otp", f"{_client_ip()}:{channel}", limit, window):
        return _error("RATE_LIMITED", "Too many OTP resend requests. Try again later.", 429)

    token_hash = hash_token(raw_token)
    engine = _get_engine(current_app)
    try:
        with engine.begin() as connection:
            reg = (
                connection.execute(
                    text("SELECT * FROM public.loomstack_pending_reg_get_by_token(:token_hash)"),
                    {"token_hash": token_hash},
                )
                .mappings()
                .one_or_none()
            )
            if reg is None:
                return _error("NOT_FOUND", "Pending registration not found.", 404)
            if reg["status"] != "PENDING":
                return _error(
                    "REGISTRATION_INACTIVE",
                    "Pending registration expired or completed.",
                    409,
                )
            dest = str(reg["email"] if channel == "EMAIL" else reg["phone_e164"])
            challenge = _create_pending_otp_row(
                connection,
                token_hash=token_hash,
                reg_id=str(reg["registration_id"]),
                channel=channel,
                destination=dest,
            )
            recipient_name = str(reg["full_name"])
    except DBAPIError as exc:
        return _db_error_response(
            exc,
            default_code="CHALLENGE_FAILED",
            default_message="Unable to resend verification code.",
        )

    del_info = _dispatch_and_record_pending_otp(
        engine, challenge=challenge, channel=channel, recipient_name=recipient_name
    )
    http_status = 502 if del_info.get("status") == "FAILED" else 200
    return jsonify(
        {
            "challenge_id": challenge["challenge_id"],
            "channel": channel,
            "destination": challenge["destination"],
            "expires_at": challenge["expires_at"],
            "resend_after": challenge["resend_after"],
            "provider_mode": del_info.get("mode", "SANDBOX"),
            "delivery_status": del_info.get("status", "FAILED"),
            "message": del_info.get("message", "Verification code processed."),
            **({"error_code": del_info["error_code"]} if del_info.get("error_code") else {}),
        }
    ), http_status


@auth_bp.post("/customer/registration/verify")
def pending_registration_verify():
    payload = request.get_json(silent=True) or {}
    raw_token = _pending_reg_token()
    channel = str(payload.get("channel", "")).upper().strip()
    challenge_id_raw = str(payload.get("challenge_id", "")).strip()
    code = str(payload.get("code", "")).strip()
    if len(raw_token) < 20 or channel not in {"EMAIL", "PHONE"} or not code:
        return _error(
            "VALIDATION_ERROR",
            "registration_token, channel, and code are required.",
            400,
        )
    try:
        challenge_id = UUID(challenge_id_raw)
    except ValueError:
        return _error("VALIDATION_ERROR", "Valid challenge_id is required.", 400)

    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    limit = int(current_app.config.get("AUTH_RATE_LIMIT_SENSITIVE", 10)) * 2
    if not _rate_limit("pending-verify", f"{_client_ip()}:{channel}", limit, window):
        return _error("RATE_LIMITED", "Too many verification attempts. Try again later.", 429)

    token_hash = hash_token(raw_token)
    purpose = "EMAIL_VERIFY" if channel == "EMAIL" else "PHONE_VERIFY"
    engine = _get_engine(current_app)
    with engine.begin() as connection:
        reg = (
            connection.execute(
                text("SELECT * FROM public.loomstack_pending_reg_get_by_token(:token_hash)"),
                {"token_hash": token_hash},
            )
            .mappings()
            .one_or_none()
        )
        if reg is None:
            return _error("NOT_FOUND", "Pending registration not found.", 404)
        dest = str(reg["email"] if channel == "EMAIL" else reg["phone_e164"])
        code_hash = hash_otp_code(
            str(reg["registration_id"]),
            channel,
            dest,
            code,
            purpose=purpose,
            secret_key=_otp_hmac_secret(),
        )
        res = (
            connection.execute(
                text(
                    """
                    SELECT * FROM public.loomstack_pending_reg_verify_otp(
                      :token_hash, :challenge_id, :channel, :code_hash
                    )
                    """
                ),
                {
                    "token_hash": token_hash,
                    "challenge_id": challenge_id,
                    "channel": channel,
                    "code_hash": code_hash,
                },
            )
            .mappings()
            .one()
        )
        if not res["verified"]:
            status_code = 429 if res["reason"] == "TOO_MANY_ATTEMPTS" else 400
            return jsonify(
                error={
                    "code": f"VERIFICATION_{res['reason']}",
                    "message": (
                        f"Verification failed ({res['reason'].lower().replace('_', ' ')})."
                    ),
                },
                attempts_remaining=int(res["attempts_remaining"]),
                email_verified=bool(res["email_verified"]),
                phone_verified=bool(res["phone_verified"]),
                account_created=False,
            ), status_code

        if res["both_verified"]:
            try:
                finalized = _finalize_pending_registration(
                    connection, token_hash=token_hash, ip_addr=_client_ip()
                )
            except DBAPIError as exc:
                if "23505" in str(exc) or "already exists" in str(exc).lower():
                    return _error("EMAIL_EXISTS", "An account with this email already exists.", 409)
                return _error("FINALIZATION_FAILED", "Could not finalize account creation.", 400)
            return jsonify(finalized), 201

    return jsonify(
        {
            "verified": True,
            "channel": channel,
            "email_verified": bool(res["email_verified"]),
            "phone_verified": bool(res["phone_verified"]),
            "dual_verified": False,
            "account_created": False,
            "session": None,
            "message": (
                "Email verified. Now verify your WhatsApp mobile number to create your account."
                if channel == "EMAIL"
                else "WhatsApp verified. Now verify your email address to create your account."
            ),
        }
    ), 200


@auth_bp.post("/customer/registration/change-contact")
def pending_registration_change_contact():
    payload = request.get_json(silent=True) or {}
    raw_token = _pending_reg_token()
    channel = str(payload.get("channel", "")).upper().strip()
    if len(raw_token) < 20 or channel not in {"EMAIL", "PHONE"}:
        return _error("VALIDATION_ERROR", "registration_token and channel required.", 400)
    try:
        if channel == "EMAIL":
            new_dest = normalize_optional_email(payload.get("email"))
            if not new_dest:
                raise ValueError("A valid email address is required.")
        else:
            new_dest = normalize_optional_phone(payload.get("phone"))
            if not new_dest:
                raise ValueError("A valid WhatsApp mobile number is required.")
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)

    token_hash = hash_token(raw_token)
    engine = _get_engine(current_app)
    try:
        with engine.begin() as connection:
            updated = (
                connection.execute(
                    text(
                        """
                        SELECT * FROM public.loomstack_pending_reg_change_contact(
                          :token_hash, :channel, :new_dest
                        )
                        """
                    ),
                    {"token_hash": token_hash, "channel": channel, "new_dest": new_dest},
                )
                .mappings()
                .one()
            )
            reg_info = (
                connection.execute(
                    text(
                        "SELECT full_name "
                        "FROM public.loomstack_pending_reg_get_by_token(:token_hash)"
                    ),
                    {"token_hash": token_hash},
                )
                .mappings()
                .one()
            )
            challenge = _create_pending_otp_row(
                connection,
                token_hash=token_hash,
                reg_id=str(updated["registration_id"]),
                channel=channel,
                destination=new_dest,
            )
            recipient_name = str(reg_info["full_name"])
    except DBAPIError as exc:
        return _db_error_response(
            exc,
            default_code="UPDATE_FAILED",
            default_message="Could not update contact details.",
        )

    del_info = _dispatch_and_record_pending_otp(
        engine, challenge=challenge, channel=channel, recipient_name=recipient_name
    )
    return jsonify(
        {
            "updated": True,
            "channel": channel,
            "email": updated["email"],
            "phone": updated["phone_e164"],
            "email_verified": bool(updated["email_verified"]),
            "phone_verified": bool(updated["phone_verified"]),
            "challenge_id": challenge["challenge_id"],
            "resend_after": challenge["resend_after"],
            "provider_mode": del_info.get("mode", "SANDBOX"),
            "delivery_status": del_info.get("status", "FAILED"),
            "message": (
                f"{'Email' if channel == 'EMAIL' else 'WhatsApp number'} updated. "
                "Previous verification was cleared and a new code was issued."
            ),
        }
    ), 200


@auth_bp.post("/customer/registration/complete")
def pending_registration_complete():
    """Explicit finalization endpoint — strictly enforces BOTH email & WhatsApp verified."""
    raw_token = _pending_reg_token()
    if len(raw_token) < 20:
        return _error("VALIDATION_ERROR", "registration_token is required.", 400)
    token_hash = hash_token(raw_token)
    engine = _get_engine(current_app)
    try:
        with engine.begin() as connection:
            finalized = _finalize_pending_registration(
                connection, token_hash=token_hash, ip_addr=_client_ip()
            )
    except DBAPIError as exc:
        msg = str(exc).lower()
        if "must be verified" in msg:
            return _error(
                "DUAL_VERIFICATION_REQUIRED",
                "Both email and WhatsApp mobile number must be verified before account creation.",
                409,
            )
        return _db_error_response(
            exc,
            default_code="FINALIZATION_FAILED",
            default_message="Pending registration expired or could not be finalized.",
        )
    return jsonify(finalized), 201


@auth_bp.post("/admin/cleanup-pending-registrations")
@require_internal_company
def admin_cleanup_pending_registrations():
    """Owner-authorized cleanup of expired and superseded pending registrations."""
    context = get_security_context()
    connection = get_db_connection()
    is_owner = bool(
        connection.execute(
            text("SELECT public.loomstack_auth_is_owner(:user_id, :company_id)"),
            {"user_id": context.user_id, "company_id": context.company_id},
        ).scalar_one()
    )
    if not is_owner:
        return _error("FORBIDDEN", "Only an authorized business owner may run cleanup.", 403)
    row = (
        connection.execute(
            text("SELECT * FROM public.loomstack_cleanup_expired_pending_registrations(24)")
        )
        .mappings()
        .one()
    )
    return jsonify(
        {
            "expired_count": int(row["expired_count"]),
            "deleted_count": int(row["deleted_count"]),
        }
    ), 200


# ---------------------------------------------------------------------------
# Contact verification OTP challenges & TOTP MFA
# ---------------------------------------------------------------------------


@auth_bp.get("/verification/status")
@require_authenticated_session
def verification_status():
    context = get_security_context()
    connection = get_db_connection()
    state = (
        connection.execute(
            text("SELECT * FROM public.loomstack_auth_get_user_state(:user_id)"),
            {"user_id": context.user_id},
        )
        .mappings()
        .one_or_none()
    )
    if state is None:
        return _error("NOT_FOUND", "User not found.", 404)
    return jsonify(
        {
            "user_id": str(state["user_id"]),
            "email": state["email"],
            "phone": state["phone_e164"],
            "email_verified": state["email_verified_at"] is not None,
            "phone_verified": state["phone_verified_at"] is not None,
            "mfa_enabled": bool(state["mfa_enabled"]),
            "providers": provider_readiness(current_app.config),
        }
    )


@auth_bp.post("/verification/request")
@require_authenticated_session
def request_verification_code():
    payload = request.get_json(silent=True) or {}
    channel = str(payload.get("channel", "")).upper()
    if channel not in {"EMAIL", "PHONE"}:
        return _error("VALIDATION_ERROR", "Channel must be EMAIL or PHONE.", 400)
    default_purpose = "EMAIL_VERIFY" if channel == "EMAIL" else "PHONE_VERIFY"
    purpose = str(payload.get("purpose", default_purpose)).upper()
    if purpose not in {"EMAIL_VERIFY", "PHONE_VERIFY", "PASSWORD_RESET"}:
        return _error("VALIDATION_ERROR", "Invalid verification purpose.", 400)

    context = get_security_context()
    connection = get_db_connection()
    window = int(current_app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300))
    limit = int(current_app.config.get("AUTH_RATE_LIMIT_SENSITIVE", 10))
    if not _rate_limit("otp-req", f"{context.user_id}:{channel}:{purpose}", limit, window):
        return _error("RATE_LIMITED", "Too many verification requests. Try again later.", 429)

    state = (
        connection.execute(
            text("SELECT * FROM public.loomstack_auth_get_user_state(:user_id)"),
            {"user_id": context.user_id},
        )
        .mappings()
        .one_or_none()
    )
    if state is None:
        return _error("NOT_FOUND", "User not found.", 404)

    if channel == "EMAIL":
        destination = str(state["email"]).strip().lower()
        try:
            issued = _issue_email_otp(
                connection,
                user_id=context.user_id,
                email=destination,
                recipient_name=str(state["full_name"] or destination),
                purpose=purpose,
            )
        except DBAPIError as exc:
            if "cooldown" in str(exc).lower():
                return _error(
                    "COOLDOWN_ACTIVE",
                    "Please wait before requesting another verification code.",
                    429,
                )
            return _error("CHALLENGE_FAILED", "Unable to create verification challenge.", 400)

        delivery = issued["delivery"]
        return jsonify(
            {
                "challenge_id": issued["challenge_id"],
                "channel": channel,
                "purpose": purpose,
                "destination": destination,
                "expires_at": issued["expires_at"],
                "resend_after": issued["resend_after"],
                "provider_mode": delivery["mode"],
                "delivery_status": delivery["status"],
                "message": delivery["message"],
            }
        ), 201

    raw_phone = payload.get("phone") or state["phone_e164"]
    try:
        normalized = normalize_optional_phone(raw_phone)
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)
    if not normalized:
        return _error("VALIDATION_ERROR", "A valid mobile number is required.", 400)
    destination = normalized
    connection.execute(
        text("SELECT public.loomstack_auth_update_own_phone(:user_id, :phone)"),
        {"user_id": context.user_id, "phone": destination},
    )

    otp = generate_otp_code(6)
    otp_hash = hash_otp_code(
        str(context.user_id),
        channel,
        destination,
        otp,
        purpose=purpose,
        secret_key=_otp_hmac_secret(),
    )
    ttl = int(current_app.config.get("OTP_TTL_SECONDS", 300))
    cooldown = int(current_app.config.get("OTP_RESEND_COOLDOWN_SECONDS", 60))
    mode_cfg = str(current_app.config.get("AUTH_VERIFICATION_MODE", "sandbox")).upper()
    wa_ready = bool(provider_readiness(current_app.config)["whatsapp"]["configured"])
    provider_mode = "TEST" if mode_cfg == "TEST" else ("LIVE" if wa_ready else "SANDBOX")

    try:
        row = (
            connection.execute(
                text(
                    """
                    SELECT challenge_id, expires_at, resend_after
                    FROM public.loomstack_auth_create_verification_challenge(
                      :user_id, :channel, :destination, :code_hash,
                      :ttl, :cooldown, 5, :provider_mode, :purpose
                    )
                    """
                ),
                {
                    "user_id": context.user_id,
                    "channel": channel,
                    "destination": destination,
                    "code_hash": otp_hash,
                    "ttl": ttl,
                    "cooldown": cooldown,
                    "provider_mode": provider_mode,
                    "purpose": purpose,
                },
            )
            .mappings()
            .one()
        )
    except DBAPIError as exc:
        if "cooldown" in str(exc).lower():
            return _error(
                "COOLDOWN_ACTIVE",
                "Please wait before requesting another verification code.",
                429,
            )
        return _error("CHALLENGE_FAILED", "Unable to create verification challenge.", 400)

    delivery = dispatch_verification_message(
        channel=channel,
        destination=destination,
        subject="LoomStack verification code",
        body=f"Your verification code expires in {max(1, ttl // 60)} minutes.",
        idempotency_key=str(row["challenge_id"]),
        config=current_app.config,
        otp_code=otp,
    )

    http_status = 502 if delivery["status"] == "FAILED" else 201
    return jsonify(
        {
            "challenge_id": str(row["challenge_id"]),
            "channel": channel,
            "purpose": purpose,
            "destination": destination,
            "expires_at": row["expires_at"].isoformat(),
            "resend_after": row["resend_after"].isoformat(),
            "provider_mode": delivery["mode"],
            "delivery_status": delivery["status"],
            "message": delivery["message"],
            **({"error_code": delivery["error_code"]} if delivery.get("error_code") else {}),
        }
    ), http_status


@auth_bp.post("/verification/confirm")
@require_authenticated_session
def confirm_verification_code():
    payload = request.get_json(silent=True) or {}
    challenge_id_raw = str(payload.get("challenge_id", "")).strip()
    channel = str(payload.get("channel", "")).upper()
    destination = str(payload.get("destination", "")).strip()
    code = str(payload.get("code", "")).strip()
    default_purpose = "EMAIL_VERIFY" if channel == "EMAIL" else "PHONE_VERIFY"
    purpose = str(payload.get("purpose", default_purpose)).upper()

    try:
        challenge_id = UUID(challenge_id_raw)
    except ValueError:
        return _error("VALIDATION_ERROR", "Valid challenge_id is required.", 400)
    if channel not in {"EMAIL", "PHONE"} or not code:
        return _error("VALIDATION_ERROR", "channel and verification code are required.", 400)
    if purpose not in {"EMAIL_VERIFY", "PHONE_VERIFY", "PASSWORD_RESET"}:
        return _error("VALIDATION_ERROR", "Invalid verification purpose.", 400)

    context = get_security_context()
    connection = get_db_connection()
    if not destination:
        state = (
            connection.execute(
                text(
                    "SELECT email, phone_e164 "
                    "FROM public.loomstack_auth_get_user_state(:user_id)"
                ),
                {"user_id": context.user_id},
            )
            .mappings()
            .one_or_none()
        )
        if state is not None:
            destination = (
                str(state["email"]) if channel == "EMAIL" else str(state["phone_e164"] or "")
            )

    code_hash = hash_otp_code(
        str(context.user_id),
        channel,
        destination,
        code,
        purpose=purpose,
        secret_key=_otp_hmac_secret(),
    )
    row = (
        connection.execute(
            text(
                """
                SELECT verified, channel, destination, attempts_remaining, reason
                FROM public.loomstack_auth_verify_challenge(
                  :challenge_id, :user_id, :code_hash, :purpose
                )
                """
            ),
            {
                "challenge_id": challenge_id,
                "user_id": context.user_id,
                "code_hash": code_hash,
                "purpose": purpose,
            },
        )
        .mappings()
        .one()
    )
    if not row["verified"]:
        status = 429 if row["reason"] == "TOO_MANY_ATTEMPTS" else 400
        return jsonify(
            error={
                "code": f"VERIFICATION_{row['reason']}",
                "message": f"Verification failed ({row['reason'].lower().replace('_', ' ')}).",
            },
            attempts_remaining=int(row["attempts_remaining"]),
        ), status

    return jsonify(
        {
            "verified": True,
            "channel": row["channel"],
            "purpose": purpose,
            "destination": row["destination"],
        }
    ), 200


@auth_bp.post("/mfa/enroll")
@require_authenticated_session
def mfa_enroll():
    context = get_security_context()
    connection = get_db_connection()
    master = _mfa_master_secret()
    if not master:
        return _error(
            "MFA_NOT_CONFIGURED",
            "Authenticator MFA is not configured on this server yet. "
            "You can continue using the showroom.",
            503,
        )

    state = (
        connection.execute(
            text("SELECT email FROM public.loomstack_auth_get_user_state(:user_id)"),
            {"user_id": context.user_id},
        )
        .mappings()
        .one_or_none()
    )
    if state is None:
        return _error("NOT_FOUND", "User not found.", 404)

    secret_b32 = generate_totp_secret()
    protected = protect_totp_secret(secret_b32, master)
    factor_id = connection.execute(
        text(
            "SELECT public.loomstack_auth_enroll_mfa("
            ":user_id, :protected, 'LoomStack Authenticator')"
        ),
        {"user_id": context.user_id, "protected": protected},
    ).scalar_one()

    return jsonify(
        {
            "factor_id": str(factor_id),
            "factor_type": "TOTP",
            "secret": secret_b32,
            "otpauth_uri": build_otpauth_uri(secret_b32, str(state["email"])),
            "message": "Add this key to your authenticator app, then confirm with a 6-digit code.",
        }
    ), 201


def _verify_user_totp_or_recovery(
    connection,
    user_id: UUID,
    *,
    totp_code: str = "",
    recovery_code: str = "",
    customer_account_id: UUID | None = None,
) -> tuple[bool, str]:
    master = _mfa_master_secret()
    if recovery_code:
        used = bool(
            connection.execute(
                text("SELECT public.loomstack_auth_consume_recovery_code(:user_id, :code_hash)"),
                {"user_id": user_id, "code_hash": hash_recovery_code(recovery_code)},
            ).scalar_one()
        )
        if not used:
            return False, "Invalid or already used recovery code."
        if customer_account_id is not None:
            factor = (
                connection.execute(
                    text("SELECT factor_id FROM public.loomstack_auth_get_mfa_factor(:user_id)"),
                    {"user_id": user_id},
                )
                .mappings()
                .one_or_none()
            )
            if factor is not None:
                import time

                connection.execute(
                    text(
                        """
                        SELECT public.loomstack_auth_mark_mfa_verified(
                          :user_id, :factor_id, :step, :account_id
                        )
                        """
                    ),
                    {
                        "user_id": user_id,
                        "factor_id": factor["factor_id"],
                        "step": int(time.time()),
                        "account_id": customer_account_id,
                    },
                )
        return True, "RECOVERY_CODE"

    if not totp_code:
        return False, "A 6-digit authenticator code or recovery code is required."
    factor = (
        connection.execute(
            text("SELECT * FROM public.loomstack_auth_get_mfa_factor(:user_id)"),
            {"user_id": user_id},
        )
        .mappings()
        .one_or_none()
    )
    if factor is None:
        return False, "MFA is not enrolled for this account."
    secret_b32 = unprotect_totp_secret(factor["secret_protected"], master)
    matched_step = verify_totp(secret_b32, totp_code)
    if matched_step is None:
        return False, "Invalid authenticator code."
    ok = bool(
        connection.execute(
            text(
                """
                SELECT public.loomstack_auth_mark_mfa_verified(
                  :user_id, :factor_id, :step, :account_id
                )
                """
            ),
            {
                "user_id": user_id,
                "factor_id": factor["factor_id"],
                "step": matched_step,
                "account_id": customer_account_id,
            },
        ).scalar_one()
    )
    if not ok:
        return False, "Authenticator code was already used. Wait for the next code."
    return True, "TOTP"


@auth_bp.post("/mfa/confirm")
@require_authenticated_session
def mfa_confirm():
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code", "")).strip()
    raw_acct = str(payload.get("customer_account_id", "")).strip()
    acct_id = None
    if raw_acct:
        try:
            acct_id = UUID(raw_acct)
        except ValueError:
            return _error("VALIDATION_ERROR", "Invalid customer_account_id.", 400)

    context = get_security_context()
    connection = get_db_connection()
    ok, detail = _verify_user_totp_or_recovery(
        connection, context.user_id, totp_code=code, customer_account_id=acct_id
    )
    if not ok:
        return _error("MFA_INVALID", detail, 400)

    raw_codes, code_hashes = generate_recovery_codes(8)
    connection.execute(
        text("SELECT public.loomstack_auth_replace_recovery_codes(:user_id, :hashes)"),
        {"user_id": context.user_id, "hashes": code_hashes},
    )
    return jsonify(
        {
            "mfa_enabled": True,
            "recovery_codes": raw_codes,
            "message": "MFA enabled. Save these single-use recovery codes in a safe place.",
        }
    ), 200


@auth_bp.post("/mfa/verify")
@require_authenticated_session
def mfa_verify():
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code", "")).strip()
    recovery = str(payload.get("recovery_code", "")).strip()
    raw_acct = str(payload.get("customer_account_id", "")).strip()
    acct_id = None
    if raw_acct:
        try:
            acct_id = UUID(raw_acct)
        except ValueError:
            return _error("VALIDATION_ERROR", "Invalid customer_account_id.", 400)

    context = get_security_context()
    connection = get_db_connection()
    ok, detail = _verify_user_totp_or_recovery(
        connection,
        context.user_id,
        totp_code=code,
        recovery_code=recovery,
        customer_account_id=acct_id,
    )
    if not ok:
        return _error("MFA_INVALID", detail, 400)
    return jsonify({"verified": True, "method": detail}), 200


# ---------------------------------------------------------------------------
# Customer portal invitation claim (pre-membership) & onboarding status
# ---------------------------------------------------------------------------


def _fetch_onboarding_row(connection, user_id, customer_account_id):
    return (
        connection.execute(
            text(
                """
                SELECT * FROM public.loomstack_auth_get_customer_onboarding_row(
                  :user_id, :customer_account_id
                )
                """
            ),
            {"user_id": user_id, "customer_account_id": customer_account_id},
        )
        .mappings()
        .one_or_none()
    )


@auth_bp.post("/portal/claim-invitation")
@require_customer_onboarding
def portal_claim_invitation():
    """Claim a staff-authorized customer portal invitation using a cryptographic token.

    Accepts a signed pre-membership customer_onboarding context so brand-new
    customers can claim an invitation without already having a portal membership.
    Requires verified email and mobile ownership; never matches by name/PAN/GSTIN.
    """
    payload = request.get_json(silent=True) or {}
    raw_token = str(payload.get("claim_token") or "").strip()
    if not raw_token:
        return _error(
            "CLAIM_TOKEN_REQUIRED",
            (
                "A staff-issued invitation claim token is required. "
                "Accounts cannot be claimed using business name, PAN, or GSTIN alone."
            ),
            403,
        )
    try:
        token_hash = hash_invite_token(raw_token)
        email, phone = require_onboarding_contacts(payload.get("email"), payload.get("phone"))
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)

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
    except DBAPIError as exc:
        msg = str(exc).lower()
        if "verified before claiming" in msg:
            return _error(
                "CONTACT_VERIFICATION_REQUIRED",
                "Verify both your email address and mobile number before claiming an invitation.",
                409,
            )
        if "must match your verified" in msg:
            return _error(
                "CONTACT_MISMATCH",
                "Claim email and mobile number must match your verified account details.",
                403,
            )
        return _error(
            "INVITATION_INVALID",
            "Invitation token is invalid, expired, revoked, or already claimed.",
            403,
        )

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
        return _error("NOT_FOUND", "Membership not found.", 404)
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
        return _error("VALIDATION_ERROR", str(exc), 400)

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
        return _error("NOT_FOUND", "Membership not found.", 404)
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
            SELECT public.loomstack_auth_update_customer_onboarding_status(
              :user_id, :account_id, :status
            )
            """
        ),
        {
            "user_id": context.user_id,
            "account_id": context.customer_account_id,
            "status": state["onboarding_status"],
        },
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
    """Confirm MFA step with a real TOTP or recovery code after email/phone verification."""
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code") or "").strip()
    recovery = str(payload.get("recovery_code") or "").strip()
    if not code and not recovery:
        return _error(
            "MFA_CODE_REQUIRED",
            "A verified 6-digit authenticator code or recovery code is required.",
            400,
        )
    context = get_security_context()
    connection = get_db_connection()
    row = _fetch_onboarding_row(connection, context.user_id, context.customer_account_id)
    if row is None:
        return _error("NOT_FOUND", "Membership not found.", 404)
    pre = evaluate_onboarding_state(
        primary_email=row["primary_email"],
        primary_phone=row["primary_phone"],
        email_verified_at=row["email_verified_at"],
        phone_verified_at=row["phone_verified_at"],
        mfa_required=False,
        mfa_verified_at=None,
    )
    if not pre["onboarding_complete"]:
        return _error(
            "VERIFICATION_INCOMPLETE",
            (
                "Email, primary mobile number, and both verifications must be "
                "completed before MFA confirmation."
            ),
            409,
        )
    ok, detail = _verify_user_totp_or_recovery(
        connection,
        context.user_id,
        totp_code=code,
        recovery_code=recovery,
        customer_account_id=context.customer_account_id,
    )
    if not ok:
        return _error("MFA_INVALID", detail, 400)
    return jsonify(
        {
            "customer_account_id": str(context.customer_account_id),
            "onboarding_status": "COMPLETE",
            "onboarding_complete": True,
            "portal_access_allowed": True,
            "mfa_method": detail,
        }
    )


# ---------------------------------------------------------------------------
# Self-service verified customer portal (no mandatory invitation required)
# ---------------------------------------------------------------------------


@auth_bp.get("/portal/profile")
@require_authenticated_session
def self_service_portal_profile():
    """Return the verified customer's isolated self-service profile (never financial data)."""
    context = get_security_context()
    connection = get_db_connection()
    row = (
        connection.execute(
            text("SELECT * FROM public.loomstack_auth_get_or_init_portal_profile(:user_id)"),
            {"user_id": context.user_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        state = (
            connection.execute(
                text("SELECT * FROM public.loomstack_auth_get_user_state(:user_id)"),
                {"user_id": context.user_id},
            )
            .mappings()
            .one_or_none()
        )
        if state is None:
            return _error("NOT_FOUND", "User not found.", 404)
        return jsonify(
            {
                "user_id": str(state["user_id"]),
                "full_name": state["full_name"],
                "email": state["email"],
                "phone": state["phone_e164"],
                "email_verified": state["email_verified_at"] is not None,
                "phone_verified": state["phone_verified_at"] is not None,
                "mfa_enabled": bool(state["mfa_enabled"]),
                "account_tier": "UNVERIFIED",
                "is_linked_business_account": False,
                "linked_company_id": None,
                "linked_customer_account_id": None,
            }
        ), 200
    return jsonify(
        {
            "profile_id": str(row["profile_id"]),
            "user_id": str(row["user_id"]),
            "full_name": row["full_name"],
            "email": row["email"],
            "phone": row["phone_e164"],
            "email_verified": row["email_verified_at"] is not None,
            "phone_verified": row["phone_verified_at"] is not None,
            "account_tier": row["account_tier"],
            "onboarding_status": row["onboarding_status"],
            "is_linked_business_account": row["linked_customer_account_id"] is not None,
            "linked_company_id": (
                str(row["linked_company_id"]) if row["linked_company_id"] else None
            ),
            "linked_customer_account_id": (
                str(row["linked_customer_account_id"])
                if row["linked_customer_account_id"]
                else None
            ),
            "linked_at": row["linked_at"].isoformat() if row["linked_at"] else None,
        }
    ), 200


@auth_bp.get("/portal/catalogue")
@require_authenticated_session
def self_service_portal_catalogue():
    """Return published public-safe fabric catalogue items for verified self-service customers.

    Excludes costs, margins, internal notes, and all financial records.
    """
    connection = get_db_connection()
    connection.execute(text("SELECT set_config('loomstack.public_catalogue_read', 'true', true)"))
    slugs = connection.execute(
        text(
            """
            SELECT company_id, slug, business_name, display_prices, display_availability
            FROM public.catalogue_settings
            ORDER BY business_name
            """
        )
    ).mappings().all()

    items: list[dict] = []
    for settings in slugs:
        connection.execute(
            text("SELECT set_config('loomstack.company_id', :cid, true)"),
            {"cid": str(settings["company_id"])},
        )
        products = connection.execute(
            text(
                """
                SELECT catalogue_product_id, design_id, shade_id, description,
                       specifications, search_tags, featured, display_price,
                       display_stock, wholesale_price, published_snapshot, published_at
                FROM public.catalogue_product
                WHERE company_id = :company_id
                  AND status = 'PUBLISHED'
                ORDER BY featured DESC, published_at DESC NULLS LAST
                LIMIT 100
                """
            ),
            {"company_id": settings["company_id"]},
        ).mappings()
        for product in products:
            snapshot = product["published_snapshot"] or {}
            if not isinstance(snapshot, dict):
                snapshot = {}
            specs = product["specifications"] or {}
            safe_specs = (
                {
                    k: v
                    for k, v in specs.items()
                    if str(k).strip().lower()
                    not in {
                        "cost",
                        "cost_price",
                        "purchase_rate",
                        "margin",
                        "profit",
                        "internal_notes",
                    }
                }
                if isinstance(specs, dict)
                else {}
            )
            items.append(
                {
                    "catalogue_product_id": str(product["catalogue_product_id"]),
                    "company_slug": settings["slug"],
                    "company_name": settings["business_name"],
                    "design_id": str(product["design_id"]),
                    "shade_id": str(product["shade_id"]) if product["shade_id"] else None,
                    "design_number": snapshot.get("design_number") or snapshot.get("title") or "",
                    "mill_name": snapshot.get("mill_name") or settings["business_name"],
                    "quality_name": snapshot.get("quality_name") or product["description"] or "",
                    "description": product["description"],
                    "featured": bool(product["featured"]),
                    "specifications": safe_specs,
                    "snapshot": snapshot,
                    "price": (
                        str(product["wholesale_price"])
                        if settings["display_prices"] and product["display_price"]
                        else None
                    ),
                }
            )
    return jsonify(items), 200


@auth_bp.get("/portal/enquiries")
@require_authenticated_session
def self_service_list_enquiries():
    """Return ONLY the authenticated customer's own self-service enquiries."""
    context = get_security_context()
    connection = get_db_connection()
    rows = connection.execute(
        text("SELECT * FROM public.loomstack_portal_list_self_enquiries(:user_id)"),
        {"user_id": context.user_id},
    ).mappings()
    return jsonify(
        [
            {
                "enquiry_id": str(r["enquiry_id"]),
                "company_slug": r["company_slug"],
                "design_id": r["design_id"],
                "design_number": r["design_number"],
                "mill_name": r["mill_name"],
                "quantity": str(r["quantity"]),
                "unit": r["unit"],
                "notes": r["notes"],
                "status": r["status"],
                "source_reference": r["design_number"] or r["design_id"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ]
    ), 200


@auth_bp.post("/portal/enquiries")
@require_authenticated_session
def self_service_submit_enquiry():
    """Submit a fabric enquiry directly without requiring an invitation or business link."""
    payload = request.get_json(silent=True) or {}
    design_id = str(payload.get("design_id", "")).strip()
    unit = str(payload.get("unit", "METRE")).upper().strip()
    try:
        quantity = float(payload.get("quantity", 0))
    except (TypeError, ValueError):
        return _error("VALIDATION_ERROR", "A valid numeric quantity is required.", 400)
    if not design_id or quantity <= 0 or unit not in {"METRE", "TAKA", "ROLL"}:
        return _error(
            "VALIDATION_ERROR",
            "design_id, positive quantity, and unit (METRE/TAKA/ROLL) are required.",
            400,
        )

    context = get_security_context()
    connection = get_db_connection()
    try:
        row = (
            connection.execute(
                text(
                    """
                    SELECT * FROM public.loomstack_portal_submit_self_enquiry(
                      :user_id, :slug, :design_id, :design_number, :mill_name,
                      :quantity, :unit, :notes
                    )
                    """
                ),
                {
                    "user_id": context.user_id,
                    "slug": str(payload.get("company_slug", "")).strip() or None,
                    "design_id": design_id,
                    "design_number": str(payload.get("design_number", "")).strip() or None,
                    "mill_name": str(payload.get("mill_name", "")).strip() or None,
                    "quantity": quantity,
                    "unit": unit,
                    "notes": str(payload.get("notes", "")).strip() or None,
                },
            )
            .mappings()
            .one()
        )
    except DBAPIError as exc:
        return _db_error_response(
            exc,
            default_code="ENQUIRY_FAILED",
            default_message="Verify both email and WhatsApp before submitting enquiries.",
        )

    return jsonify(
        {
            "enquiry_id": str(row["enquiry_id"]),
            "status": row["status"],
            "created_at": row["created_at"].isoformat(),
        }
    ), 201


@auth_bp.post("/admin/link-customer-account")
@require_internal_company(permission=("customers", "write"))
def admin_link_customer_account():
    """Explicit staff-only linking of a verified portal user to an existing customer account.

    NEVER auto-links based on name, email, phone, PAN, or GSTIN. Enforces active
    company scope and records an immutable audit event.
    """
    payload = request.get_json(silent=True) or {}
    try:
        target_user_id = UUID(str(payload.get("user_id", "")).strip())
        customer_account_id = UUID(str(payload.get("customer_account_id", "")).strip())
    except ValueError:
        return _error(
            "VALIDATION_ERROR",
            "Valid user_id and customer_account_id UUIDs are required.",
            400,
        )

    context = get_security_context()
    connection = get_db_connection()
    try:
        row = (
            connection.execute(
                text(
                    """
                    SELECT * FROM public.loomstack_admin_link_customer_profile(
                      :admin_id, :company_id, :target_user_id, :customer_account_id
                    )
                    """
                ),
                {
                    "admin_id": context.user_id,
                    "company_id": context.company_id,
                    "target_user_id": target_user_id,
                    "customer_account_id": customer_account_id,
                },
            )
            .mappings()
            .one()
        )
    except DBAPIError as exc:
        orig = getattr(exc, "orig", None)
        sqlstate = str(getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "")
        if sqlstate == "42501":
            return _error(
                "FORBIDDEN",
                "Customer account does not belong to the active company.",
                403,
            )
        if sqlstate == "P0002":
            return _error("NOT_FOUND", "Target user not found.", 404)
        if sqlstate == "P0001":
            return _error(
                "VERIFICATION_REQUIRED",
                "Target user must be active with verified email and WhatsApp before linking.",
                409,
            )
        return _db_error_response(
            exc,
            default_code="LINK_FAILED",
            default_message="Could not link customer account.",
        )

    return jsonify(
        {
            "membership_id": str(row["membership_id"]),
            "profile_id": str(row["profile_id"]),
            "account_tier": row["account_tier"],
            "linked_at": row["linked_at"].isoformat(),
        }
    ), 200
