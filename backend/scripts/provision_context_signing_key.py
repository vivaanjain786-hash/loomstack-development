"""Provision the configured HMAC key into the Neon validation branch.

This script is intentionally separate from integration tests. The provision URL
must be a secure, privileged validation-branch connection. The key is always
sent as a bound bytea parameter and is never printed.
"""

from __future__ import annotations

import hmac
import os
import sys
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.security.signed_context import decode_signing_key, sign_transaction_context

PROJECT_ID = "round-sunset-88148264"
BRANCH_ID = "br-wandering-bar-bio3699x"
DATABASE_NAME = "neondb"


def _driver_url(raw_url: str):
    url = make_url(raw_url)
    if url.drivername.lower() in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+psycopg")
    return url


def _verify_application_signature(app_url: str, encoded_key: str) -> None:
    engine = create_engine(_driver_url(app_url), pool_pre_ping=True)
    try:
        with engine.begin() as connection:
            target = connection.execute(
                text(
                    """
                    SELECT current_user AS role_name,
                           current_database() AS database_name,
                           current_setting('neon.project_id', true) AS project_id,
                           current_setting('neon.branch_id', true) AS branch_id,
                           (SELECT rolsuper FROM pg_roles
                             WHERE rolname = current_user) AS is_super,
                           (SELECT rolbypassrls FROM pg_roles
                             WHERE rolname = current_user) AS bypasses_rls,
                           has_schema_privilege(
                               current_user, 'loomstack_private', 'USAGE'
                           ) AS private_usage,
                           has_function_privilege(
                               current_user,
                               'public.loomstack_context_is_valid()',
                               'EXECUTE'
                           ) AS can_verify,
                           (SELECT has_table_privilege(current_user, key_table.oid, 'SELECT')
                              FROM pg_class key_table
                              JOIN pg_namespace key_schema ON key_schema.oid=key_table.relnamespace
                             WHERE key_schema.nspname='loomstack_private'
                               AND key_table.relname='context_signing_key') AS can_select_key,
                           (SELECT has_table_privilege(current_user, key_table.oid, 'INSERT')
                              FROM pg_class key_table
                              JOIN pg_namespace key_schema ON key_schema.oid=key_table.relnamespace
                             WHERE key_schema.nspname='loomstack_private'
                               AND key_table.relname='context_signing_key') AS can_insert_key,
                           (SELECT has_table_privilege(current_user, key_table.oid, 'UPDATE')
                              FROM pg_class key_table
                              JOIN pg_namespace key_schema ON key_schema.oid=key_table.relnamespace
                             WHERE key_schema.nspname='loomstack_private'
                               AND key_table.relname='context_signing_key') AS can_update_key,
                           (SELECT has_table_privilege(current_user, key_table.oid, 'DELETE')
                              FROM pg_class key_table
                              JOIN pg_namespace key_schema ON key_schema.oid=key_table.relnamespace
                             WHERE key_schema.nspname='loomstack_private'
                               AND key_table.relname='context_signing_key') AS can_delete_key,
                           (SELECT has_table_privilege(current_user, key_table.oid, 'TRUNCATE')
                              FROM pg_class key_table
                              JOIN pg_namespace key_schema ON key_schema.oid=key_table.relnamespace
                             WHERE key_schema.nspname='loomstack_private'
                               AND key_table.relname='context_signing_key') AS can_truncate_key
                    """
                )
            ).mappings().one()
            if (
                target["role_name"] != "loomstack_app"
                or target["database_name"] != DATABASE_NAME
                or target["project_id"] != PROJECT_ID
                or target["branch_id"] != BRANCH_ID
                or target["is_super"]
                or target["bypasses_rls"]
                or not target["can_verify"]
                or target["private_usage"]
                or any(
                    target[name]
                    for name in (
                        "can_select_key",
                        "can_insert_key",
                        "can_update_key",
                        "can_delete_key",
                        "can_truncate_key",
                    )
                )
            ):
                raise RuntimeError(
                    "Application role privileges or Neon target failed verification."
                )

            values = {
                "loomstack.user_id": str(uuid4()),
                "loomstack.tenant_id": str(uuid4()),
                "loomstack.company_id": str(uuid4()),
                "loomstack.customer_account_id": str(uuid4()),
                "loomstack.principal_type": "internal",
            }
            backend_pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
            signed = sign_transaction_context(
                encoded_key,
                user_id=values["loomstack.user_id"],
                tenant_id=values["loomstack.tenant_id"],
                company_id=values["loomstack.company_id"],
                customer_account_id=values["loomstack.customer_account_id"],
                principal_type=values["loomstack.principal_type"],
                backend_pid=backend_pid,
            )
            values["loomstack.context_payload"] = signed.payload
            values["loomstack.context_signature"] = signed.signature
            for name, value in values.items():
                connection.execute(
                    text("SELECT set_config(:name, :value, TRUE)"),
                    {"name": name, "value": value},
                )
            verified = connection.execute(
                text("SELECT public.loomstack_context_is_valid()")
            ).scalar_one()
            if not verified:
                raise RuntimeError("The application role could not verify a valid signed context.")

            connection.execute(
                text("SELECT set_config('loomstack.user_id', :forged, TRUE)"),
                {"forged": str(uuid4())},
            )
            forged_verified = connection.execute(
                text("SELECT public.loomstack_context_is_valid()")
            ).scalar_one()
            if forged_verified:
                raise RuntimeError("The application role accepted a forged GUC context.")
    finally:
        engine.dispose()


