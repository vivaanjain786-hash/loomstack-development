from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any, cast
from uuid import UUID

from flask import Flask, abort, current_app, g, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.security.authentication import parse_authenticated_user
from app.security.signed_context import sign_transaction_context


@dataclass(frozen=True)
class SecurityContext:
    user_id: UUID
    company_id: UUID | None = None
    tenant_id: UUID | None = None
    customer_account_id: UUID | None = None
    principal_type: str = "internal"


def register_security(app: Flask) -> None:
    app.extensions["loomstack_security_enabled"] = True

    @app.before_request
    def require_protected_api_decorator() -> None:
        if not request.path.startswith("/api/v1/"):
            return
        if request.endpoint in {
            "health.live",
            "health.ready",
            "auth.login",
            "auth.register_customer",
            "auth.pending_registration_status",
            "auth.pending_registration_resend",
            "auth.pending_registration_verify",
            "auth.pending_registration_change_contact",
            "auth.pending_registration_complete",
            "auth.activate_account",
            "auth.forgot_password",
            "auth.reset_password",
            "auth.provider_status",
            "integrations.whatsapp_webhook",
            "integrations.gmail_webhook",
            "catalogue.public_home",
            "catalogue.public_products",
            "catalogue.public_product",
            "catalogue.public_categories",
            "catalogue.public_settings",
            "catalogue.public_submit_enquiry",
            "catalogue.public_catalogue_image",
        }:
            return
        if request.endpoint is None:
            return
        view_function = current_app.view_functions[request.endpoint]
        if not getattr(view_function, "_loomstack_security_context", False):
            abort(500, description="API route is missing a security-context decorator.")


def get_db_connection() -> Connection:
    """Return the active protected-request connection, never a new connection."""
    connection = getattr(g, "loomstack_db_connection", None)
    if connection is None or not connection.in_transaction():
        raise RuntimeError("A validated security context is required for database access.")
    return connection


def get_security_context() -> SecurityContext:
    context = getattr(g, "loomstack_security_context", None)
    if context is None:
        raise RuntimeError("A validated security context is required.")
    return context


def _trusted_user_id(principal_type: str) -> UUID:
    authenticator_key = (
        "CUSTOMER_AUTHENTICATOR" if principal_type == "customer" else "INTERNAL_AUTHENTICATOR"
    )
    authenticator = current_app.config.get(authenticator_key)
    if not callable(authenticator):
        authenticator = current_app.config.get("AUTHENTICATE_REQUEST")
    if not callable(authenticator):
        abort(503, description="A trusted request authenticator is not configured.")

    raw_identity = authenticator()
    if raw_identity is None:
        abort(401, description="Authentication is required.")
    try:
        identity = parse_authenticated_user(raw_identity, principal_type=principal_type)
    except ValueError:
        abort(401, description="The authenticated identity is invalid.")
    if identity is None:
        abort(401, description="Authentication is required.")
    return identity.user_id


def _requested_id(name: str) -> UUID:
    values: list[str] = []
    route_args = request.view_args or {}
    if route_args.get(name) is not None:
        values.append(str(route_args[name]))
    if request.args.get(name) is not None:
        values.append(request.args[name])
    payload = request.get_json(silent=True)
    if isinstance(payload, dict) and payload.get(name) is not None:
        values.append(str(payload[name]))
    header_value = request.headers.get(f"X-{name.replace('_', '-').title()}")
    if header_value is not None:
        values.append(header_value)

    if not values:
        abort(400, description=f"A {name} is required.")
    if len(set(values)) != 1:
        abort(400, description=f"Conflicting {name} values were supplied.")
    try:
        return UUID(values[0])
    except (ValueError, TypeError, AttributeError):
        abort(400, description=f"The {name} is invalid.")


def _validate_active_user(connection: Connection, user_id: UUID) -> None:
    status = connection.execute(
        text("SELECT status FROM public.loomstack_auth_get_user_state(:user_id)"),
        {"user_id": user_id},
    ).scalar_one_or_none()
    normalized_status = str(status).upper() if status is not None else "MISSING"
    if normalized_status != "ACTIVE":
        abort(403, description=f"The user account is not active ({normalized_status.lower()}).")


