import os
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

VALIDATION_DATABASE_URL = "LOOMSTACK_VALIDATION_DATABASE_URL"

QUERIES = {
    "DATABASE ROLE": """
        SELECT current_user,
               r.rolsuper,
               r.rolbypassrls,
               r.rolcanlogin
        FROM pg_roles r
        WHERE r.rolname = current_user
    """,
    "TABLE SECURITY AND RLS": """
        SELECT c.relname AS table_name,
               c.relrowsecurity AS rls_enabled,
               c.relforcerowsecurity AS force_rls
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind IN ('r', 'p')
        ORDER BY c.relname
    """,
    "RLS POLICIES": """
        SELECT tablename, policyname, permissive,
               roles, cmd, qual, with_check
        FROM pg_policies
        WHERE schemaname = 'public'
        ORDER BY tablename, policyname
    """,
    "INDEXES": """
        SELECT tablename, indexname, indexdef
        FROM pg_indexes
        WHERE schemaname = 'public'
        ORDER BY tablename, indexname
    """,
    "CHECK CONSTRAINTS": """
        SELECT conrelid::regclass AS table_name,
               conname, pg_get_constraintdef(oid) AS definition
        FROM pg_constraint
        WHERE contype = 'c'
          AND connamespace = 'public'::regnamespace
        ORDER BY conrelid::regclass::text, conname
    """,
    "ALL FOREIGN KEY AND UNIQUE CONSTRAINTS": """
        SELECT conrelid::regclass AS table_name,
               conname,
               CASE contype
                   WHEN 'f' THEN 'FOREIGN KEY'
                   WHEN 'u' THEN 'UNIQUE'
                   WHEN 'p' THEN 'PRIMARY KEY'
                   ELSE contype::text
               END AS constraint_type,
               pg_get_constraintdef(oid) AS definition,
               convalidated AS validated
        FROM pg_constraint
        WHERE connamespace = 'public'::regnamespace
        ORDER BY conrelid::regclass::text, conname
    """,
    "TRIGGERS": """
        SELECT event_object_table AS table_name,
               trigger_name,
               event_manipulation,
               action_timing,
               action_statement
        FROM information_schema.triggers
        WHERE trigger_schema = 'public'
        ORDER BY event_object_table, trigger_name
    """,
    "DATABASE FUNCTIONS": """
        SELECT p.proname AS function_name,
               pg_get_function_identity_arguments(p.oid) AS arguments,
               pg_get_function_result(p.oid) AS result_type,
               l.lanname AS language,
               p.prosecdef AS security_definer,
               pg_get_userbyid(p.proowner) AS owner
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        JOIN pg_language l ON l.oid = p.prolang
        WHERE n.nspname = 'public'
        ORDER BY p.proname
    """,
    "TABLE PRIVILEGES": """
        SELECT grantee, table_name, privilege_type, is_grantable
        FROM information_schema.role_table_grants
        WHERE table_schema = 'public'
        ORDER BY table_name, grantee, privilege_type
    """,
    "SEQUENCE PRIVILEGES": """
        SELECT grantee, object_name, privilege_type, is_grantable
        FROM information_schema.role_usage_grants
        WHERE object_schema = 'public'
          AND object_type = 'SEQUENCE'
        ORDER BY object_name, grantee
    """,
    "MIGRATION HISTORY": """
        SELECT migration_id, description,
               checksum_sha256, applied_at, applied_by
        FROM public.schema_migrations
        ORDER BY applied_at, migration_id
    """,
}


def main():
    database_url = os.getenv(VALIDATION_DATABASE_URL, "").strip()
    if not database_url:
        raise RuntimeError(
            f"{VALIDATION_DATABASE_URL} is required; generic DATABASE_URL is not accepted."
        )
    parsed_url = make_url(database_url)
    if parsed_url.database != "neondb":
        raise RuntimeError("The validation URL must select database neondb.")
    if parsed_url.username == "neondb_owner":
        raise RuntimeError("neondb_owner is not approved for validation inspection.")

    engine = create_engine(
        parsed_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 10},
    )

    lines = [
        "LOOMSTACK DATABASE SECURITY INSPECTION",
        "READ-ONLY REPORT",
        "=" * 80,
    ]

    try:
        with engine.connect() as connection:
            with connection.begin():
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")

                for section, query in QUERIES.items():
                    lines.extend(
                        [
                            "",
                            "=" * 80,
                            section,
                            "=" * 80,
                        ]
                    )

                    try:
                        result = connection.execute(text(query))
                        rows = result.fetchall()
                        columns = result.keys()

                        lines.append(f"Rows: {len(rows)}")

                        for row in rows:
                            lines.append(
                                " | ".join(
                                    f"{column}={value}"
                                    for column, value in zip(columns, row, strict=True)
                                )
                            )

                        if not rows:
                            lines.append("No records found.")

                    except Exception as exc:
                        lines.append(f"INSPECTION ERROR: {type(exc).__name__}: {exc}")

        report = Path("db_security_inventory.txt")
        report.write_text("\n".join(lines), encoding="utf-8")

        print("Inspection completed.")
        print(f"Report: {report.resolve()}")
        print(f"Sections inspected: {len(QUERIES)}")

    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
