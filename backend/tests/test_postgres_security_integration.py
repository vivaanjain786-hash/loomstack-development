import os
from pathlib import Path
from uuid import UUID

import pytest
from dotenv import load_dotenv
from sqlalchemy import text

from app import create_app
from app.extensions import get_engine
from app.security.signed_context import sign_transaction_context
from migrations.target_guard import assert_validation_target

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
VALIDATION_DATABASE_URL = (
    os.getenv("LOOMSTACK_VALIDATION_DATABASE_URL", "").strip()
    or os.getenv("DATABASE_URL", "").strip()
)
RUN_POSTGRES_INTEGRATION = (
    os.getenv("LOOMSTACK_RUN_POSTGRES_INTEGRATION") == "1" and bool(VALIDATION_DATABASE_URL)
)
RLS_FIXTURE_FIELDS = (
    "user_id",
    "tenant_id",
    "company_id",
    "other_company_id",
    "revoked_company_user_id",
    "revoked_company_tenant_id",
    "revoked_company_id",
    "account_id",
    "other_account_id",
    "revoked_user_id",
    "revoked_account_id",
    "no_tenant_user_id",
)
if os.getenv("LOOMSTACK_RUN_POSTGRES_INTEGRATION") == "1":
    if not VALIDATION_DATABASE_URL:
        raise pytest.UsageError(
            "LOOMSTACK_RUN_POSTGRES_INTEGRATION=1 requires a validation database URL."
        )
    from sqlalchemy.engine import make_url

    if make_url(VALIDATION_DATABASE_URL).username != "loomstack_app":
        raise pytest.UsageError(
            "Neon integration tests require a connection authenticated as loomstack_app."
        )
    if not os.getenv("DATABASE_CONTEXT_SIGNING_KEY"):
        raise pytest.UsageError(
            "Neon integration tests require DATABASE_CONTEXT_SIGNING_KEY for signed context."
        )
    missing_fixture_ids = [
        f"LOOMSTACK_RLS_TEST_{name.upper()}"
        for name in RLS_FIXTURE_FIELDS
        if not os.getenv(f"LOOMSTACK_RLS_TEST_{name.upper()}")
    ]
    if missing_fixture_ids:
        raise pytest.UsageError(
            "Neon integration fixtures are incomplete: " + ", ".join(missing_fixture_ids)
        )

pytestmark = pytest.mark.skipif(
    not RUN_POSTGRES_INTEGRATION,
    reason=(
        "Real Neon integration needs LOOMSTACK_RUN_POSTGRES_INTEGRATION=1 and a "
        "DATABASE_URL or LOOMSTACK_VALIDATION_DATABASE_URL in backend/.env; the "
        "connection is checked against the validation branch before test queries."
    ),
)

CONTEXT = {
    "loomstack.user_id": str(UUID("b400a936-9b67-4461-a16a-f60c6384f916")),
    "loomstack.tenant_id": str(UUID("99a09a3e-5678-4ed8-8042-2353c04a195f")),
    "loomstack.company_id": str(UUID("b1717898-6863-469e-99ae-f4f1c91111a4")),
    "loomstack.customer_account_id": str(UUID("98ee7832-4c33-4d24-8ff5-8dad0717d652")),
    "loomstack.principal_type": "customer",
    "loomstack.context_payload": "",
    "loomstack.context_signature": "",
}


@pytest.fixture(scope="module")
def postgres_engine():
    app = create_app(
        {
            "DATABASE_URL": VALIDATION_DATABASE_URL,
            "DATABASE_RUNTIME_ROLE": "loomstack_app",
            "SQLALCHEMY_ECHO": False,
        }
    )
    engine = get_engine(app)
    with engine.connect() as connection:
        target = (
            connection.execute(
                text(
                    """
                SELECT current_database() AS database_name,
                       current_setting('neon.project_id', true) AS project_id,
                       current_setting('neon.branch_id', true) AS branch_id
                """
                )
            )
            .mappings()
            .one()
        )
        assert_validation_target(
            project_id=target["project_id"],
            branch_id=target["branch_id"],
            database_name=target["database_name"],
        )
    yield engine
    engine.dispose()