def _validate_company_membership(
    connection: Connection,
    user_id: UUID,
    company_id: UUID,
) -> None:
    authorized = connection.execute(
        text(
            """
            SELECT 1
            FROM public.user_company_access AS access
            JOIN public.company AS company USING (company_id)
            WHERE access.user_id = :user_id
              AND access.company_id = :company_id
              AND access.access_status = 'ACTIVE'
              AND access.revoked_at IS NULL
              AND company.status = 'ACTIVE'
            """
        ),
        {"user_id": user_id, "company_id": company_id},
    ).scalar_one_or_none()
    if authorized is None:
        abort(403, description="The user is not authorized for this company.")


def _validate_tenant_membership(
    connection: Connection,
    user_id: UUID,
    tenant_id: UUID,
    company_id: UUID,
) -> None:
    validator = current_app.config.get("TENANT_MEMBERSHIP_VALIDATOR")
    if not callable(validator):
        return
    if not validator(connection, user_id, tenant_id, company_id):
        abort(403, description="The user is not authorized for this tenant.")


def _validate_customer_membership(
    connection: Connection,
    user_id: UUID,
    customer_account_id: UUID,
) -> tuple[UUID, UUID | None]:
    membership = connection.execute(
        text(
            """
            SELECT account.company_id, NULL::uuid AS tenant_id
            FROM public.customer_portal_membership AS membership
            JOIN public.customer_company_account AS account
              ON account.customer_account_id = membership.customer_account_id
            JOIN public.company AS company
              ON company.company_id = account.company_id
            WHERE membership.user_id = :user_id
              AND membership.customer_account_id = :customer_account_id
              AND membership.status = 'ACTIVE'
              AND membership.revoked_at IS NULL
              AND account.account_status = 'ACTIVE'
              AND account.portal_status = 'ACTIVE'
              AND company.status = 'ACTIVE'
            """
        ),
        {"user_id": user_id, "customer_account_id": customer_account_id},
    ).one_or_none()
    if membership is None:
        abort(403, description="The user is not authorized for this customer account.")
    company_id, tenant_id = membership
    return (
        UUID(str(company_id)),
        UUID(str(tenant_id)) if tenant_id is not None else None,
    )


def _set_transaction_setting(connection: Connection, setting: str, value: str) -> None:
    connection.execute(
        text("SELECT set_config(:setting, :value, true)"),
        {"setting": setting, "value": value},
    )


def _has_permission(
    connection: Connection,
    user_id: UUID,
    company_id: UUID,
    module_code: str,
    action_code: str,
) -> bool:
    owner_role_codes = current_app.config.get("OWNER_ROLE_CODES", ())
    return (
        connection.execute(
            text(
                """
                SELECT 1
                FROM public.user_role AS user_role
                JOIN public.role_permission AS role_permission
                  ON role_permission.role_id = user_role.role_id
                JOIN public.role AS role
                  ON role.role_id = user_role.role_id
                JOIN public.permission AS permission
                  ON permission.permission_id = role_permission.permission_id
                WHERE user_role.user_id = :user_id
                  AND (user_role.company_id IS NULL OR user_role.company_id = :company_id)
                  AND user_role.revoked_at IS NULL
                  AND permission.module_code = :module_code
                  AND permission.action_code = :action_code
                  AND (
                    permission.is_owner_only = FALSE
                    OR role.role_code = ANY(:owner_role_codes)
                  )
                LIMIT 1
                """
            ),
            {
                "user_id": user_id,
                "company_id": company_id,
                "module_code": module_code,
                "action_code": action_code,
                "owner_role_codes": list(owner_role_codes),
            },
        ).scalar_one_or_none()
        is not None
    )