def main() -> int:
    stage = "configuration"
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    provision_url = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    app_url = os.getenv("LOOMSTACK_VALIDATION_DATABASE_URL", "").strip() or os.getenv(
        "DATABASE_URL", ""
    ).strip()
    encoded_key = os.getenv("DATABASE_CONTEXT_SIGNING_KEY", "").strip()
    if not provision_url or not app_url or not encoded_key:
        print(
            "Set LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL, "
            "LOOMSTACK_VALIDATION_DATABASE_URL (or DATABASE_URL), and "
            "DATABASE_CONTEXT_SIGNING_KEY in backend/.env."
        )
        return 2

    try:
        key_bytes = decode_signing_key(encoded_key)
    except ValueError:
        print("DATABASE_CONTEXT_SIGNING_KEY has an invalid format or length.")
        return 2

    try:
        url = _driver_url(provision_url)
    except Exception:
        print("The validation provisioning URL is invalid.")
        return 2
    if url.database != DATABASE_NAME:
        print("The provisioning URL must target the validation neondb database.")
        return 2
    if url.username == "loomstack_app":
        print("Use a privileged validation-only URL for provisioning, never for tests.")
        return 2
    try:
        app_url_role = _driver_url(app_url).username
    except Exception:
        print("The application URL is invalid.")
        return 2
    if app_url_role != "loomstack_app":
        print("The application verification URL must use loomstack_app.")
        return 2

    engine = create_engine(url, pool_pre_ping=True)
    try:
        stage = "privileged validation connection"
        with engine.begin() as connection:
            target = connection.execute(
                text(
                    """
                    SELECT current_user AS role_name,
                           current_database() AS database_name,
                           current_setting('neon.project_id', true) AS project_id,
                           current_setting('neon.branch_id', true) AS branch_id,
                           has_table_privilege(
                               current_user,
                               'loomstack_private.context_signing_key',
                               'INSERT'
                           ) AS can_insert
                    """
                )
            ).mappings().one()
            if (
                target["database_name"] != DATABASE_NAME
                or target["project_id"] != PROJECT_ID
                or target["branch_id"] != BRANCH_ID
            ):
                print("Connected target mismatch; no key was written.")
                return 2
            if not target["can_insert"]:
                print("The configured role cannot provision the private key; no key was written.")
                return 2

            active_keys = connection.execute(
                text(
                    """
                    SELECT key_material
                    FROM loomstack_private.context_signing_key
                    WHERE active
                    """
                )
            ).scalars().all()
            if len(active_keys) > 1:
                print("Multiple active database keys found; no changes were made.")
                return 2
            if active_keys:
                if hmac.compare_digest(bytes(active_keys[0]), key_bytes):
                    pass
                else:
                    print("A different active key exists; no changes were made.")
                    return 2
            else:
                connection.execute(
                    text(
                        """
                        INSERT INTO loomstack_private.context_signing_key
                            (key_id, key_material, active)
                        VALUES (:key_id, :key_material, TRUE)
                        """
                    ),
                    {"key_id": str(uuid4()), "key_material": key_bytes},
                )

            final_keys = connection.execute(
                text(
                    """
                    SELECT key_material
                    FROM loomstack_private.context_signing_key
                    WHERE active
                    """
                )
            ).scalars().all()
            if len(final_keys) != 1 or not hmac.compare_digest(
                bytes(final_keys[0]), key_bytes
            ):
                raise RuntimeError("Exactly one matching active key was not available.")

            role_check = connection.execute(
                text(
                    """
                    SELECT NOT has_schema_privilege(
                               'loomstack_app', 'loomstack_private', 'USAGE'
                           )
                       AND NOT has_table_privilege(
                               'loomstack_app',
                               'loomstack_private.context_signing_key',
                               'SELECT'
                           )
                       AND NOT has_table_privilege(
                               'loomstack_app',
                               'loomstack_private.context_signing_key',
                               'INSERT'
                           )
                       AND NOT has_table_privilege(
                               'loomstack_app',
                               'loomstack_private.context_signing_key',
                               'UPDATE'
                           )
                       AND NOT has_table_privilege(
                               'loomstack_app',
                               'loomstack_private.context_signing_key',
                               'DELETE'
                           )
                       AND NOT has_table_privilege(
                               'loomstack_app',
                               'loomstack_private.context_signing_key',
                               'TRUNCATE'
                           )
                       AND has_function_privilege(
                               'loomstack_app',
                               'public.loomstack_context_is_valid()',
                               'EXECUTE'
                           )
                       AND NOT (SELECT rolsuper OR rolbypassrls
                                  FROM pg_roles WHERE rolname = 'loomstack_app')
                    """
                )
            ).scalar_one()
            if not role_check:
                raise RuntimeError("Application role key isolation failed verification.")
        stage = "restricted-role signed-context verification"
        _verify_application_signature(app_url, encoded_key)
        print(
            "One active key provisioned and verified through loomstack_app "
            "on the validation branch."
        )
        return 0
    except Exception as exc:
        print(
            f"Provisioning failed during {stage} ({type(exc).__name__}); "
            "secret and connection details were not logged."
        )
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
