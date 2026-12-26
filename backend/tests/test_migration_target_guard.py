import pytest

from migrations.target_guard import (
    EXPECTED_DATABASE_NAME,
    EXPECTED_NEON_BRANCH_ID,
    EXPECTED_NEON_PROJECT_ID,
    assert_legacy_history_reconciled,
    assert_validation_role,
    assert_validation_target,
    get_validation_database_url,
    get_validation_migration_role,
    validate_validation_url,
)


def test_validation_url_must_be_explicit_and_never_falls_back_to_database_url():
    with pytest.raises(RuntimeError, match="LOOMSTACK_VALIDATION_DATABASE_URL"):
        get_validation_database_url({"DATABASE_URL": "postgresql://parent-development-database"})


def test_explicit_validation_url_is_used():
    url = "postgresql+psycopg://loomstack_app:opaque@branch.example/neondb"

    assert get_validation_database_url({"LOOMSTACK_VALIDATION_DATABASE_URL": url}) == url


def test_generic_database_url_cannot_override_explicit_validation_url():
    validation_url = "postgresql+psycopg://loomstack_migrator:opaque@branch.example/neondb"
    values = {
        "DATABASE_URL": "postgresql://loomstack_app:opaque@parent.example/neondb",
        "LOOMSTACK_VALIDATION_DATABASE_URL": validation_url,
    }

    assert get_validation_database_url(values) == validation_url


def test_migration_role_must_be_explicit_and_owner_is_rejected():
    with pytest.raises(RuntimeError, match="LOOMSTACK_VALIDATION_MIGRATION_ROLE"):
        get_validation_migration_role({})
    with pytest.raises(RuntimeError, match="database owner"):
        get_validation_migration_role({"LOOMSTACK_VALIDATION_MIGRATION_ROLE": "neondb_owner"})
    with pytest.raises(RuntimeError, match="runtime role"):
        get_validation_migration_role({"LOOMSTACK_VALIDATION_MIGRATION_ROLE": "loomstack_app"})


@pytest.mark.parametrize(
    ("url", "expected_role"),
    [
        ("postgresql+psycopg://loomstack_migrator@branch.example/wrongdb", "loomstack_migrator"),
        ("postgresql+psycopg://loomstack_app@branch.example/neondb", "loomstack_migrator"),
        ("not-a-database-url", "loomstack_migrator"),
        ("postgresql+psycopg://neondb_owner@branch.example/neondb", "neondb_owner"),
        ("postgresql+psycopg://loomstack_app@branch.example/neondb", "loomstack_app"),
    ],
)
def test_validation_url_must_match_approved_database_and_migration_role(url, expected_role):
    with pytest.raises(RuntimeError):
        validate_validation_url(url, expected_role)


def test_confirmed_validation_project_branch_and_database_are_accepted():
    assert_validation_target(
        project_id=EXPECTED_NEON_PROJECT_ID,
        branch_id=EXPECTED_NEON_BRANCH_ID,
        database_name=EXPECTED_DATABASE_NAME,
    )


@pytest.mark.parametrize(
    ("project_id", "branch_id", "database_name"),
    [
        ("wrong-project", EXPECTED_NEON_BRANCH_ID, EXPECTED_DATABASE_NAME),
        (EXPECTED_NEON_PROJECT_ID, "parent-development-branch", EXPECTED_DATABASE_NAME),
        (EXPECTED_NEON_PROJECT_ID, EXPECTED_NEON_BRANCH_ID, "wrong-database"),
        (None, EXPECTED_NEON_BRANCH_ID, EXPECTED_DATABASE_NAME),
        (EXPECTED_NEON_PROJECT_ID, None, EXPECTED_DATABASE_NAME),
        (EXPECTED_NEON_PROJECT_ID, EXPECTED_NEON_BRANCH_ID, None),
    ],
)
def test_any_missing_or_mismatched_target_identity_is_rejected(
    project_id, branch_id, database_name
):
    with pytest.raises(RuntimeError, match="does not match"):
        assert_validation_target(
            project_id=project_id,
            branch_id=branch_id,
            database_name=database_name,
        )


def test_existing_legacy_history_blocks_a_second_unreconciled_alembic_history():
    with pytest.raises(RuntimeError, match="second migration history"):
        assert_legacy_history_reconciled(
            legacy_history_exists=True,
            adopted_baseline_revision=None,
        )


def test_fresh_database_without_legacy_history_can_start_alembic_history():
    assert_legacy_history_reconciled(
        legacy_history_exists=False,
        adopted_baseline_revision=None,
    )


def test_reconciled_alembic_baseline_allows_following_revisions():
    assert_legacy_history_reconciled(
        legacy_history_exists=True,
        adopted_baseline_revision="0004_db02_db09_integrity_hardening",
    )


def test_approved_restricted_migration_role_is_accepted():
    assert_validation_role(
        current_user="loomstack_migrator",
        session_user="loomstack_migrator",
        can_login=True,
        is_superuser=False,
        bypasses_rls=False,
        expected_role="loomstack_migrator",
    )


@pytest.mark.parametrize(
    ("current_user", "session_user", "can_login", "is_superuser", "bypasses_rls"),
    [
        ("neondb_owner", "neondb_owner", True, False, False),
        ("loomstack_app", "loomstack_migrator", True, False, False),
        ("loomstack_migrator", "loomstack_migrator", False, False, False),
        ("loomstack_migrator", "loomstack_migrator", True, True, False),
        ("loomstack_migrator", "loomstack_migrator", True, False, True),
        (None, "loomstack_migrator", None, None, None),
    ],
)
def test_unapproved_or_unverifiable_database_role_is_rejected(
    current_user, session_user, can_login, is_superuser, bypasses_rls
):
    with pytest.raises(RuntimeError, match="not the approved restricted role"):
        assert_validation_role(
            current_user=current_user,
            session_user=session_user,
            can_login=can_login,
            is_superuser=is_superuser,
            bypasses_rls=bypasses_rls,
            expected_role="loomstack_migrator",
        )
