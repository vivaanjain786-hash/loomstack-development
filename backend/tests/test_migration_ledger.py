import hashlib
from pathlib import Path

import pytest

from migrations.ledger import migration_action, migration_checksum, split_sql_statements


def test_ledger_checksum_is_sha256_of_committed_source(tmp_path: Path):
    source = tmp_path / "migration.sql"
    source.write_bytes(b"SELECT 1;\n")

    assert migration_checksum(source) == hashlib.sha256(source.read_bytes()).hexdigest()


def test_migration_action_applies_new_and_skips_matching_source():
    assert migration_action(None, "a" * 64) == "apply"
    assert migration_action("a" * 64, "a" * 64) == "skip"


def test_migration_action_rejects_a_changed_source_checksum():
    with pytest.raises(ValueError, match="differs from the committed source"):
        migration_action("a" * 64, "b" * 64)


def test_sql_splitter_preserves_semicolons_inside_strings_and_dollar_blocks():
    statements = split_sql_statements(
        """-- migration heading;
        BEGIN;
        SELECT 'a;''b';
        DO $body$ BEGIN PERFORM 'inside;body'; END; $body$;
        COMMIT;
        """
    )

    assert statements == [
        "SELECT 'a;''b'",
        "DO $body$ BEGIN PERFORM 'inside;body'; END; $body$",
    ]


def test_sql_splitter_rejects_unterminated_dollar_quote():
    with pytest.raises(ValueError, match="unterminated"):
        split_sql_statements("DO $body$ BEGIN NULL; END;")
