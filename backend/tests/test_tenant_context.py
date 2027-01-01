from uuid import UUID

import pytest
from flask import abort

from app import create_app
from app.extensions import _validate_runtime_role, get_engine
from app.security.signed_context import verify_transaction_context
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_customer_portal,
    require_internal_company,
)

USER_ID = "b400a936-9b67-4461-a16a-f60c6384f916"
TENANT_ID = "99a09a3e-5678-4ed8-8042-2353c04a195f"
COMPANY_ID = "b1717898-6863-469e-99ae-f4f1c91111a4"
OTHER_TENANT_ID = "c57d48bb-4cc4-45be-8040-0645f8fe88dc"
OTHER_COMPANY_ID = "dcf19de3-4c27-46d4-b7bd-a48ba9cfa535"
ACCOUNT_ID = "98ee7832-4c33-4d24-8ff5-8dad0717d652"
OTHER_ACCOUNT_ID = "fa1ab124-ae7e-438c-9411-60356ded3c1b"


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def mappings(self):
        return self

    def scalar_one(self):
        return self.value

    def one_or_none(self):
        return self.value


class FakeTransaction:
    def __init__(self, connection):
        self.connection = connection
        self.is_active = True

    def commit(self):
        self.connection.committed = True
        self.connection.local_context.clear()
        self.is_active = False

    def rollback(self):
        self.connection.rolled_back = True
        self.connection.local_context.clear()
        self.is_active = False


class FakeConnection:
    def __init__(self):
        self.user_status = "ACTIVE"
        self.company_authorized = True
        self.permission_authorized = False
        self.company_access_revoked = False
        self.authorized_company_id = UUID(COMPANY_ID)
        self.authorized_tenant_id = UUID(TENANT_ID)
        self.customer_company_id = UUID(COMPANY_ID)
        self.customer_tenant_id = UUID(TENANT_ID)
        self.customer_account_id = UUID(ACCOUNT_ID)
        self.customer_membership_revoked = False
        self.statements = []
        self.local_context = {}
        self.user_context_at_validation = None
        self.company_context_at_validation = None
        self.customer_context_at_validation = None
        self.tenant_context_at_validation = None
        self.committed = False
        self.rolled_back = False
        self.closed = False
        self.transaction = None
        self.begin_error = None

    def begin(self):
        if self.begin_error is not None:
            raise self.begin_error
        self.transaction = FakeTransaction(self)
        return self.transaction

    def in_transaction(self):
        return self.transaction is not None and self.transaction.is_active

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params))
        if "SELECT pg_backend_pid()" in sql:
            return FakeResult(4242)
        if "SELECT status FROM public.app_user" in sql or "loomstack_auth_get_user_state" in sql:
            self.user_context_at_validation = self.local_context.copy()
            return FakeResult(self.user_status)
        if "FROM public.user_company_access AS access" in sql:
            self.company_context_at_validation = self.local_context.copy()
            authorized = (
                self.company_authorized
                and not self.company_access_revoked
                and params["company_id"] == self.authorized_company_id
            )
            return FakeResult(1 if authorized else None)
        if "FROM public.user_role AS user_role" in sql:
            return FakeResult(1 if self.permission_authorized else None)
        if "loomstack_auth_get_customer_onboarding_row" in sql:
            return FakeResult(
                {
                    "onboarding_status": "COMPLETE",
                    "mfa_required": True,
                    "mfa_verified_at": "2027-01-01T00:00:00+00:00",
                    "email_verified_at": "2027-01-01T00:00:00+00:00",
                    "phone_verified_at": "2027-01-01T00:00:00+00:00",
                    "primary_email": "buyer@textilehouse.in",
                    "primary_phone": "+919820123456",
                }
            )
        if "FROM public.customer_portal_membership AS membership" in sql:
            if "onboarding_status" in sql:
                return FakeResult(
                    {
                        "onboarding_status": "COMPLETE",
                        "mfa_required": True,
                        "mfa_verified_at": "2027-01-01T00:00:00+00:00",
                        "email_verified_at": "2027-01-01T00:00:00+00:00",
                        "phone_verified_at": "2027-01-01T00:00:00+00:00",
                        "primary_email": "buyer@textilehouse.in",
                        "primary_phone": "+919820123456",
                    }
                )
            self.customer_context_at_validation = self.local_context.copy()
            if (
                params["customer_account_id"] == self.customer_account_id
                and not self.customer_membership_revoked
                and self.customer_company_id is not None
            ):
                return FakeResult((self.customer_company_id, self.customer_tenant_id))
            return FakeResult(None)
        if "set_config(" in sql:
            self.local_context[params["setting"]] = params["value"]
            return FakeResult(None)
        return FakeResult(None)

    def close(self):
        self.closed = True


