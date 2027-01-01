"""Provision the restricted `loomstack_migrator` role on Neon validation branch ONLY.

Safety guarantees:
  - Strictly verifies neon.project_id = round-sunset-88148264,
    neon.branch_id = br-wandering-bar-bio3699x, database = neondb.
  - Refuses pooled endpoints (-pooler.); always connects directly.
  - Generates a CSPRNG password and writes LOOMSTACK_VALIDATION_MIGRATOR_URL
    directly to backend/.env WITHOUT ever printing credentials or URLs.
  - Keeps existing SECURITY DEFINER functions owned by neondb_owner.
  - Keeps loomstack_private schema inaccessible to loomstack_migrator.
  - Keeps public.schema_migrations append-only for loomstack_migrator.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = BACKEND_ROOT / ".env"

EXPECTED_PROJECT_ID = "round-sunset-88148264"
EXPECTED_BRANCH_ID = "br-wandering-bar-bio3699x"
EXPECTED_DATABASE = "neondb"
MIGRATOR_ROLE = "loomstack_migrator"

OWNED_TARGET_TABLES = (
    "sales_invoice",
    "supplier_invoice",
    "payment_receipt",
    "payment_allocation",
    "credit_debit_note",
    "customer_contact",
    "customer_identity",
    "customer_portal_membership",
    "accounting_period",
    "accounting_source_queue",
    "journal_entry",
    "tally_source_archive",
    "tally_migration_batch",
    "tally_staging_record",
    "tally_migration_exception",
    "tally_posted_reference",
    "tally_reconciliation_check",
)

REF_READ_TABLES = (
    "company",
    "app_user",
    "user_company_access",
    "tenant_user_access",
    "customer_company_account",
)

MIGRATOR_READ_POLICIES = (
    "app_user",
    "company",
    "user_company_access",
    "tenant_user_access",
    "customer_company_account",
    "customer_identity",
    "accounting_source_queue",
    "sales_invoice",
    "supplier_invoice",
    "payment_receipt",
    "payment_allocation",
    "credit_debit_note",
)

MIGRATOR_RW_POLICIES = (
    "customer_contact",
    "customer_portal_membership",
)


def _direct_url(raw_url: str):
    u = make_url(raw_url)
    if u.drivername.lower() in {"postgres", "postgresql"}:
        u = u.set(drivername="postgresql+psycopg")
    if u.host and "-pooler." in u.host:
        u = u.set(host=u.host.replace("-pooler.", ".", 1))
    return u


def _write_env_var(env_path: Path, key: str, value: str) -> None:
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    updated = False
    out = []
    for line in lines:
        if line.startswith(f"{key}="):
            out.append(f"{key}={value}")
            updated = True
        else:
            out.append(line)
    if not updated:
        out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rotate-password", action="store_true")
    args = parser.parse_args(argv)

    load_dotenv(ENV_PATH, override=False)
    raw_owner = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    if not raw_owner:
        print(json.dumps({"ok": False, "error": "Owner provision URL not configured."}))
        return 2

    owner_url = _direct_url(raw_owner)
    password = secrets.token_urlsafe(32)
    existing_migrator = os.getenv("LOOMSTACK_VALIDATION_MIGRATOR_URL", "").strip()
    should_set_password = False

    engine = create_engine(owner_url, pool_pre_ping=True)
    try:
        with engine.begin() as conn:
            target = (
                conn.execute(
                    text(
                        """
                        SELECT current_user AS role_name,
                               current_database() AS database_name,
                               current_setting('neon.project_id', true) AS project_id,
                               current_setting('neon.branch_id', true) AS branch_id
                        """
                    )
                )
                .mappings()
                .one()
            )
            if (
                target["project_id"] != EXPECTED_PROJECT_ID
                or target["branch_id"] != EXPECTED_BRANCH_ID
                or target["database_name"] != EXPECTED_DATABASE
                or target["role_name"] != "neondb_owner"
            ):
                raise RuntimeError("Target verification failed; refusing role provisioning.")

            # Create or update password for restricted role (no privileged attributes).
            exists = conn.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :r"),
                {"r": MIGRATOR_ROLE},
            ).scalar_one_or_none()
            quoted_pw = password.replace("'", "''")
            if exists is None:
                conn.exec_driver_sql(
                    f"CREATE ROLE {MIGRATOR_ROLE} LOGIN PASSWORD '{quoted_pw}' "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION"
                )
                should_set_password = True
            elif args.rotate_password or not existing_migrator:
                conn.exec_driver_sql(
                    f"ALTER ROLE {MIGRATOR_ROLE} LOGIN PASSWORD '{quoted_pw}'"
                )
                should_set_password = True

            # Explicitly ensure zero privileged role memberships.
            for priv_role in ("neondb_owner", "neon_superuser", "cloud_admin", "loomstack_app"):
                is_member = conn.execute(
                    text(
                        """
                        SELECT 1
                        FROM pg_auth_members am
                        JOIN pg_roles r ON r.oid = am.roleid
                        JOIN pg_roles m ON m.oid = am.member
                        WHERE r.rolname = :pr AND m.rolname = :mr
                        """
                    ),
                    {"pr": priv_role, "mr": MIGRATOR_ROLE},
                ).scalar_one_or_none()
                if is_member:
                    conn.exec_driver_sql(f"REVOKE {priv_role} FROM {MIGRATOR_ROLE}")

            # Schema and append-only ledger grants.
            conn.exec_driver_sql(f"GRANT USAGE, CREATE ON SCHEMA public TO {MIGRATOR_ROLE}")
            conn.exec_driver_sql(
                f"REVOKE ALL ON public.schema_migrations FROM {MIGRATOR_ROLE}"
            )
            conn.exec_driver_sql(
                f"GRANT SELECT, INSERT ON public.schema_migrations TO {MIGRATOR_ROLE}"
            )

            # Allow calling existing owner-owned SECURITY DEFINER helpers.
            conn.exec_driver_sql(
                f"GRANT EXECUTE ON FUNCTION public.loomstack_context_is_valid() TO {MIGRATOR_ROLE}"
            )
            conn.exec_driver_sql(
                "GRANT EXECUTE ON FUNCTION public.accounting_has_capability(uuid, text) "
                f"TO {MIGRATOR_ROLE}"
            )

            for tbl in REF_READ_TABLES:
                conn.exec_driver_sql(f"GRANT REFERENCES, SELECT ON public.{tbl} TO {MIGRATOR_ROLE}")

            # PostgreSQL 16+/18 requires SET OPTION on target role to transfer ownership.
            conn.exec_driver_sql(f"GRANT {MIGRATOR_ROLE} TO neondb_owner WITH SET TRUE")
            for tbl in OWNED_TARGET_TABLES:
                conn.exec_driver_sql(f"ALTER TABLE public.{tbl} OWNER TO {MIGRATOR_ROLE}")
            conn.exec_driver_sql(f"REVOKE SET OPTION FOR {MIGRATOR_ROLE} FROM neondb_owner")

            # Scoped RLS policies so NOBYPASSRLS SECURITY DEFINER functions work cleanly.
            for tbl in MIGRATOR_READ_POLICIES:
                conn.exec_driver_sql(f"DROP POLICY IF EXISTS migrator_select ON public.{tbl}")
                conn.exec_driver_sql(
                    f"CREATE POLICY migrator_select ON public.{tbl} "
                    f"FOR SELECT TO {MIGRATOR_ROLE} USING (true)"
                )

            # Append-only RLS policies on schema_migrations (SELECT + INSERT only).
            conn.exec_driver_sql(
                "DROP POLICY IF EXISTS migrator_select ON public.schema_migrations"
            )
            conn.exec_driver_sql(
                "CREATE POLICY migrator_select ON public.schema_migrations "
                f"FOR SELECT TO {MIGRATOR_ROLE} USING (true)"
            )
            conn.exec_driver_sql(
                "DROP POLICY IF EXISTS migrator_insert ON public.schema_migrations"
            )
            conn.exec_driver_sql(
                "CREATE POLICY migrator_insert ON public.schema_migrations "
                f"FOR INSERT TO {MIGRATOR_ROLE} WITH CHECK (true)"
            )

            for tbl in MIGRATOR_RW_POLICIES:
                conn.exec_driver_sql(f"DROP POLICY IF EXISTS migrator_all ON public.{tbl}")
                conn.exec_driver_sql(
                    f"CREATE POLICY migrator_all ON public.{tbl} "
                    f"FOR ALL TO {MIGRATOR_ROLE} USING (true) WITH CHECK (true)"
                )

            # Lock down default privileges for new objects created by loomstack_migrator.
            conn.exec_driver_sql(
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {MIGRATOR_ROLE} IN SCHEMA public "
                "REVOKE ALL ON TABLES FROM PUBLIC"
            )
            conn.exec_driver_sql(
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {MIGRATOR_ROLE} IN SCHEMA public "
                "REVOKE ALL ON FUNCTIONS FROM PUBLIC"
            )

            # Verify attributes & private schema isolation.
            audit = (
                conn.execute(
                    text(
                        """
                        SELECT r.rolname, r.rolsuper, r.rolbypassrls, r.rolcreatedb,
                               r.rolcreaterole, r.rolreplication, r.rolcanlogin,
                               has_schema_privilege(r.rolname, 'loomstack_private', 'USAGE')
                                 AS private_usage,
                               has_table_privilege(r.rolname, 'public.schema_migrations', 'DELETE')
                                 AS can_delete_ledger,
                               has_table_privilege(r.rolname, 'public.schema_migrations', 'UPDATE')
                                 AS can_update_ledger,
                               has_table_privilege(r.rolname, 'public.schema_migrations', 'INSERT')
                                 AS can_insert_ledger
                        FROM pg_roles r WHERE r.rolname = :mr
                        """
                    ),
                    {"mr": MIGRATOR_ROLE},
                )
                .mappings()
                .one()
            )
            if (
                audit["rolsuper"]
                or audit["rolbypassrls"]
                or audit["rolcreatedb"]
                or audit["rolcreaterole"]
                or audit["rolreplication"]
                or not audit["rolcanlogin"]
                or audit["private_usage"]
                or audit["can_delete_ledger"]
                or audit["can_update_ledger"]
                or not audit["can_insert_ledger"]
            ):
                raise RuntimeError(f"Migrator role verification failed: {dict(audit)}")

        # Save direct non-pooled URL directly to backend/.env (never printed).
        if should_set_password:
            migrator_url = owner_url.set(username=MIGRATOR_ROLE, password=password)
            _write_env_var(
                ENV_PATH,
                "LOOMSTACK_VALIDATION_MIGRATOR_URL",
                migrator_url.render_as_string(hide_password=False),
            )
        else:
            migrator_url = _direct_url(existing_migrator)

        # Confirm login works directly as loomstack_migrator.
        test_eng = create_engine(migrator_url, pool_pre_ping=True)
        try:
            with test_eng.connect() as mc:
                ident = dict(
                    mc.execute(
                        text(
                            "SELECT current_user, session_user, current_database(), "
                            "current_setting('neon.branch_id', true) AS branch_id"
                        )
                    )
                    .mappings()
                    .one()
                )
        finally:
            test_eng.dispose()

        print(
            json.dumps(
                {
                    "ok": True,
                    "role": dict(audit),
                    "direct_login_verified": ident,
                    "tables_owned_transferred": len(OWNED_TARGET_TABLES),
                    "password_updated": should_set_password,
                    "env_key_written": "LOOMSTACK_VALIDATION_MIGRATOR_URL"
                    if should_set_password
                    else None,
                },
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        safe_msg = re.sub(r"PASSWORD\s+'[^']*'", "PASSWORD '<REDACTED>'", str(exc))
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {safe_msg}"}))
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
