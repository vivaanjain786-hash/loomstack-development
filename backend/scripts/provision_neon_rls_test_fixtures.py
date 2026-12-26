"""Create synthetic, validation-only fixtures for the seven Neon RLS tests.

The script uses only fresh UUIDs and synthetic tenant/company/user/account
records. It never updates or deletes rows. Test IDs are appended to backend/.env
only after the database transaction commits.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values, load_dotenv
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.provision_context_signing_key import (
    BRANCH_ID,
    DATABASE_NAME,
    PROJECT_ID,
    _driver_url,
)

FIXTURE_NAMES = (
    "USER_ID",
    "TENANT_ID",
    "COMPANY_ID",
    "OTHER_COMPANY_ID",
    "REVOKED_COMPANY_USER_ID",
    "REVOKED_COMPANY_TENANT_ID",
    "REVOKED_COMPANY_ID",
    "ACCOUNT_ID",
    "OTHER_ACCOUNT_ID",
    "REVOKED_USER_ID",
    "REVOKED_ACCOUNT_ID",
)


def _fixture_env_name(name: str) -> str:
    return f"LOOMSTACK_RLS_TEST_{name}"


def _ensure_fixture_ids_are_unconfigured(env_path: Path) -> None:
    local_values = dotenv_values(env_path) if env_path.exists() else {}
    already_set = [
        name
        for name in FIXTURE_NAMES
        if os.getenv(_fixture_env_name(name), "").strip()
        or str(local_values.get(_fixture_env_name(name)) or "").strip()
    ]
    if already_set:
        raise RuntimeError(
            "Fixture variables are already set; refusing to replace them. "
            "Review the existing synthetic fixture setup first."
        )


def _verify_target(connection) -> None:
    target = connection.execute(
        text(
            """
            SELECT current_database() AS database_name,
                   current_setting('neon.project_id', true) AS project_id,
                   current_setting('neon.branch_id', true) AS branch_id,
                   has_table_privilege(
                       current_user, 'public.app_user', 'INSERT'
                   ) AS can_insert_fixture
            """
        )
    ).mappings().one()
    if (
        target["database_name"] != DATABASE_NAME
        or target["project_id"] != PROJECT_ID
        or target["branch_id"] != BRANCH_ID
        or not target["can_insert_fixture"]
    ):
        raise RuntimeError("Target identity or fixture insertion privilege check failed.")


def _insert_user(connection, user_id: str, email: str, name: str) -> None:
    exists = connection.execute(
        text("SELECT EXISTS (SELECT 1 FROM public.app_user WHERE user_id=:id OR email=:email)"),
        {"id": user_id, "email": email},
    ).scalar_one()
    if exists:
        raise RuntimeError("A generated synthetic user ID or email already exists.")
    connection.execute(
        text(
            """
            INSERT INTO public.app_user (user_id, full_name, email, status)
            VALUES (:id, :name, :email, 'ACTIVE')
            """
        ),
        {"id": user_id, "name": name, "email": email},
    )


def _insert_tenant(connection, tenant_id: str, code: str, name: str) -> None:
    exists = connection.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM public.tenant "
            "WHERE tenant_id=:id OR tenant_code=:code)"
        ),
        {"id": tenant_id, "code": code},
    ).scalar_one()
    if exists:
        raise RuntimeError("A generated synthetic tenant ID or code already exists.")
    connection.execute(
        text(
            """
            INSERT INTO public.tenant (tenant_id, tenant_code, tenant_name, status)
            VALUES (:id, :code, :name, 'ACTIVE')
            """
        ),
        {"id": tenant_id, "code": code, "name": name},
    )


def _insert_company(connection, company_id: str, tenant_id: str, code: str) -> None:
    exists = connection.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM public.company "
            "WHERE company_id=:id OR company_code=:code)"
        ),
        {"id": company_id, "code": code},
    ).scalar_one()
    if exists:
        raise RuntimeError("A generated synthetic company ID or code already exists.")
    connection.execute(
        text(
            """
            INSERT INTO public.company (company_id, company_code, display_name, tenant_id, status)
            VALUES (:id, :code, :name, :tenant_id, 'ACTIVE')
            """
        ),
        {
            "id": company_id,
            "code": code,
            "name": f"Synthetic RLS fixture {code}",
            "tenant_id": tenant_id,
        },
    )


def _append_fixture_ids(env_path: Path, fixture_ids: dict[str, str]) -> None:
    existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    lines = [
        f"{_fixture_env_name(name)}={fixture_ids[name]}" for name in FIXTURE_NAMES
    ]
    prefix = "" if not existing or existing.endswith(("\n", "\r")) else os.linesep
    with env_path.open("a", encoding="utf-8", newline="") as env_file:
        env_file.write(prefix + os.linesep.join(lines) + os.linesep)


def main() -> int:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    load_dotenv(env_path, override=False)
    provision_url = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    if not provision_url:
        print("Set LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL in backend/.env.")
        return 2

    try:
        _ensure_fixture_ids_are_unconfigured(env_path)
    except RuntimeError as exc:
        print(str(exc))
        return 2

    fixture_ids = {name: str(uuid4()) for name in FIXTURE_NAMES}
    identity_names = ("ACCOUNT_ID", "OTHER_ACCOUNT_ID", "REVOKED_ACCOUNT_ID")
    identity_ids = {name: str(uuid4()) for name in identity_names}
    suffix = uuid4().hex[:12].upper()
    active_tenant_code = f"RLS-T-{suffix}"
    revoked_tenant_code = f"RLS-R-{suffix}"
    active_company_code = f"RLS-A-{suffix}"
    other_company_code = f"RLS-O-{suffix}"
    revoked_company_code = f"RLS-V-{suffix}"

    engine = create_engine(_driver_url(provision_url), pool_pre_ping=True)
    try:
        with engine.begin() as connection:
            _verify_target(connection)
            for name in ("USER_ID", "REVOKED_COMPANY_USER_ID", "REVOKED_USER_ID"):
                user_id = fixture_ids[name]
                _insert_user(
                    connection,
                    user_id,
                    f"loomstack-rls-{user_id}@example.invalid",
                    f"Synthetic RLS test {user_id[:8]}",
                )

            _insert_tenant(
                connection,
                fixture_ids["TENANT_ID"],
                active_tenant_code,
                "Synthetic RLS fixture tenant",
            )
            _insert_tenant(
                connection,
                fixture_ids["REVOKED_COMPANY_TENANT_ID"],
                revoked_tenant_code,
                "Synthetic revoked-access fixture tenant",
            )
            _insert_company(
                connection,
                fixture_ids["COMPANY_ID"],
                fixture_ids["TENANT_ID"],
                active_company_code,
            )
            _insert_company(
                connection,
                fixture_ids["OTHER_COMPANY_ID"],
                fixture_ids["TENANT_ID"],
                other_company_code,
            )
            _insert_company(
                connection,
                fixture_ids["REVOKED_COMPANY_ID"],
                fixture_ids["REVOKED_COMPANY_TENANT_ID"],
                revoked_company_code,
            )

            connection.execute(
                text(
                    """
                    INSERT INTO public.tenant_user_access (tenant_id, user_id, access_status)
                    VALUES (:tenant_id, :user_id, 'ACTIVE'),
                           (:tenant_id, :revoked_user_id, 'ACTIVE')
                    """
                ),
                {
                    "tenant_id": fixture_ids["TENANT_ID"],
                    "user_id": fixture_ids["USER_ID"],
                    "revoked_user_id": fixture_ids["REVOKED_USER_ID"],
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO public.tenant_user_access (tenant_id, user_id, access_status)
                    VALUES (:tenant_id, :user_id, 'ACTIVE')
                    """
                ),
                {
                    "tenant_id": fixture_ids["REVOKED_COMPANY_TENANT_ID"],
                    "user_id": fixture_ids["REVOKED_COMPANY_USER_ID"],
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO public.user_company_access (user_id, company_id, access_status)
                    VALUES (:user_id, :company_id, 'ACTIVE')
                    """
                ),
                {
                    "user_id": fixture_ids["USER_ID"],
                    "company_id": fixture_ids["COMPANY_ID"],
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO public.user_company_access
                        (user_id, company_id, access_status, revoked_by, revoked_at, reason)
                    VALUES (:user_id, :company_id, 'REVOKED', :revoked_by, now(), :reason)
                    """
                ),
                {
                    "user_id": fixture_ids["REVOKED_COMPANY_USER_ID"],
                    "company_id": fixture_ids["REVOKED_COMPANY_ID"],
                    "revoked_by": fixture_ids["REVOKED_COMPANY_USER_ID"],
                    "reason": "Synthetic Neon RLS integration fixture",
                },
            )

            for name in identity_ids:
                customer_identity_id = identity_ids[name]
                identity_exists = connection.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM public.customer_identity "
                        "WHERE customer_identity_id=:id)"
                    ),
                    {"id": customer_identity_id},
                ).scalar_one()
                if identity_exists:
                    raise RuntimeError("A generated synthetic customer identity ID already exists.")
                connection.execute(
                    text(
                        """
                        INSERT INTO public.customer_identity
                            (customer_identity_id, display_name, gstin, identity_status)
                        VALUES (:id, :name, :gstin, 'UNVERIFIED')
                        """
                    ),
                    {
                        "id": customer_identity_id,
                        "name": f"Synthetic RLS customer {customer_identity_id[:8]}",
                        "gstin": f"RLS{customer_identity_id.replace('-', '')[:12].upper()}",
                    },
                )

            for account_name in ("ACCOUNT_ID", "OTHER_ACCOUNT_ID", "REVOKED_ACCOUNT_ID"):
                account_id = fixture_ids[account_name]
                account_exists = connection.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM public.customer_company_account "
                        "WHERE customer_account_id=:id)"
                    ),
                    {"id": account_id},
                ).scalar_one()
                if account_exists:
                    raise RuntimeError("A generated synthetic customer account ID already exists.")
                connection.execute(
                    text(
                        """
                        INSERT INTO public.customer_company_account
                            (customer_account_id, customer_identity_id, company_id,
                             account_status, portal_status)
                        VALUES (:account_id, :identity_id, :company_id, 'ACTIVE', 'ENABLED')
                        """
                    ),
                    {
                        "account_id": account_id,
                        "identity_id": identity_ids[account_name],
                        "company_id": fixture_ids["COMPANY_ID"],
                    },
                )

            connection.execute(
                text(
                    """
                    INSERT INTO public.customer_portal_membership
                        (user_id, customer_account_id, status)
                    VALUES (:user_id, :account_id, 'ACTIVE')
                    """
                ),
                {
                    "user_id": fixture_ids["USER_ID"],
                    "account_id": fixture_ids["ACCOUNT_ID"],
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO public.customer_portal_membership
                        (user_id, customer_account_id, status, revoked_at)
                    VALUES (:user_id, :account_id, 'REVOKED', now())
                    """
                ),
                {
                    "user_id": fixture_ids["REVOKED_USER_ID"],
                    "account_id": fixture_ids["REVOKED_ACCOUNT_ID"],
                },
            )

        _append_fixture_ids(env_path, fixture_ids)
        print("Synthetic RLS fixtures committed on the verified validation branch.")
        print("Fixture UUIDs were stored in backend/.env; no business records were used.")
        return 0
    except Exception as exc:
        print(
            f"Fixture provisioning failed ({type(exc).__name__}); "
            "no existing rows were updated or deleted."
        )
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
