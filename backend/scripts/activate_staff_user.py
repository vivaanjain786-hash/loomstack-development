"""Secure local CLI script for activating an explicitly selected validation staff user.

Safety guarantees:
  - Strictly verifies Neon project=round-sunset-88148264,
    branch=br-wandering-bar-bio3699x, database=neondb.
  - REFUSES production or any non-validation branch.
  - Uses restricted `LOOMSTACK_VALIDATION_MIGRATOR_URL` (never neondb_owner unless
    none configured? NO — strictly requires loomstack_migrator!).
  - Prompts for passwords ONLY via hidden getpass input (never CLI args or defaults).
  - Never logs or prints passwords, hashes, or database URLs.
  - Revokes existing active sessions and records an append-only audit event.

Usage examples (from repo root):
  List candidate validation accounts (no secrets):
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\activate_staff_user.py --list

  Activate an explicitly chosen staff account by setting a password interactively:
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\activate_staff_user.py --user-id <UUID>

  Issue a single-use expiring STAFF_ACTIVATION token (no password typed yet):
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\activate_staff_user.py \\
      --user-id <UUID> --issue-token
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.domain.auth_security import (  # noqa: E402
    generate_opaque_token,
    hash_password,
    hash_token,
    validate_password_strength,
)
from migrations.target_guard import (  # noqa: E402
    EXPECTED_DATABASE_NAME,
    EXPECTED_NEON_BRANCH_ID,
    EXPECTED_NEON_PROJECT_ID,
)

load_dotenv(BACKEND_ROOT / ".env", override=False)


def _connect_validation_migrator():
    raw = os.getenv("LOOMSTACK_VALIDATION_MIGRATOR_URL", "").strip()
    if not raw:
        raise RuntimeError(
            "LOOMSTACK_VALIDATION_MIGRATOR_URL is not configured in backend/.env."
        )
    url = make_url(raw)
    if url.drivername.lower() in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    if url.host and "-pooler." in url.host:
        url = url.set(host=url.host.replace("-pooler.", ".", 1))
    if url.username != "loomstack_migrator":
        raise RuntimeError(
            "activate_staff_user.py requires the restricted loomstack_migrator role."
        )
    return create_engine(url, pool_pre_ping=True)


def _verify_target(conn) -> None:
    target = (
        conn.execute(
            text(
                """
                SELECT current_database() AS db,
                       current_setting('neon.project_id', true) AS project_id,
                       current_setting('neon.branch_id', true) AS branch_id,
                       current_user AS role_name
                """
            )
        )
        .mappings()
        .one()
    )
    if (
        target["project_id"] != EXPECTED_NEON_PROJECT_ID
        or target["branch_id"] != EXPECTED_NEON_BRANCH_ID
        or target["db"] != EXPECTED_DATABASE_NAME
    ):
        raise RuntimeError(
            "Refusing to run: connected database is NOT the approved Neon validation branch."
        )
    if target["role_name"] != "loomstack_migrator":
        raise RuntimeError("Refusing to run with an unexpected database role.")


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    shown = local[:2] if len(local) > 2 else local[:1]
    return f"{shown}***@{domain}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safely activate a selected LoomStack Neon validation staff account."
    )
    parser.add_argument("--list", action="store_true", help="List validation accounts (no secrets)")
    parser.add_argument("--user-id", help="Explicit UUID of the validation user to activate")
    parser.add_argument("--email", help="Explicit email of the validation user to activate")
    parser.add_argument(
        "--issue-token",
        action="store_true",
        help="Issue a single-use expiring STAFF_ACTIVATION token instead of setting a password now",
    )
    parser.add_argument(
        "--ttl-hours",
        type=int,
        default=24,
        help="Expiry in hours when using --issue-token (1 to 168, default 24)",
    )
    parser.add_argument(
        "--force-password-change",
        action="store_true",
        help="Require the user to change password after first sign-in",
    )
    parser.add_argument(
        "--mark-email-verified",
        action="store_true",
        help="Explicitly mark email verified (validation branch only, operator attested)",
    )
    args = parser.parse_args(argv)

    engine = _connect_validation_migrator()
    try:
        if args.list:
            with engine.connect() as conn, conn.begin():
                _verify_target(conn)
                rows = (
                    conn.execute(
                        text(
                            """
                            SELECT u.user_id::text,
                                   u.email::text,
                                   u.full_name::text,
                                   u.status::text,
                                   (u.password_hash IS NOT NULL
                                    AND u.password_hash <> '') AS has_password,
                                   array_remove(
                                     array_agg(DISTINCT c.company_code), NULL
                                   ) AS companies,
                                   array_remove(array_agg(DISTINCT r.role_code), NULL) AS roles
                            FROM public.app_user u
                            LEFT JOIN public.user_company_access uca
                              ON uca.user_id = u.user_id
                             AND uca.access_status = 'ACTIVE'
                             AND uca.revoked_at IS NULL
                            LEFT JOIN public.company c ON c.company_id = uca.company_id
                            LEFT JOIN public.user_role ur
                              ON ur.user_id = u.user_id AND ur.revoked_at IS NULL
                            LEFT JOIN public.role r ON r.role_id = ur.role_id
                            GROUP BY u.user_id, u.email, u.full_name, u.status, u.password_hash
                            ORDER BY u.status, u.user_id
                            """
                        )
                    )
                    .mappings()
                    .all()
                )
            output = [
                {
                    "user_id": row["user_id"],
                    "email_masked": _mask_email(row["email"]),
                    "full_name": row["full_name"],
                    "status": row["status"],
                    "has_password": bool(row["has_password"]),
                    "companies": row["companies"],
                    "roles": row["roles"],
                }
                for row in rows
            ]
            print(
                json.dumps(
                    {
                        "ok": True,
                        "branch": EXPECTED_NEON_BRANCH_ID,
                        "users": output,
                    },
                    indent=2,
                )
            )
            return 0

        if bool(args.user_id) == bool(args.email):
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "Provide exactly one of --user-id or --email (or use --list).",
                    }
                )
            )
            return 2

        with engine.begin() as conn:
            _verify_target(conn)
            if args.user_id:
                target_id = UUID(args.user_id)
                user = (
                    conn.execute(
                        text(
                            "SELECT user_id, email::text, full_name::text, status::text "
                            "FROM public.app_user WHERE user_id = :uid"
                        ),
                        {"uid": target_id},
                    )
                    .mappings()
                    .one_or_none()
                )
            else:
                user = (
                    conn.execute(
                        text(
                            "SELECT user_id, email::text, full_name::text, status::text "
                            "FROM public.app_user WHERE lower(email::text) = :email"
                        ),
                        {"email": args.email.strip().lower()},
                    )
                    .mappings()
                    .one_or_none()
                )

            if user is None:
                print(json.dumps({"ok": False, "error": "User not found on validation branch."}))
                return 1
            if user["status"] in {"SUSPENDED", "DEACTIVATED"}:
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "error": (
                                f"Refusing to activate {user['status']} account "
                                "without explicit un-suspension."
                            ),
                        }
                    )
                )
                return 1

            print(
                f"Selected validation user: {user['user_id']} "
                f"({_mask_email(user['email'])}, status={user['status']})"
            )

            if args.issue_token:
                if not (1 <= args.ttl_hours <= 168):
                    raise RuntimeError("--ttl-hours must be between 1 and 168.")
                raw_token = generate_opaque_token(32)
                row = (
                    conn.execute(
                        text(
                            """
                            SELECT token_id, expires_at
                            FROM public.loomstack_auth_issue_action_token(
                              :uid, 'STAFF_ACTIVATION', :token_hash, :ttl,
                              NULL, :force_change, '{"source":"local_cli"}'::jsonb
                            )
                            """
                        ),
                        {
                            "uid": user["user_id"],
                            "token_hash": hash_token(raw_token),
                            "ttl": args.ttl_hours * 3600,
                            "force_change": bool(args.force_password_change),
                        },
                    )
                    .mappings()
                    .one()
                )
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "mode": "STAFF_ACTIVATION_TOKEN",
                            "user_id": str(user["user_id"]),
                            "token_id": str(row["token_id"]),
                            "expires_at": row["expires_at"].isoformat(),
                            "activation_token_shown_once": raw_token,
                        },
                        indent=2,
                    )
                )
                return 0

            pw1 = getpass.getpass("Enter new password (hidden): ")
            pw2 = getpass.getpass("Confirm new password (hidden): ")
            if pw1 != pw2:
                print(json.dumps({"ok": False, "error": "Passwords do not match. Aborted."}))
                return 2
            validate_password_strength(pw1)
            pw_hash = hash_password(pw1)
            del pw1, pw2

            conn.execute(
                text(
                    """
                    UPDATE public.app_user
                    SET password_hash = :pw_hash,
                        status = 'ACTIVE',
                        email_verified_at = CASE
                          WHEN :mark_ver THEN COALESCE(email_verified_at, now())
                          ELSE email_verified_at
                        END,
                        updated_at = now()
                    WHERE user_id = :uid
                    """
                ),
                {
                    "pw_hash": pw_hash,
                    "mark_ver": bool(args.mark_email_verified),
                    "uid": user["user_id"],
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.auth_user_security (
                      user_id, password_changed_at, must_change_password,
                      failed_login_attempts, locked_until, updated_at
                    )
                    VALUES (:uid, now(), :force_change, 0, NULL, now())
                    ON CONFLICT (user_id) DO UPDATE
                      SET password_changed_at = now(),
                          must_change_password = :force_change,
                          failed_login_attempts = 0,
                          locked_until = NULL,
                          updated_at = now()
                    """
                ),
                {"uid": user["user_id"], "force_change": bool(args.force_password_change)},
            )
            conn.execute(
                text(
                    "SELECT public.loomstack_auth_revoke_user_sessions("
                    ":uid, 'LOCAL_CLI_ACTIVATION', NULL)"
                ),
                {"uid": user["user_id"]},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.audit_event (
                      actor_user_id, company_id, action, entity_type, entity_id,
                      outcome, reason, before_after
                    )
                    VALUES (
                      :uid, NULL, 'AUTH_LOCAL_CLI_ACTIVATION', 'app_user', :uid,
                      'SUCCESS', 'VALIDATION_BRANCH_OPERATOR',
                      jsonb_build_object('force_password_change', :force_change)
                    )
                    """
                ),
                {"uid": user["user_id"], "force_change": bool(args.force_password_change)},
            )

        print(
            json.dumps(
                {
                    "ok": True,
                    "mode": "ACTIVATED",
                    "user_id": str(user["user_id"]),
                    "status": "ACTIVE",
                    "force_password_change": bool(args.force_password_change),
                    "email_verified_at_updated": bool(args.mark_email_verified),
                    "sessions_revoked": True,
                },
                indent=2,
            )
        )
        return 0
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