class FakeEngine:
    def __init__(self, connection):
        self.connection = connection
        self.connect_calls = 0

    def connect(self):
        self.connect_calls += 1
        return self.connection


def build_app(*, identity=USER_ID, tenant_valid=True):
    connection = FakeConnection()
    engine = FakeEngine(connection)
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "",
            "AUTHENTICATE_REQUEST": lambda: identity,
            "TENANT_MEMBERSHIP_VALIDATOR": lambda conn, _user_id, tenant_id, company_id: (
                setattr(conn, "tenant_context_at_validation", conn.local_context.copy())
                or (
                    tenant_valid
                    and tenant_id == conn.authorized_tenant_id
                    and company_id == conn.authorized_company_id
                )
            ),
        }
    )
    app.extensions["loomstack_engine"] = engine
    return app, engine, connection


def assert_context_settings(app, context_settings, expected):
    assert {name: context_settings.get(name) for name in expected} == expected
    signing_key = app.config.get("DATABASE_CONTEXT_SIGNING_KEY", "")
    if not signing_key:
        assert set(context_settings) == set(expected)
        return

    assert set(context_settings) == {
        *expected,
        "loomstack.context_payload",
        "loomstack.context_signature",
    }
    signed_settings = {
        name: value
        for name, value in context_settings.items()
        if not name.startswith("loomstack.context_")
    }
    assert verify_transaction_context(
        signing_key,
        payload=context_settings["loomstack.context_payload"],
        signature=context_settings["loomstack.context_signature"],
        backend_pid=4242,
        settings=signed_settings,
    )


