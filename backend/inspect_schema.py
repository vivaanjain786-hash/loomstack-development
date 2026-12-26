import os
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import make_url

VALIDATION_DATABASE_URL = "LOOMSTACK_VALIDATION_DATABASE_URL"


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
    )

    inspector = inspect(engine)
    output = []

    tables = sorted(inspector.get_table_names(schema="public"))

    output.append(f"Total public tables: {len(tables)}\n")

    for table in tables:
        output.append(f"\n{'=' * 80}")
        output.append(f"TABLE: {table}")
        output.append("=" * 80)

        columns = inspector.get_columns(table, schema="public")
        primary_key = inspector.get_pk_constraint(table, schema="public")
        foreign_keys = inspector.get_foreign_keys(table, schema="public")
        unique_constraints = inspector.get_unique_constraints(table, schema="public")

        output.append("\nCOLUMNS:")
        for column in columns:
            output.append(f"  {column['name']} | {column['type']} | nullable={column['nullable']}")

        output.append(f"\nPRIMARY KEY: {primary_key.get('constrained_columns')}")

        output.append("\nFOREIGN KEYS:")
        for fk in foreign_keys:
            output.append(
                f"  {fk['constrained_columns']} -> {fk['referred_table']}{fk['referred_columns']}"
            )

        output.append("\nUNIQUE CONSTRAINTS:")
        for constraint in unique_constraints:
            output.append(f"  {constraint.get('column_names')}")

    engine.dispose()

    report_path = Path("schema_inventory.txt")
    report_path.write_text(
        "\n".join(output),
        encoding="utf-8",
    )

    print(f"Inventory generated: {report_path.resolve()}")
    print(f"Tables inspected: {len(tables)}")


if __name__ == "__main__":
    main()
