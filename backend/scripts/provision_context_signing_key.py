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

from app.security.signed_context import decode_signing_key

PROJECT_ID = "round-sunset-88148264"
BRANCH_ID = "br-wandering-bar-bio3699x"
DATABASE_NAME = "neondb"


def main() -> int:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    provision_url = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    encoded_key = os.getenv("DATABASE_CONTEXT_SIGNING_KEY", "").strip()
    if not provision_url or not encoded_key:
        print(
            "Set LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL and "
            "DATABASE_CONTEXT_SIGNING_KEY in backend/.env."
        )
        return 2

    try:
        key_bytes = decode_signing_key(encoded_key)
    except ValueError:
        print("DATABASE_CONTEXT_SIGNING_KEY has an invalid format or length.")
        return 2

    try:
        url = make_url(provision_url)
    except Exception:
        print("The validation provisioning URL is invalid.")
        return 2
    if url.database != DATABASE_NAME:
        print("The provisioning URL must target the validation neondb database.")
        return 2
    if url.username == "loomstack_app":
        print("Use a privileged validation-only URL for provisioning, never for tests.")
        return 2

    engine = create_engine(provision_url, pool_pre_ping=True)
    try:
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
                    print("The configured key is already active on the validation branch.")
                    return 0
                print("A different active key exists; no changes were made.")
                return 2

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
        print("Signing key provisioned on the verified Neon validation branch.")
        return 0
    except Exception:
        print("Provisioning failed; secret and connection details were not logged.")
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
