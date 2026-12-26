import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from migrations.target_guard import (
    RECONCILED_LEGACY_BASELINE_REVISION,
    assert_legacy_history_reconciled,
    assert_validation_role,
    assert_validation_target,
    get_validation_database_url,
    get_validation_migration_role,
    validate_validation_url,
)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

database_url = get_validation_database_url(os.environ)
migration_role = get_validation_migration_role(os.environ)
validate_validation_url(database_url, migration_role)
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

# Import reviewed model metadata here once schema reconciliation is complete.
target_metadata = None


def run_migrations_offline():
    raise RuntimeError(
        "Offline Alembic execution is disabled because the Neon target cannot be verified."
    )


def run_migrations_online():
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        target = (
            connection.execute(
                text(
                    """
                SELECT current_database() AS database_name,
                       current_setting('neon.project_id', true) AS project_id,
                       current_setting('neon.branch_id', true) AS branch_id,
                       current_user AS current_user,
                       session_user AS session_user,
                       COALESCE(role.rolcanlogin, false) AS can_login,
                       COALESCE(role.rolsuper, false) AS is_superuser,
                       COALESCE(role.rolbypassrls, false) AS bypasses_rls
                FROM (SELECT 1) AS singleton
                LEFT JOIN pg_roles AS role ON role.rolname = current_user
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
        assert_validation_role(
            current_user=target["current_user"],
            session_user=target["session_user"],
            can_login=target["can_login"],
            is_superuser=target["is_superuser"],
            bypasses_rls=target["bypasses_rls"],
            expected_role=migration_role,
        )
        legacy_history_exists = connection.execute(
            text("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
        ).scalar_one()
        assert_legacy_history_reconciled(
            legacy_history_exists=legacy_history_exists,
            adopted_baseline_revision=RECONCILED_LEGACY_BASELINE_REVISION,
        )
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
