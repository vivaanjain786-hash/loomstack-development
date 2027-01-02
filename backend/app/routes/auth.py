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
from sqlalchemy.exc import DBAPIError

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
# Customer self-registration
# ---------------------------------------------------------------------------


@auth_bp.post("/customer/register")
def register_customer():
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
        validate_password_strength(password)
    except ValueError as exc:
        return _error("VALIDATION_ERROR", str(exc), 400)

    engine = _get_engine(current_app)
    try:
        with engine.begin() as connection:
            user = (
                connection.execute(
                    text(
                        """
                        SELECT user_id, email, full_name, phone_e164, status
                        FROM public.loomstack_auth_register_customer(
                          :full_name, :email, :phone, :pw_hash
                        )
                        """
                    ),
                    {
                        "full_name": full_name,
                        "email": email,
                        "phone": phone,
                        "pw_hash": hash_password(password),
                    },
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
            email_otp_info = None
            try:
                email_otp_info = _issue_email_otp(
                    connection,
                    user_id=user["user_id"],
                    email=email,
                    recipient_name=full_name,
                    purpose="EMAIL_VERIFY",
                )
            except DBAPIError:
                email_otp_info = None
    except DBAPIError as exc:
        if "23505" in str(exc) or "already exists" in str(exc).lower():
            return _error("EMAIL_EXISTS", "An account with this email already exists.", 409)
        return _error("REGISTRATION_FAILED", "Could not register account.", 400)

    otp_delivery = email_otp_info["delivery"] if email_otp_info else {}
    return jsonify(
        {
            "session": raw_session,
            "session_id": str(sess["session_id"]),
            "expires_at": sess["expires_at"].isoformat(),
            "principal_type": "customer",
            "onboarding_required": True,
            "verification_challenge_id": (
                email_otp_info["challenge_id"] if email_otp_info else None
            ),
            "verification_expires_at": email_otp_info["expires_at"] if email_otp_info else None,
            "resend_after": email_otp_info["resend_after"] if email_otp_info else None,
            "email_provider_mode": otp_delivery.get("mode", "SANDBOX"),
            "email_delivery_status": otp_delivery.get("status", "NOT_CONFIGURED"),
            "user": {
                "user_id": str(user["user_id"]),
                "email": user["email"],
                "full_name": user["full_name"],
                "phone": user["phone_e164"],
                "email_verified": False,
                "phone_verified": False,
                "mfa_enabled": False,
            },
            "companies": [],
            "message": (
                "Account created. Enter the 6-digit verification code sent to your email."
                if otp_delivery.get("status") == "SENT"
                else (
                    "Account created. Verify your email and mobile number, then claim your "
                    "staff-issued invitation code."
                )
            ),
        }
    ), 201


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
        return _error("SERVICE_UNAVAILABLE", "MFA encryption key is not configured.", 503)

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
