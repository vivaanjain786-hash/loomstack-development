"""Reconcile applied validation-branch SQL in the schema_migrations ledger."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from migrations.ledger import migration_action, migration_checksum, split_sql_statements
from scripts.provision_context_signing_key import (
    BRANCH_ID,
    DATABASE_NAME,
    PROJECT_ID,
    _driver_url,
)

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = (
    {
        "migration_id": "20261226_signed_context_customer_rls",
        "description": "Signed transaction context and customer account RLS",
        "path": ROOT / "migrations/drafts/20261226_signed_context_customer_rls.sql",
        "mode": "record-existing",
    },
    {
        "migration_id": "20261226_signed_context_tenant_write_scope",
        "description": "Require active tenant membership for customer account writes",
        "path": ROOT / "migrations/drafts/20261226_signed_context_tenant_write_scope.sql",
        "mode": "apply",
    },
)


def _verify_validation_target(connection) -> str:
    target = connection.execute(
        text(
            """
            SELECT current_user AS role_name,
                   session_user AS session_role,
                   current_database() AS database_name,
                   current_setting('neon.project_id', true) AS project_id,
                   current_setting('neon.branch_id', true) AS branch_id,
                   has_table_privilege(current_user, 'public.schema_migrations', 'INSERT')
                       AS can_write_ledger
            """
        )
    ).mappings().one()
    if (
        target["database_name"] != DATABASE_NAME
        or target["project_id"] != PROJECT_ID
        or target["branch_id"] != BRANCH_ID
        or target["role_name"] != target["session_role"]
        or target["role_name"] == "loomstack_app"
        or not target["can_write_ledger"]
    ):
        raise RuntimeError("Migration connection did not match the approved target and role.")
    return target["role_name"]


def _verify_signed_context_schema(connection) -> None:
    result = connection.execute(
        text(
            """
            SELECT to_regprocedure('public.loomstack_context_is_valid()') IS NOT NULL
                       AS verifier_exists,
                   (SELECT count(*) FROM pg_policy p
                     WHERE (SELECT oid FROM pg_roles
                             WHERE rolname='loomstack_app') = ANY(p.polroles)
                       AND (COALESCE(pg_get_expr(p.polqual,p.polrelid),'')
                            || COALESCE(pg_get_expr(p.polwithcheck,p.polrelid),''))
                           LIKE '%loomstack_context_is_valid%') AS gated_policy_count,
                   (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                     WHERE n.nspname='public'
                       AND c.relname IN ('customer_company_account',
                                         'customer_identity',
                                         'customer_portal_membership')
                       AND c.relrowsecurity AND c.relforcerowsecurity) AS forced_customer_tables,
                   (SELECT count(*) FROM loomstack_private.context_signing_key
                     WHERE active) AS active_signing_keys
            """
        )
    ).mappings().one()
    if (
        not result["verifier_exists"]
        or result["gated_policy_count"] != 36
        or result["forced_customer_tables"] != 3
        or result["active_signing_keys"] != 1
    ):
        raise RuntimeError("Applied signed-context schema did not match its recorded migration.")


def _verify_tenant_write_policies(connection) -> None:
    rows = connection.execute(
        text(
            """
            SELECT policyname, qual, with_check
            FROM pg_policies
            WHERE schemaname='public'
              AND tablename='customer_company_account'
              AND policyname IN (
                  'customer_company_account_internal_insert',
                  'customer_company_account_internal_update'
              )
            """
        )
    ).mappings().all()
    policies = {row["policyname"]: row for row in rows}
    expected = {
        "customer_company_account_internal_insert",
        "customer_company_account_internal_update",
    }
    if set(policies) != expected:
        raise RuntimeError("Expected customer account write policies were not found.")
    expressions = [
        policies["customer_company_account_internal_insert"]["with_check"],
        policies["customer_company_account_internal_update"]["qual"],
        policies["customer_company_account_internal_update"]["with_check"],
    ]
    for expression in expressions:
        normalized = (expression or "").lower()
        if not all(
            fragment in normalized
            for fragment in (
                "loomstack_context_is_valid",
                "user_company_access",
                "tenant_user_access",
                "access_status",
                "'active'",
            )
        ):
            raise RuntimeError("A customer account write policy lacks company or tenant checks.")


def _apply_one(connection, migration: dict[str, str]) -> str:
    migration_id = migration["migration_id"]
    checksum = migration_checksum(Path(migration["path"]))
    connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('loomstack_schema_migrations'))")
    )
    row = connection.execute(
        text(
            "SELECT checksum_sha256 FROM public.schema_migrations "
            "WHERE migration_id=:migration_id"
        ),
        {"migration_id": migration_id},
    ).scalar_one_or_none()
    action = migration_action(row, checksum)
    if action == "skip":
        if migration["migration_id"] == "20261226_signed_context_customer_rls":
            _verify_signed_context_schema(connection)
        else:
            _verify_tenant_write_policies(connection)
        return "already recorded and verified"

    if migration["mode"] == "record-existing":
        _verify_signed_context_schema(connection)
    else:
        source = Path(migration["path"]).read_text(encoding="utf-8")
        for statement in split_sql_statements(source):
            connection.exec_driver_sql(statement)
        _verify_tenant_write_policies(connection)

    connection.execute(
        text(
            """
            INSERT INTO public.schema_migrations
                (migration_id, description, checksum_sha256)
            VALUES (:migration_id, :description, :checksum)
            """
        ),
        {
            "migration_id": migration_id,
            "description": migration["description"],
            "checksum": checksum,
        },
    )
    return "applied and recorded" if migration["mode"] == "apply" else "existing schema recorded"


def main() -> int:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    raw_url = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    if not raw_url:
        print("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL is required.")
        return 2

    engine = create_engine(_driver_url(raw_url), pool_pre_ping=True)
    try:
        for migration in MIGRATIONS:
            with engine.begin() as connection:
                role = _verify_validation_target(connection)
                result = _apply_one(connection, migration)
                print(f"{migration['migration_id']}: {result} ({role})")
        return 0
    except Exception as exc:
        print(f"Migration reconciliation failed ({type(exc).__name__}); no secrets were logged.")
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