def _enforce_customer_onboarding_complete(
    connection: Connection,
    user_id: UUID,
    customer_account_id: UUID,
) -> None:
    row = (
        connection.execute(
            text(
                """
                SELECT
                  onboarding_status,
                  mfa_required,
                  mfa_verified_at,
                  email_verified_at,
                  phone_verified_at,
                  primary_email,
                  primary_phone
                FROM public.loomstack_auth_get_customer_onboarding_row(
                  :user_id, :customer_account_id
                )
                """
            ),
            {"user_id": user_id, "customer_account_id": customer_account_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        abort(403, description="Customer portal membership is inactive or missing.")
    if (
        row["onboarding_status"] != "COMPLETE"
        or not row["primary_email"]
        or not row["primary_phone"]
        or row["email_verified_at"] is None
        or row["phone_verified_at"] is None
        or (bool(row["mfa_required"]) and row["mfa_verified_at"] is None)
    ):
        abort(
            403,
            description=(
                "Customer portal onboarding incomplete: valid email, primary mobile number, "
                "verification, and MFA are required before portal access."
            ),
        )


def _run_in_context[ViewFunction: Callable[..., Any]](
    view_function: ViewFunction,
    *,
    principal_type: str,
    permission: tuple[str, str] | None = None,
    allow_incomplete_onboarding: bool = False,
) -> ViewFunction:
    @wraps(view_function)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user_id = _trusted_user_id(principal_type)
        engine = current_app.extensions["loomstack_engine"]
        if engine is None:
            engine = current_app.extensions["loomstack_engine_factory"]()
            current_app.extensions["loomstack_engine"] = engine

        connection = engine.connect()
        transaction = None
        try:
            transaction = connection.begin()
            _set_transaction_setting(connection, "loomstack.user_id", str(user_id))
            _validate_active_user(connection, user_id)
            if principal_type == "customer":
                customer_account_id = _requested_id("customer_account_id")
                _set_transaction_setting(
                    connection,
                    "loomstack.customer_account_id",
                    str(customer_account_id),
                )
                _set_transaction_setting(
                    connection,
                    "loomstack.principal_type",
                    principal_type,
                )
                company_id, tenant_id = _validate_customer_membership(
                    connection, user_id, customer_account_id
                )
                if tenant_id is not None:
                    _set_transaction_setting(
                        connection,
                        "loomstack.tenant_id",
                        str(tenant_id),
                    )
                _set_transaction_setting(connection, "loomstack.company_id", str(company_id))
                if tenant_id is not None:
                    _validate_tenant_membership(connection, user_id, tenant_id, company_id)
            else:
                tenant_id = _requested_id("tenant_id")
                company_id = _requested_id("company_id")
                _set_transaction_setting(connection, "loomstack.customer_account_id", "")
                _set_transaction_setting(connection, "loomstack.tenant_id", str(tenant_id))
                _set_transaction_setting(connection, "loomstack.company_id", str(company_id))
                _set_transaction_setting(
                    connection,
                    "loomstack.principal_type",
                    principal_type,
                )
                _validate_company_membership(connection, user_id, company_id)
                _validate_tenant_membership(connection, user_id, tenant_id, company_id)
                customer_account_id = None
            context = SecurityContext(
                user_id=user_id,
                company_id=company_id,
                tenant_id=tenant_id,
                customer_account_id=customer_account_id,
                principal_type=principal_type,
            )
            signing_key = current_app.config.get("DATABASE_CONTEXT_SIGNING_KEY", "")
            if signing_key:
                try:
                    backend_pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
                    signed_context = sign_transaction_context(
                        signing_key,
                        user_id=str(context.user_id),
                        tenant_id=str(context.tenant_id) if context.tenant_id else None,
                        company_id=str(context.company_id),
                        customer_account_id=(
                            str(context.customer_account_id)
                            if context.customer_account_id
                            else None
                        ),
                        principal_type=context.principal_type,
                        backend_pid=backend_pid,
                    )
                except ValueError:
                    abort(503, description="Database transaction context signing is misconfigured.")
                _set_transaction_setting(
                    connection,
                    "loomstack.context_payload",
                    signed_context.payload,
                )
                _set_transaction_setting(
                    connection,
                    "loomstack.context_signature",
                    signed_context.signature,
                )
            g.loomstack_db_connection = connection
            g.loomstack_security_context = context

            if permission is not None and not _has_permission(
                connection, user_id, company_id, *permission
            ):
                abort(403, description="The user lacks the required permission.")

            if (
                principal_type == "customer"
                and not allow_incomplete_onboarding
                and current_app.config.get("ENFORCE_CUSTOMER_ONBOARDING", True)
            ):
                _enforce_customer_onboarding_complete(
                    connection, user_id, cast(UUID, customer_account_id)
                )

            response = current_app.make_response(view_function(*args, **kwargs))
            if response.is_streamed:
                abort(500, description="Protected API routes cannot return streamed responses.")
            if response.status_code < 400:
                transaction.commit()
            else:
                transaction.rollback()
            return response
        except Exception:
            if transaction is not None and transaction.is_active:
                transaction.rollback()
            raise
        finally:
            g.pop("loomstack_security_context", None)
            g.pop("loomstack_db_connection", None)
            connection.close()

    wrapped._loomstack_security_context = True
    return cast(ViewFunction, wrapped)


def require_internal_company[ViewFunction: Callable[..., Any]](
    view_function: ViewFunction | None = None,
    *,
    permission: tuple[str, str] | None = None,
) -> ViewFunction | Callable[[ViewFunction], ViewFunction]:
    def decorate(function: ViewFunction) -> ViewFunction:
        return _run_in_context(function, principal_type="internal", permission=permission)

    if view_function is None:
        return decorate
    return decorate(view_function)


def require_customer_portal[ViewFunction: Callable[..., Any]](
    view_function: ViewFunction | None = None,
    *,
    allow_incomplete_onboarding: bool = False,
) -> ViewFunction | Callable[[ViewFunction], ViewFunction]:
    def decorate(function: ViewFunction) -> ViewFunction:
        return _run_in_context(
            function,
            principal_type="customer",
            allow_incomplete_onboarding=allow_incomplete_onboarding,
        )

    if view_function is None:
        return decorate
    return decorate(view_function)


def _trusted_any_user_id() -> tuple[UUID, str]:
    custom = current_app.config.get("AUTHENTICATE_REQUEST")
    if callable(custom):
        raw = custom()
        if raw is None:
            abort(401, description="Authentication is required.")
        try:
            identity = parse_authenticated_user(raw, principal_type="internal")
        except ValueError:
            abort(401, description="The authenticated identity is invalid.")
        if identity is None:
            abort(401, description="Authentication is required.")
        hint = str(request.headers.get("X-Principal-Type", "internal")).lower()
        return identity.user_id, hint if hint in {"internal", "customer"} else "internal"

    for ptype, key in (
        ("internal", "INTERNAL_AUTHENTICATOR"),
        ("customer", "CUSTOMER_AUTHENTICATOR"),
    ):
        authenticator = current_app.config.get(key)
        if not callable(authenticator):
            continue
        raw = authenticator()
        if raw is not None:
            try:
                identity = parse_authenticated_user(raw, principal_type=ptype)
            except ValueError:
                abort(401, description="The authenticated identity is invalid.")
            if identity is not None:
                return identity.user_id, ptype
    abort(401, description="Authentication is required.")


def require_authenticated_session[ViewFunction: Callable[..., Any]](
    view_function: ViewFunction | None = None,
    *,
    principal_type: str | None = None,
) -> ViewFunction | Callable[[ViewFunction], ViewFunction]:
    """Authenticate an active session without requiring a selected company/account."""

    def decorate(function: ViewFunction) -> ViewFunction:
        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if principal_type is None:
                user_id, resolved_principal = _trusted_any_user_id()
            else:
                user_id = _trusted_user_id(principal_type)
                resolved_principal = principal_type

            engine = current_app.extensions["loomstack_engine"]
            if engine is None:
                engine = current_app.extensions["loomstack_engine_factory"]()
                current_app.extensions["loomstack_engine"] = engine

            connection = engine.connect()
            transaction = None
            try:
                transaction = connection.begin()
                _set_transaction_setting(connection, "loomstack.user_id", str(user_id))
                _set_transaction_setting(
                    connection, "loomstack.principal_type", resolved_principal
                )
                _validate_active_user(connection, user_id)
                g.loomstack_db_connection = connection
                g.loomstack_security_context = SecurityContext(
                    user_id=user_id,
                    company_id=None,
                    tenant_id=None,
                    customer_account_id=None,
                    principal_type=resolved_principal,
                )
                response = current_app.make_response(function(*args, **kwargs))
                if response.is_streamed:
                    abort(500, description="Protected API routes cannot return streamed responses.")
                if response.status_code < 400:
                    transaction.commit()
                else:
                    transaction.rollback()
                return response
            except Exception:
                if transaction is not None and transaction.is_active:
                    transaction.rollback()
                raise
            finally:
                g.pop("loomstack_security_context", None)
                g.pop("loomstack_db_connection", None)
                connection.close()

        wrapped._loomstack_security_context = True
        return cast(ViewFunction, wrapped)

    if view_function is None:
        return decorate
    return decorate(view_function)


def require_customer_onboarding[ViewFunction: Callable[..., Any]](
    view_function: ViewFunction,
) -> ViewFunction:
    """Authenticate a pre-membership customer session with signed onboarding context.

    Does NOT require an existing customer_portal_membership or customer_account_id,
    allowing verified customers to claim a staff-issued invitation safely.
    """

    @wraps(view_function)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user_id = _trusted_user_id("customer")
        engine = current_app.extensions["loomstack_engine"]
        if engine is None:
            engine = current_app.extensions["loomstack_engine_factory"]()
            current_app.extensions["loomstack_engine"] = engine

        connection = engine.connect()
        transaction = None
        try:
            transaction = connection.begin()
            _set_transaction_setting(connection, "loomstack.user_id", str(user_id))
            _set_transaction_setting(connection, "loomstack.tenant_id", "")
            _set_transaction_setting(connection, "loomstack.company_id", "")
            _set_transaction_setting(connection, "loomstack.customer_account_id", "")
            _set_transaction_setting(
                connection, "loomstack.principal_type", "customer_onboarding"
            )
            _validate_active_user(connection, user_id)

            signing_key = current_app.config.get("DATABASE_CONTEXT_SIGNING_KEY", "")
            if signing_key:
                try:
                    backend_pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
                    signed_context = sign_transaction_context(
                        signing_key,
                        user_id=str(user_id),
                        tenant_id=None,
                        company_id="",
                        customer_account_id=None,
                        principal_type="customer_onboarding",
                        backend_pid=backend_pid,
                    )
                except ValueError:
                    abort(503, description="Database transaction context signing is misconfigured.")
                _set_transaction_setting(
                    connection, "loomstack.context_payload", signed_context.payload
                )
                _set_transaction_setting(
                    connection, "loomstack.context_signature", signed_context.signature
                )

            g.loomstack_db_connection = connection
            g.loomstack_security_context = SecurityContext(
                user_id=user_id,
                company_id=None,
                tenant_id=None,
                customer_account_id=None,
                principal_type="customer_onboarding",
            )
            response = current_app.make_response(view_function(*args, **kwargs))
            if response.is_streamed:
                abort(500, description="Protected API routes cannot return streamed responses.")
            if response.status_code < 400:
                transaction.commit()
            else:
                transaction.rollback()
            return response
        except Exception:
            if transaction is not None and transaction.is_active:
                transaction.rollback()
            raise
        finally:
            g.pop("loomstack_security_context", None)
            g.pop("loomstack_db_connection", None)
            connection.close()

    wrapped._loomstack_security_context = True
    return cast(ViewFunction, wrapped)


def require_super_administrator[ViewFunction: Callable[..., Any]](
    role_code: str,
) -> Callable[[ViewFunction], ViewFunction]:
    def decorate(view_function: ViewFunction) -> ViewFunction:
        @wraps(view_function)
        @require_internal_company
        def check_super_administrator(*args: Any, **kwargs: Any) -> Any:
            context = get_security_context()
            has_role = (
                get_db_connection()
                .execute(
                    text(
                        """
                    SELECT 1
                    FROM public.user_role AS user_role
                    JOIN public.role AS role USING (role_id)
                    WHERE user_role.user_id = :user_id
                      AND (user_role.company_id IS NULL
                           OR user_role.company_id = :company_id)
                      AND user_role.revoked_at IS NULL
                      AND role.role_code = :role_code
                    LIMIT 1
                    """
                    ),
                    {
                        "user_id": context.user_id,
                        "company_id": context.company_id,
                        "role_code": role_code,
                    },
                )
                .scalar_one_or_none()
            )
            if has_role is None:
                abort(403, description="Super administrator access is required.")
            return view_function(*args, **kwargs)

        return check_super_administrator

    return decorate
