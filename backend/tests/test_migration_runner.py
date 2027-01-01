"""Tests for the manifest-driven LoomStack SQL migration runner."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

import migration_runner as mr  # noqa: E402


def _make_manifest(tmp_path: Path, sql_files: dict[str, str], deps: dict[str, list[str]]):
    entries = []
    for mid, content in sql_files.items():
        rel = f"sql/{mid}.sql"
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        entries.append(
            {
                "migration_id": mid,
                "path": rel,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "depends_on": deps.get(mid, []),
                "category": "test",
                "mode": "apply",
                "description": mid,
                "replaces_functions": [],
                "creates_triggers": [],
            }
        )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({"manifest_version": 1, "migrations": entries, "non_executable_files": []}),
        encoding="utf-8",
    )
    return manifest_path


def test_real_repo_manifest_is_valid_and_detects_alphabetical_hazards():
    entries, warnings = mr.validate_manifest(mr.DEFAULT_MANIFEST, REPO_ROOT)
    assert len(entries) >= 44
    ids = [e.migration_id for e in entries]
    # Crucial dependency ordering verified:
    assert ids.index("20270101_invoice_control_guard") < ids.index(
        "20270101_accounting_reporting_and_helpers"
    )
    assert ids.index("20270101_subledger_due_date") < ids.index(
        "20270101_accounting_reporting_and_helpers"
    )
    assert ids.index("20270101_payment_note_queue") < ids.index(
        "20270101_payment_settlement_and_reversals"
    )
    assert ids.index("20270101_payment_note_queue") < ids.index(
        "20270101_credit_debit_notes_canonical"
    )
    assert ids.index("20270101_payment_settlement_and_reversals") < ids.index(
        "20270101_accounting_reporting_and_helpers"
    )
    assert ids.index("20270101_credit_debit_notes_canonical") < ids.index(
        "20270101_accounting_reporting_and_helpers"
    )
    assert ids.index("20270101_accounting_reporting_and_helpers") < ids.index(
        "20270101_operational_security_hardening"
    )
    # Alphabetical hazards are explicitly flagged so operators never sort by filename.
    assert any("20270101_accounting_reporting_and_helpers" in w for w in warnings)


def test_validate_rejects_checksum_mismatch(tmp_path):
    manifest_path = _make_manifest(tmp_path, {"m1": "SELECT 1;"}, {})
    (tmp_path / "sql" / "m1.sql").write_text("SELECT 2;", encoding="utf-8")
    with pytest.raises(mr.ManifestError, match="Checksum mismatch"):
        mr.validate_manifest(manifest_path, tmp_path, verify_untracked=False)


def test_validate_rejects_dependency_cycle(tmp_path):
    manifest_path = _make_manifest(
        tmp_path,
        {"a": "SELECT 1;", "b": "SELECT 2;"},
        {"a": ["b"], "b": ["a"]},
    )
    with pytest.raises(mr.ManifestError, match="cycle"):
        mr.validate_manifest(manifest_path, tmp_path, verify_untracked=False)


def test_validate_rejects_manifest_order_violation(tmp_path):
    manifest_path = _make_manifest(
        tmp_path,
        {"child": "SELECT 1;", "parent": "SELECT 2;"},
        {"child": ["parent"]},
    )
    with pytest.raises(mr.ManifestError, match="Manifest order violation"):
        mr.validate_manifest(manifest_path, tmp_path, verify_untracked=False)


def test_compute_status_preserves_legacy_rows_and_flags_mismatches(tmp_path):
    manifest_path = _make_manifest(tmp_path, {"m1": "SELECT 1;", "m2": "SELECT 2;"}, {})
    entries, _ = mr.validate_manifest(manifest_path, tmp_path, verify_untracked=False)
    report = mr.compute_status(
        entries,
        {
            "0001_db01_foundation": "placeholder",
            "m1": entries[0].sha256,
            "m2": "0" * 64,
        },
    )
    by_id = {r["migration_id"]: r["state"] for r in report}
    assert by_id["0001_db01_foundation"] == "legacy-preserved"
    assert by_id["m1"] == "applied-verified"
    assert by_id["m2"] == "checksum-mismatch"


def test_authority_guard_blocks_runtime_and_owner_and_non_validation_branch():
    def fake_conn(role, session_role, db, project, branch, is_super=False, bypass=False):
        conn = MagicMock()
        target_res = MagicMock()
        target_res.mappings.return_value.one.return_value = {
            "current_role": role,
            "session_role": session_role,
            "database_name": db,
            "project_id": project,
            "branch_id": branch,
            "is_super": is_super,
            "bypass_rls": bypass,
        }
        member_res = MagicMock()
        member_res.all.return_value = []
        conn.execute.side_effect = [target_res, member_res]
        return conn

    with pytest.raises(RuntimeError, match="Runtime role"):
        mr.assert_migration_authority(
            fake_conn(
                "loomstack_app",
                "loomstack_app",
                "neondb",
                mr.EXPECTED_NEON_PROJECT_ID,
                mr.EXPECTED_NEON_BRANCH_ID,
            )
        )
    with pytest.raises(RuntimeError, match="prohibited"):
        mr.assert_migration_authority(
            fake_conn(
                "neondb_owner",
                "neondb_owner",
                "neondb",
                mr.EXPECTED_NEON_PROJECT_ID,
                mr.EXPECTED_NEON_BRANCH_ID,
            )
        )
    with pytest.raises(RuntimeError, match="non-validation branch"):
        mr.assert_migration_authority(
            fake_conn("migrator", "migrator", "neondb", mr.EXPECTED_NEON_PROJECT_ID, "br-prod-999"),
            allow_isolated_db=True,
        )
    with pytest.raises(RuntimeError, match="SET ROLE"):
        mr.assert_migration_authority(
            fake_conn(
                "migrator",
                "other_user",
                "neondb",
                mr.EXPECTED_NEON_PROJECT_ID,
                mr.EXPECTED_NEON_BRANCH_ID,
            )
        )
    ok = mr.assert_migration_authority(
        fake_conn(
            "loomstack_migrator",
            "loomstack_migrator",
            "neondb",
            mr.EXPECTED_NEON_PROJECT_ID,
            mr.EXPECTED_NEON_BRANCH_ID,
        )
    )
    assert ok["current_role"] == "loomstack_migrator"


def test_apply_skips_applied_and_blocks_checksum_mismatch(tmp_path):
    manifest_path = _make_manifest(tmp_path, {"m1": "SELECT 1;", "m2": "SELECT 2;"}, {"m2": ["m1"]})
    entries, _ = mr.validate_manifest(manifest_path, tmp_path, verify_untracked=False)

    conn = MagicMock()
    target_result = MagicMock()
    target_result.mappings.return_value.one.return_value = {
        "current_role": "loomstack_migrator",
        "session_role": "loomstack_migrator",
        "database_name": "neondb",
        "project_id": mr.EXPECTED_NEON_PROJECT_ID,
        "branch_id": mr.EXPECTED_NEON_BRANCH_ID,
        "is_super": False,
        "bypass_rls": False,
    }
    member_res = MagicMock()
    member_res.all.return_value = []
    regclass_result = MagicMock()
    regclass_result.scalar_one.return_value = True
    ledger_rows = MagicMock()
    ledger_rows.all.return_value = [("m1", entries[0].sha256)]
    conn.execute.side_effect = [
        target_result,
        member_res,
        MagicMock(),  # advisory lock
        MagicMock(),  # create table if not exists
        regclass_result,
        ledger_rows,
        MagicMock(),  # insert m2 ledger row
    ]
    res = mr.apply_migrations(conn, entries, repo_root=tmp_path)
    assert res == [
        {"migration_id": "m1", "action": "skipped-already-applied"},
        {"migration_id": "m2", "action": "applied"},
    ]
    conn.exec_driver_sql.assert_called_once_with("SELECT 2")


def test_normalized_lf_checksum_matches_across_crlf_and_lf(tmp_path):
    from migrations.ledger import normalized_lf_checksum

    lf_file = tmp_path / "a_lf.sql"
    crlf_file = tmp_path / "a_crlf.sql"
    lf_file.write_bytes(b"SELECT 1;\nSELECT 2;\n")
    crlf_file.write_bytes(b"SELECT 1;\r\nSELECT 2;\r\n")
    assert normalized_lf_checksum(lf_file) == normalized_lf_checksum(crlf_file)
    assert hashlib.sha256(lf_file.read_bytes()).hexdigest() == normalized_lf_checksum(crlf_file)


def test_authority_guard_blocks_inherited_privileged_role():
    conn = MagicMock()
    target_res = MagicMock()
    target_res.mappings.return_value.one.return_value = {
        "current_role": "loomstack_migrator",
        "session_role": "loomstack_migrator",
        "database_name": "neondb",
        "project_id": mr.EXPECTED_NEON_PROJECT_ID,
        "branch_id": mr.EXPECTED_NEON_BRANCH_ID,
        "is_super": False,
        "bypass_rls": False,
    }
    member_res = MagicMock()
    member_res.all.return_value = [("neondb_owner",)]
    conn.execute.side_effect = [target_res, member_res]
    with pytest.raises(RuntimeError, match="privileged role"):
        mr.assert_migration_authority(conn)

