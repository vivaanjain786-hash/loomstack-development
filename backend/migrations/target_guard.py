from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

VALIDATION_DATABASE_URL_ENV = "LOOMSTACK_VALIDATION_DATABASE_URL"
VALIDATION_MIGRATION_ROLE_ENV = "LOOMSTACK_VALIDATION_MIGRATION_ROLE"
EXPECTED_NEON_PROJECT_ID = "round-sunset-88148264"
EXPECTED_NEON_BRANCH_ID = "br-wandering-bar-bio3699x"
EXPECTED_DATABASE_NAME = "neondb"
RUNTIME_DATABASE_ROLE = "loomstack_app"
# Keep unset until the four legacy schema_migrations rows have source/checksum
# reconciliation and an approved, verified Alembic bridge revision.
RECONCILED_LEGACY_BASELINE_REVISION: str | None = None


def get_validation_database_url(environ: Mapping[str, str]) -> str:
    database_url = environ.get(VALIDATION_DATABASE_URL_ENV, "").strip()
    if not database_url:
        raise RuntimeError(
            f"{VALIDATION_DATABASE_URL_ENV} must be set; generic DATABASE_URL is not accepted."
        )
    return database_url


def get_validation_migration_role(environ: Mapping[str, str]) -> str:
    migration_role = environ.get(VALIDATION_MIGRATION_ROLE_ENV, "").strip()
    if not migration_role:
        raise RuntimeError(f"{VALIDATION_MIGRATION_ROLE_ENV} must be set.")
    if migration_role in {"neondb_owner", RUNTIME_DATABASE_ROLE}:
        raise RuntimeError(
            "The database owner and runtime role cannot be used as the migration role."
        )
    return migration_role


def validate_validation_url(database_url: str, expected_role: str) -> None:
    if expected_role in {"neondb_owner", RUNTIME_DATABASE_ROLE}:
        raise RuntimeError(
            "The database owner and runtime role cannot be used as the migration role."
        )
    try:
        parsed_url = make_url(database_url)
    except ArgumentError:
        raise RuntimeError("The validation database URL is invalid.") from None
    if parsed_url.database != EXPECTED_DATABASE_NAME:
        raise RuntimeError("The validation URL must select the approved database.")
    if parsed_url.username != expected_role:
        raise RuntimeError("The validation URL user does not match the approved migration role.")


def assert_validation_target(
    *,
    project_id: str | None,
    branch_id: str | None,
    database_name: str | None,
) -> None:
    if (
        project_id != EXPECTED_NEON_PROJECT_ID
        or branch_id != EXPECTED_NEON_BRANCH_ID
        or database_name != EXPECTED_DATABASE_NAME
    ):
        raise RuntimeError(
            "Alembic target identity does not match the approved Neon validation project, "
            "branch, and database."
        )


def assert_validation_role(
    *,
    current_user: str | None,
    session_user: str | None,
    can_login: bool | None,
    is_superuser: bool | None,
    bypasses_rls: bool | None,
    expected_role: str,
) -> None:
    if (
        expected_role in {"neondb_owner", RUNTIME_DATABASE_ROLE}
        or current_user != expected_role
        or session_user != expected_role
        or not can_login
        or is_superuser
        or bypasses_rls
    ):
        raise RuntimeError("The connected database role is not the approved restricted role.")


def assert_legacy_history_reconciled(
    *, legacy_history_exists: bool, adopted_baseline_revision: str | None
) -> None:
    if legacy_history_exists and not adopted_baseline_revision:
        raise RuntimeError(
            "Legacy schema_migrations history exists without a reconciled Alembic "
            "baseline; refusing to create a second migration history."
        )