def _read_context(connection, setting):
    return connection.execute(
        text("SELECT NULLIF(current_setting(:setting, true), '')"),
        {"setting": setting},
    ).scalar_one()


def _assert_context_absent(connection):
    for setting in CONTEXT:
        assert _read_context(connection, setting) is None


def _set_context(connection, **values):
    for setting, value in values.items():
        connection.execute(
            text("SELECT set_config(:setting, :value, true)"),
            {"setting": f"loomstack.{setting}", "value": str(value)},
        )


def _set_signed_context(connection, **values):
    _set_context(connection, **values)
    context = {
        key: str(values.get(key.removeprefix("loomstack."), "") or "")
        for key in CONTEXT
        if not key.startswith("loomstack.context_")
    }
    context.setdefault("loomstack.tenant_id", "")
    context.setdefault("loomstack.customer_account_id", "")
    pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
    signed = sign_transaction_context(
        os.environ["DATABASE_CONTEXT_SIGNING_KEY"],
        user_id=context["loomstack.user_id"],
        tenant_id=context["loomstack.tenant_id"] or None,
        company_id=context["loomstack.company_id"],
        customer_account_id=context["loomstack.customer_account_id"] or None,
        principal_type=context["loomstack.principal_type"],
        backend_pid=pid,
    )
    _set_context(
        connection,
        context_payload=signed.payload,
        context_signature=signed.signature,
    )


def _fixture_ids(*names):
    values = {}
    missing = []
    for name in names:
        env_name = f"LOOMSTACK_RLS_TEST_{name.upper()}"
        value = os.getenv(env_name)
        if not value:
            missing.append(env_name)
            continue
        try:
            values[name] = str(UUID(value))
        except ValueError:
            pytest.fail(f"{env_name} must contain a UUID.")
    if missing:
        pytest.fail("Missing Neon RLS fixtures: " + ", ".join(missing))
    return values


def test_postgres_runtime_role_is_restricted(postgres_engine):
    with postgres_engine.connect() as connection:
        role = connection.execute(
            text(
                """
                SELECT current_user, rolcanlogin, rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = current_user
                """
            )
        ).one()

    assert role == ("loomstack_app", True, False, False)


def test_postgres_transaction_local_context_resets_after_commit_and_rollback(postgres_engine):
    with postgres_engine.connect() as connection:
        physical_connection = connection.connection.driver_connection
        transaction = connection.begin()
        for setting, value in CONTEXT.items():
            connection.execute(
                text("SELECT set_config(:setting, :value, true)"),
                {"setting": setting, "value": value},
            )
        valid_unsigned_context = connection.execute(
            text("SELECT public.loomstack_context_is_valid()")
        ).scalar_one()
        assert valid_unsigned_context is False
        assert {setting: _read_context(connection, setting) for setting in CONTEXT} == {
            setting: value or None for setting, value in CONTEXT.items()
        }
        transaction.commit()

        transaction = connection.begin()
        _assert_context_absent(connection)
        transaction.rollback()

        transaction = connection.begin()
        for setting, value in CONTEXT.items():
            connection.execute(
                text("SELECT set_config(:setting, :value, true)"),
                {"setting": setting, "value": value},
            )
        transaction.rollback()

        transaction = connection.begin()
        _assert_context_absent(connection)
        transaction.rollback()

    with postgres_engine.connect() as pooled_connection:
        assert pooled_connection.connection.driver_connection is physical_connection
        transaction = pooled_connection.begin()
        _assert_context_absent(pooled_connection)
        transaction.rollback()


def test_postgres_company_rows_are_denied_without_context(postgres_engine):
    with postgres_engine.connect() as connection:
        with connection.begin():
            _assert_context_absent(connection)
            visible_companies = connection.execute(
                text("SELECT count(*) FROM public.company")
            ).scalar_one()

    assert visible_companies == 0


