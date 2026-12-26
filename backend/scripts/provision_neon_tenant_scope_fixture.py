"""Create a synthetic company member who has no active tenant membership."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

from dotenv import dotenv_values, load_dotenv
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.provision_context_signing_key import (
    BRANCH_ID,
    DATABASE_NAME,
    PROJECT_ID,
    _driver_url,
)

ENV_NAME = "LOOMSTACK_RLS_TEST_NO_TENANT_USER_ID"


def main() -> int:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    load_dotenv(env_path, override=False)
    provision_url = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    company_id = os.getenv("LOOMSTACK_RLS_TEST_COMPANY_ID", "").strip()
    if not provision_url or not company_id:
        print("Provision URL and active synthetic company fixture are required.")
        return 2
    try:
        UUID(company_id)
    except ValueError:
        print("The configured synthetic company fixture ID is invalid.")
        return 2

    env_values = dotenv_values(env_path) if env_path.exists() else {}
    if os.getenv(ENV_NAME, "").strip() or str(env_values.get(ENV_NAME) or "").strip():
        print("The no-tenant fixture is already configured; refusing to replace it.")
        return 2

    user_id = str(uuid4())
    email = f"loomstack-rls-no-tenant-{user_id}@example.invalid"
    engine = create_engine(_driver_url(provision_url), pool_pre_ping=True)
    try:
        with engine.begin() as connection:
            target = connection.execute(
                text(
                    """
                    SELECT current_database() AS database_name,
                           current_setting('neon.project_id', true) AS project_id,
                           current_setting('neon.branch_id', true) AS branch_id,
                           has_table_privilege(current_user, 'public.app_user', 'INSERT')
                               AS can_insert_user,
                           has_table_privilege(
                               current_user, 'public.user_company_access', 'INSERT'
                           ) AS can_insert_company_access
                    """
                )
            ).mappings().one()
            if (
                target["database_name"] != DATABASE_NAME
                or target["project_id"] != PROJECT_ID
                or target["branch_id"] != BRANCH_ID
                or not target["can_insert_user"]
                or not target["can_insert_company_access"]
            ):
                raise RuntimeError("Target or fixture insert privilege check failed.")

            company_exists = connection.execute(
                text("SELECT EXISTS (SELECT 1 FROM public.company WHERE company_id=:company_id)"),
                {"company_id": company_id},
            ).scalar_one()
            user_exists = connection.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM public.app_user "
                    "WHERE user_id=:user_id OR email=:email)"
                ),
                {"user_id": user_id, "email": email},
            ).scalar_one()
            if not company_exists or user_exists:
                raise RuntimeError("Synthetic fixture preflight failed.")

            connection.execute(
                text(
                    """
                    INSERT INTO public.app_user (user_id, full_name, email, status)
                    VALUES (:user_id, :full_name, :email, 'ACTIVE')
                    """
                ),
                {
                    "user_id": user_id,
                    "full_name": f"Synthetic no-tenant RLS user {user_id[:8]}",
                    "email": email,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO public.user_company_access
                        (user_id, company_id, access_status)
                    VALUES (:user_id, :company_id, 'ACTIVE')
                    """
                ),
                {"user_id": user_id, "company_id": company_id},
            )

        prefix = "" if not env_path.exists() else "\n"
        with env_path.open("a", encoding="utf-8", newline="") as env_file:
            env_file.write(f"{prefix}{ENV_NAME}={user_id}\n")
        print("Synthetic active company user without tenant access was created.")
        print("Its UUID was stored in backend/.env; no existing rows were changed.")
        return 0
    except Exception as exc:
        print(f"Tenant-scope fixture provisioning failed ({type(exc).__name__}).")
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