def test_unauthenticated_request_is_rejected_before_database_access():
    app, engine, _connection = build_app(identity=None)

    @app.get("/internal")
    @require_internal_company
    def protected():
        return {"ok": True}

    response = app.test_client().get(f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert response.status_code == 401
    assert engine.connect_calls == 0


def test_missing_authenticator_fails_closed():
    app, engine, _connection = build_app()
    app.config.pop("AUTHENTICATE_REQUEST")

    @app.get("/internal")
    @require_internal_company
    def protected():
        return {"ok": True}

    response = app.test_client().get(f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert response.status_code == 503
    assert engine.connect_calls == 0


def test_invalid_identity_is_rejected():
    app, engine, _connection = build_app(identity="not-a-uuid")

    @app.get("/internal")
    @require_internal_company
    def protected():
        return {"ok": True}

    response = app.test_client().get(f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert response.status_code == 401
    assert engine.connect_calls == 0


def test_internal_and_customer_authenticators_are_separated():
    app, engine, _connection = build_app()
    app.config["INTERNAL_AUTHENTICATOR"] = lambda: USER_ID
    app.config["CUSTOMER_AUTHENTICATOR"] = lambda: None

    @app.get("/internal")
    @require_internal_company
    def internal():
        return {"ok": True}

    @app.get("/portal")
    @require_customer_portal
    def portal():
        return {"ok": True}

    internal_response = app.test_client().get(
        f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}"
    )
    portal_response = app.test_client().get(f"/portal?customer_account_id={ACCOUNT_ID}")

    assert internal_response.status_code == 200
    assert portal_response.status_code == 401
    assert engine.connect_calls == 1


@pytest.mark.parametrize(
    "status",
    ["INVITED", "SUSPENDED", "REVOKED", "DEACTIVATED", "INACTIVE", "MISSING"],
)
def test_non_active_user_is_rejected(status):
    app, _engine, connection = build_app()
    connection.user_status = status

    @app.get("/internal")
    @require_internal_company
    def protected():
        return {"ok": True}

    response = app.test_client().get(f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert response.status_code == 403
    assert connection.local_context == {}
    assert connection.user_context_at_validation == {"loomstack.user_id": USER_ID}
    assert not connection.company_context_at_validation


def test_revoked_company_access_and_invalid_tenant_are_rejected():
    app, _engine, connection = build_app()
    connection.company_access_revoked = True

    @app.get("/company")
    @require_internal_company
    def company_route():
        return {"ok": True}

    client = app.test_client()
    revoked_response = client.get(f"/company?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")
    assert revoked_response.status_code == 403
    assert connection.local_context == {}
    assert connection.user_context_at_validation == {"loomstack.user_id": USER_ID}
    assert connection.company_context_at_validation == {
        "loomstack.user_id": USER_ID,
        "loomstack.customer_account_id": "",
        "loomstack.tenant_id": TENANT_ID,
        "loomstack.company_id": COMPANY_ID,
        "loomstack.principal_type": "internal",
    }
    company_query = next(
        sql
        for sql, _params in connection.statements
        if "FROM public.user_company_access AS access" in sql
    )
    assert "access.revoked_at IS NULL" in company_query

    app, _engine, connection = build_app(tenant_valid=False)

    @app.get("/tenant")
    @require_internal_company
    def tenant_route():
        return {"ok": True}

    tenant_response = app.test_client().get(
        f"/tenant?tenant_id={TENANT_ID}&company_id={COMPANY_ID}"
    )
    assert tenant_response.status_code == 403
    assert connection.local_context == {}
    assert connection.tenant_context_at_validation == {
        "loomstack.user_id": USER_ID,
        "loomstack.customer_account_id": "",
        "loomstack.tenant_id": TENANT_ID,
        "loomstack.company_id": COMPANY_ID,
        "loomstack.principal_type": "internal",
    }


def test_context_is_transaction_local_and_uses_the_protected_connection():
    app, engine, connection = build_app()

    @app.get("/internal")
    @require_internal_company
    def protected():
        context = get_security_context()
        return {
            "user_id": str(context.user_id),
            "same_connection": get_db_connection() is connection,
        }

    response = app.test_client().get(
        f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}",
        headers={"X-User-Id": OTHER_ACCOUNT_ID},
    )

    assert response.status_code == 200
    assert response.get_json() == {"user_id": USER_ID, "same_connection": True}
    assert engine.connect_calls == 1
    assert connection.committed
    assert connection.local_context == {}
    assert connection.user_context_at_validation == {"loomstack.user_id": USER_ID}
    assert connection.company_context_at_validation == {
        "loomstack.user_id": USER_ID,
        "loomstack.customer_account_id": "",
        "loomstack.tenant_id": TENANT_ID,
        "loomstack.company_id": COMPANY_ID,
        "loomstack.principal_type": "internal",
    }
    assert connection.tenant_context_at_validation == connection.company_context_at_validation
    context_settings = {
        params["setting"]: params["value"]
        for sql, params in connection.statements
        if "set_config(" in sql
    }
    assert_context_settings(
        app,
        context_settings,
        {
            "loomstack.user_id": USER_ID,
            "loomstack.tenant_id": TENANT_ID,
            "loomstack.company_id": COMPANY_ID,
            "loomstack.customer_account_id": "",
            "loomstack.principal_type": "internal",
        },
    )
    assert all("true)" in sql for sql, _params in connection.statements if "set_config(" in sql)
    assert connection.closed


def test_failed_response_rolls_back_context():
    app, _engine, connection = build_app()

    @app.get("/failure")
    @require_internal_company
    def failed():
        abort(403)

    response = app.test_client().get(f"/failure?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert response.status_code == 403
    assert connection.rolled_back
    assert connection.local_context == {}
    assert connection.closed


def test_connection_closes_if_transaction_begin_fails():
    app, _engine, connection = build_app()
    connection.begin_error = RuntimeError("begin failed")

    @app.get("/internal")
    @require_internal_company
    def protected():
        return {"ok": True}

    with pytest.raises(RuntimeError, match="begin failed"):
        app.test_client().get(f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert connection.closed


def test_customer_portal_validates_own_account_without_internal_membership():
    app, _engine, connection = build_app()

    @app.get("/portal")
    @require_customer_portal
    def portal():
        context = get_security_context()
        return {
            "account_id": str(context.customer_account_id),
            "tenant_id": str(context.tenant_id),
            "principal_type": context.principal_type,
            "same_connection": get_db_connection() is connection,
        }

    response = app.test_client().get(f"/portal?customer_account_id={ACCOUNT_ID}")

    assert response.status_code == 200
    assert response.get_json() == {
        "account_id": ACCOUNT_ID,
        "tenant_id": TENANT_ID,
        "principal_type": "customer",
        "same_connection": True,
    }
    assert connection.customer_context_at_validation == {
        "loomstack.user_id": USER_ID,
        "loomstack.customer_account_id": ACCOUNT_ID,
        "loomstack.principal_type": "customer",
    }
    assert connection.tenant_context_at_validation == {
        "loomstack.user_id": USER_ID,
        "loomstack.customer_account_id": ACCOUNT_ID,
        "loomstack.principal_type": "customer",
        "loomstack.tenant_id": TENANT_ID,
        "loomstack.company_id": COMPANY_ID,
    }
    context_settings = {
        params["setting"]: params["value"]
        for sql, params in connection.statements
        if "set_config(" in sql
    }
    assert_context_settings(
        app,
        context_settings,
        {
            "loomstack.user_id": USER_ID,
            "loomstack.tenant_id": TENANT_ID,
            "loomstack.company_id": COMPANY_ID,
            "loomstack.customer_account_id": ACCOUNT_ID,
            "loomstack.principal_type": "customer",
        },
    )
    assert not any(
        "FROM public.user_company_access AS access" in sql for sql, _params in connection.statements
    )

    response = app.test_client().get(f"/portal?customer_account_id={OTHER_ACCOUNT_ID}")
    assert response.status_code == 403


def test_customer_portal_rejects_an_account_without_membership():
    app, _engine, connection = build_app()
    connection.customer_company_id = None

    @app.get("/portal")
    @require_customer_portal
    def portal():
        return {"ok": True}

    response = app.test_client().get(f"/portal?customer_account_id={ACCOUNT_ID}")

    assert response.status_code == 403
    assert connection.local_context == {}
    assert connection.customer_context_at_validation == {
        "loomstack.user_id": USER_ID,
        "loomstack.customer_account_id": ACCOUNT_ID,
        "loomstack.principal_type": "customer",
    }

    response = app.test_client().get(f"/portal?customer_account_id={OTHER_ACCOUNT_ID}")
    assert response.status_code == 403


def test_customer_portal_rejects_account_without_tenant_membership():
    app, _engine, connection = build_app()
    connection.customer_tenant_id = UUID(OTHER_TENANT_ID)

    @app.get("/portal")
    @require_customer_portal
    def portal():
        return {"ok": True}

    response = app.test_client().get(f"/portal?customer_account_id={ACCOUNT_ID}")

    assert response.status_code == 403
    assert connection.local_context == {}
    assert connection.tenant_context_at_validation["loomstack.tenant_id"] == OTHER_TENANT_ID
    assert connection.closed


@pytest.mark.parametrize(
    ("tenant_id", "company_id"),
    [(TENANT_ID, OTHER_COMPANY_ID), (OTHER_TENANT_ID, COMPANY_ID)],
)
def test_internal_membership_rejects_cross_company_or_tenant_context(tenant_id, company_id):
    app, _engine, connection = build_app()

    @app.get("/company")
    @require_internal_company
    def company_route():
        return {"ok": True}

    response = app.test_client().get(f"/company?tenant_id={tenant_id}&company_id={company_id}")

    assert response.status_code == 403
    assert connection.local_context == {}
    assert connection.closed


def test_customer_portal_rejects_revoked_membership():
    app, _engine, connection = build_app()
    connection.customer_membership_revoked = True

    @app.get("/portal")
    @require_customer_portal
    def portal():
        return {"ok": True}

    response = app.test_client().get(f"/portal?customer_account_id={ACCOUNT_ID}")

    assert response.status_code == 403
    assert connection.local_context == {}
    assert connection.closed
    membership_query = next(
        sql
        for sql, _params in connection.statements
        if "FROM public.customer_portal_membership AS membership" in sql
    )
    assert "membership.revoked_at IS NULL" in membership_query


def test_internal_request_cannot_select_customer_context_or_principal():
    app, _engine, connection = build_app()

    @app.get("/internal")
    @require_internal_company
    def protected():
        return {"ok": True}

    response = app.test_client().get(
        f"/internal?tenant_id={TENANT_ID}&company_id={COMPANY_ID}"
        f"&customer_account_id={ACCOUNT_ID}&principal_type=customer"
    )

    assert response.status_code == 200
    settings = {
        params["setting"]: params["value"]
        for sql, params in connection.statements
        if "set_config(" in sql
    }
    assert settings["loomstack.customer_account_id"] == ""
    assert settings["loomstack.tenant_id"] == TENANT_ID
    assert settings["loomstack.principal_type"] == "internal"


def test_role_permission_is_required_for_protected_permission():
    app, _engine, connection = build_app()
    connection.permission_authorized = True

    @app.get("/permission")
    @require_internal_company(permission=("sales", "approve"))
    def permitted():
        return {"ok": True}

    response = app.test_client().get(f"/permission?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert response.status_code == 200
    assert connection.committed


def test_missing_role_permission_is_denied():
    app, _engine, connection = build_app()
    connection.permission_authorized = False

    @app.get("/permission")
    @require_internal_company(permission=("sales", "approve"))
    def denied():
        return {"ok": True}

    response = app.test_client().get(f"/permission?tenant_id={TENANT_ID}&company_id={COMPANY_ID}")

    assert response.status_code == 403
    assert connection.rolled_back
    assert connection.local_context == {}


def test_unprotected_api_route_is_rejected():
    app, engine, _connection = build_app()

    @app.get("/api/v1/unprotected")
    def unprotected():
        return {"ok": True}

    response = app.test_client().get("/api/v1/unprotected")

    assert response.status_code == 500
    assert engine.connect_calls == 0


@pytest.mark.parametrize(
    ("username", "runtime_role"),
    [("neondb_owner", "loomstack_app"), ("loomstack_app", "neondb_owner")],
)
def test_database_owner_role_is_rejected_without_exposing_credentials(app, username, runtime_role):
    app.config["DATABASE_URL"] = f"postgresql+psycopg://{username}:secret@localhost/loomstack"
    app.config["DATABASE_RUNTIME_ROLE"] = runtime_role

    with pytest.raises(RuntimeError) as error:
        get_engine(app)

    assert "secret" not in str(error.value)


def test_unapproved_database_role_is_rejected(app):
    app.config["DATABASE_URL"] = "postgresql+psycopg://other_role:secret@localhost/loomstack"

    with pytest.raises(RuntimeError, match="configured restricted runtime role"):
        get_engine(app)


@pytest.mark.parametrize(
    ("name", "can_login", "is_superuser", "bypasses_rls"),
    [
        ("other_role", True, False, False),
        ("loomstack_app", False, False, False),
        ("loomstack_app", True, True, False),
        ("loomstack_app", True, False, True),
    ],
)
def test_unrestricted_database_roles_are_rejected(name, can_login, is_superuser, bypasses_rls):
    with pytest.raises(RuntimeError, match="approved restricted runtime role"):
        _validate_runtime_role(
            name=name,
            can_login=can_login,
            is_superuser=is_superuser,
            bypasses_rls=bypasses_rls,
            expected_role="loomstack_app",
        )


def test_restricted_runtime_role_is_accepted_by_role_check():
    _validate_runtime_role(
        name="loomstack_app",
        can_login=True,
        is_superuser=False,
        bypasses_rls=False,
        expected_role="loomstack_app",
    )


def test_engine_initialization_is_thread_safe(app):
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    app.config["DATABASE_URL"] = "postgresql+psycopg://loomstack_app:secret@localhost/loomstack"
    engine = object()

    with (
        patch("app.extensions.create_engine", return_value=engine) as create_engine,
        patch("app.extensions.event.listen"),
        ThreadPoolExecutor(max_workers=12) as executor,
    ):
        engines = list(executor.map(lambda _index: get_engine(app), range(48)))

    assert create_engine.call_count == 1
    assert create_engine.call_args.args[0].drivername == "postgresql+psycopg"
    assert all(item is engine for item in engines)


def test_engine_connect_hook_checks_the_live_runtime_role(app):
    from unittest.mock import patch

    app.config["DATABASE_URL"] = "postgresql+psycopg://loomstack_app:secret@localhost/loomstack"
    with (
        patch("app.extensions.create_engine", return_value=object()),
        patch("app.extensions.event.listen") as listen,
    ):
        get_engine(app)

    connect_hook = listen.call_args.args[2]
    dbapi_connection = FakeDBAPIConnection(("loomstack_app", True, False, False))
    connect_hook(dbapi_connection, object())
    assert "pg_roles" in dbapi_connection.cursor_instance.statement

    dbapi_connection = FakeDBAPIConnection(("loomstack_app", True, False, True))
    with pytest.raises(RuntimeError, match="approved restricted runtime role"):
        connect_hook(dbapi_connection, object())


def test_database_access_helper_requires_active_context(app):
    with app.app_context(), pytest.raises(RuntimeError, match="validated security context"):
        get_db_connection()


class FakeDBAPICursor:
    def __init__(self, role):
        self.role = role
        self.statement = None

    def execute(self, statement):
        self.statement = statement

    def fetchone(self):
        return self.role

    def close(self):
        pass


class FakeDBAPIConnection:
    def __init__(self, role):
        self.cursor_instance = FakeDBAPICursor(role)

    def cursor(self):
        return self.cursor_instance