def test_postgres_company_access_allows_member_and_denies_other_company(postgres_engine):
    fixture_ids = _fixture_ids(
        "user_id", "tenant_id", "company_id", "other_company_id", "revoked_company_user_id"
    )
    with postgres_engine.connect() as connection, connection.begin():
        _set_signed_context(
            connection,
            user_id=fixture_ids["user_id"],
            tenant_id=fixture_ids["tenant_id"],
            company_id=fixture_ids["company_id"],
            customer_account_id="",
            principal_type="internal",
        )
        own_company = connection.execute(
            text("SELECT company_id FROM public.company WHERE company_id = :company_id"),
            {"company_id": fixture_ids["company_id"]},
        ).scalar_one_or_none()
        other_company = connection.execute(
            text("SELECT company_id FROM public.company WHERE company_id = :company_id"),
            {"company_id": fixture_ids["other_company_id"]},
        ).scalar_one_or_none()
        _set_context(connection, user_id=fixture_ids["revoked_company_user_id"])
        forged_user_company = connection.execute(
            text("SELECT company_id FROM public.company WHERE company_id = :company_id"),
            {"company_id": fixture_ids["company_id"]},
        ).scalar_one_or_none()

    assert str(own_company) == fixture_ids["company_id"]
    assert other_company is None
    assert forged_user_company is None


def test_postgres_revoked_company_membership_denies_company_access(postgres_engine):
    fixture_ids = _fixture_ids(
        "revoked_company_user_id", "revoked_company_tenant_id", "revoked_company_id"
    )
    with postgres_engine.connect() as connection, connection.begin():
        _set_signed_context(
            connection,
            user_id=fixture_ids["revoked_company_user_id"],
            tenant_id=fixture_ids["revoked_company_tenant_id"],
            company_id=fixture_ids["revoked_company_id"],
            customer_account_id="",
            principal_type="internal",
        )
        company = connection.execute(
            text("SELECT company_id FROM public.company WHERE company_id = :company_id"),
            {"company_id": fixture_ids["revoked_company_id"]},
        ).scalar_one_or_none()

    assert company is None


def test_postgres_customer_account_access_denies_another_account(postgres_engine):
    fixture_ids = _fixture_ids(
        "user_id", "tenant_id", "company_id", "other_company_id", "account_id", "other_account_id"
    )
    with postgres_engine.connect() as connection, connection.begin():
        _set_signed_context(
            connection,
            user_id=fixture_ids["user_id"],
            tenant_id=fixture_ids["tenant_id"],
            company_id=fixture_ids["company_id"],
            customer_account_id=fixture_ids["account_id"],
            principal_type="customer",
        )
        own_account = connection.execute(
            text(
                """
                SELECT customer_account_id
                FROM public.customer_company_account
                WHERE customer_account_id = :account_id
                """
            ),
            {"account_id": fixture_ids["account_id"]},
        ).scalar_one_or_none()
        other_account = connection.execute(
            text(
                """
                SELECT customer_account_id
                FROM public.customer_company_account
                WHERE customer_account_id = :account_id
                """
            ),
            {"account_id": fixture_ids["other_account_id"]},
        ).scalar_one_or_none()
        _set_context(connection, company_id=fixture_ids["other_company_id"])
        forged_company_account = connection.execute(
            text(
                "SELECT customer_account_id FROM public.customer_company_account "
                "WHERE customer_account_id = :account_id"
            ),
            {"account_id": fixture_ids["account_id"]},
        ).scalar_one_or_none()

    assert str(own_account) == fixture_ids["account_id"]
    assert other_account is None
    assert forged_company_account is None


def test_postgres_revoked_customer_membership_denies_account_access(postgres_engine):
    fixture_ids = _fixture_ids("revoked_user_id", "tenant_id", "company_id", "revoked_account_id")
    with postgres_engine.connect() as connection, connection.begin():
        _set_signed_context(
            connection,
            user_id=fixture_ids["revoked_user_id"],
            tenant_id=fixture_ids["tenant_id"],
            company_id=fixture_ids["company_id"],
            customer_account_id=fixture_ids["revoked_account_id"],
            principal_type="customer",
        )
        account = connection.execute(
            text(
                """
                SELECT customer_account_id
                FROM public.customer_company_account
                WHERE customer_account_id = :account_id
                """
            ),
            {"account_id": fixture_ids["revoked_account_id"]},
        ).scalar_one_or_none()

    assert account is None


def _customer_account_write_policy_expression(connection, policy_name, expression_column):
    expression = connection.execute(
        text(
            """
            SELECT qual, with_check
            FROM pg_policies
            WHERE schemaname = 'public'
              AND tablename = 'customer_company_account'
              AND policyname = :policy_name
            """
        ),
        {"policy_name": policy_name},
    ).mappings().one()[expression_column]
    assert expression
    return expression


def _evaluate_customer_account_write_policy(connection, expression, company_id):
    return connection.execute(
        text(
            "SELECT ("
            + expression
            + ") FROM (SELECT CAST(:company_id AS UUID) AS company_id) "
            "AS customer_company_account"
        ),
        {"company_id": company_id},
    ).scalar_one()


def test_postgres_customer_account_write_policy_allows_active_company_and_tenant_member(
    postgres_engine,
):
    fixture_ids = _fixture_ids("user_id", "tenant_id", "company_id")
    with postgres_engine.connect() as connection, connection.begin():
        _set_signed_context(
            connection,
            user_id=fixture_ids["user_id"],
            tenant_id=fixture_ids["tenant_id"],
            company_id=fixture_ids["company_id"],
            customer_account_id="",
            principal_type="internal",
        )
        insert_check = _customer_account_write_policy_expression(
            connection, "customer_company_account_internal_insert", "with_check"
        )
        update_using = _customer_account_write_policy_expression(
            connection, "customer_company_account_internal_update", "qual"
        )
        update_check = _customer_account_write_policy_expression(
            connection, "customer_company_account_internal_update", "with_check"
        )

        assert _evaluate_customer_account_write_policy(
            connection, insert_check, fixture_ids["company_id"]
        )
        assert _evaluate_customer_account_write_policy(
            connection, update_using, fixture_ids["company_id"]
        )
        assert _evaluate_customer_account_write_policy(
            connection, update_check, fixture_ids["company_id"]
        )


def test_postgres_customer_account_write_policy_denies_company_member_without_tenant_access(
    postgres_engine,
):
    fixture_ids = _fixture_ids(
        "no_tenant_user_id", "tenant_id", "company_id"
    )
    with postgres_engine.connect() as connection, connection.begin():
        _set_signed_context(
            connection,
            user_id=fixture_ids["no_tenant_user_id"],
            tenant_id=fixture_ids["tenant_id"],
            company_id=fixture_ids["company_id"],
            customer_account_id="",
            principal_type="internal",
        )
        insert_check = _customer_account_write_policy_expression(
            connection, "customer_company_account_internal_insert", "with_check"
        )
        update_using = _customer_account_write_policy_expression(
            connection, "customer_company_account_internal_update", "qual"
        )
        update_check = _customer_account_write_policy_expression(
            connection, "customer_company_account_internal_update", "with_check"
        )
        company = connection.execute(
            text("SELECT company_id FROM public.company WHERE company_id=:company_id"),
            {"company_id": fixture_ids["company_id"]},
        ).scalar_one_or_none()

        assert not _evaluate_customer_account_write_policy(
            connection, insert_check, fixture_ids["company_id"]
        )
        assert not _evaluate_customer_account_write_policy(
            connection, update_using, fixture_ids["company_id"]
        )
        assert not _evaluate_customer_account_write_policy(
            connection, update_check, fixture_ids["company_id"]
        )

    assert company is None
