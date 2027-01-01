"""Read-only historical migration evidence audit.

Checksum and current-object evidence are not proof of historical execution.
The former automatic ledger backfill is disabled pending explicit independently
reviewed per-migration evidence. Existing ledger records are never changed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))
import migration_runner as mr  # noqa: E402
from audit_function_bodies import audit_function_bodies  # noqa: E402


def _extract_expected_objects(sql: str) -> dict[str, list[str]]:
    # Strip schema prefixes properly (handles loomstack_private.context_signing_key)
    tables = [
        m.group(1).lower()
        for m in re.finditer(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[a-z_0-9]+\.)?([a-z_0-9]+)", sql, re.I
        )
    ]
    views = [
        m.group(1).lower()
        for m in re.finditer(
            r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:public\.)?([a-z_0-9]+)", sql, re.I
        )
    ]
    funcs = [
        m.group(1).lower()
        for m in re.finditer(
            r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:public\.)?([a-z_0-9]+)", sql, re.I
        )
    ]
    triggers = [
        m.group(1).lower()
        for m in re.finditer(r"CREATE\s+TRIGGER\s+([a-z_0-9]+)", sql, re.I)
    ]
    # Skip dynamic format() policies inside DO $$ loops; verify literal policies.
    policies = [
        f"{m.group(2).lower()}.{m.group(1).lower()}"
        for m in re.finditer(
            r"CREATE\s+POLICY\s+([a-z_0-9]+)\s+ON\s+(?:public\.)?([a-z_0-9]+)(?!\s*%)", sql, re.I
        )
        if m.group(1).lower() != "%i" and m.group(2).lower() not in {"public", "loomstack_private"}
    ]
    return {
        "tables": sorted(set(tables)),
        "views": sorted(set(views)),
        "functions": sorted(set(funcs)),
        "triggers": sorted(set(triggers)),
        "policies": sorted(set(policies)),
    }


def reconcile(connection, entries, *, record_verified: bool = False) -> dict:
    if record_verified:
        raise RuntimeError(
            "Automatic history recording is disabled: object evidence is insufficient."
        )
    ledger = mr.read_ledger(connection)
    live_tables = set(
        connection.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname IN ('public','loomstack_private')"
            )
        ).scalars()
    )
    live_views = set(
        connection.execute(
            text("SELECT viewname FROM pg_views WHERE schemaname='public'")
        ).scalars()
    )
    live_funcs = set(
        connection.execute(
            text(
                "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='public'"
            )
        ).scalars()
    )
    live_triggers = set(
        connection.execute(
            text(
                "SELECT tgname FROM pg_trigger t JOIN pg_class cl ON cl.oid=t.tgrelid "
                "JOIN pg_namespace n ON n.oid=cl.relnamespace "
                "WHERE n.nspname='public' AND NOT t.tgisinternal"
            )
        ).scalars()
    )
    live_policies = set(
        connection.execute(
            text("SELECT tablename || '.' || policyname FROM pg_policies WHERE schemaname='public'")
        ).scalars()
    )

    counts: dict[str, int] = {}
    items = []

    sources = [
        (entry.migration_id, statement)
        for entry in entries
        for statement in mr.split_sql_statements(
            (REPO_ROOT / entry.path).read_text(encoding="utf-8")
        )
    ]
    live_function_rows = connection.execute(text(
        "SELECT n.nspname AS schema, p.proname AS name, "
        "pg_get_function_identity_arguments(p.oid) AS args, p.prosrc AS body "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
        "WHERE n.nspname='public'"
    )).mappings().all()
    function_evidence = audit_function_bodies(sources, live_function_rows)

    for entry in entries:
        stored = ledger.get(entry.migration_id)
        sql = (REPO_ROOT / entry.path).read_text(encoding="utf-8")
        exp = _extract_expected_objects(sql)
        missing = {
            "tables": [x for x in exp["tables"] if x not in live_tables],
            "views": [x for x in exp["views"] if x not in live_views],
            "functions": [x for x in exp["functions"] if x not in live_funcs],
            "triggers": [x for x in exp["triggers"] if x not in live_triggers],
            "policies": [x for x in exp["policies"] if x not in live_policies],
        }
        has_missing = any(missing.values())
        if stored is not None:
            cls = "recorded-checksum-matched" if stored == entry.sha256 else "checksum-mismatch"
        else:
            cls = "unrecorded-review-required"
        # Absence may reflect intentional supersession; presence is never enough.
        evidence = function_evidence.get(entry.migration_id, [])
        counts[cls] = counts.get(cls, 0) + 1
        item = {
            "migration_id": entry.migration_id,
            "classification": cls,
            "function_evidence": evidence,
            "historical_execution_verified": False,
        }
        if has_missing:
            item["missing"] = {k: v for k, v in missing.items() if v}
        items.append(item)

    legacy = sorted(mid for mid in ledger if mid in mr.LEGACY_LEDGER_IDS)
    return {
        "ok": counts.get("checksum-mismatch", 0) == 0
        and counts.get("unrecorded-review-required", 0) == 0
        and not any(item.get("missing") for item in items)
        and not any(
            e["evidence"] in {"missing-or-ambiguous", "final-body-mismatch"}
            for evidence in function_evidence.values() for e in evidence
        ),
        "historical_execution_verified": False,
        "limitations": [
            "Function bodies compare final literal SQL definitions only.",
            "Object names are inventory evidence, not definition or historical execution proof.",
            "Constraints, indexes, grants, dynamic SQL, seed data and superseded effects "
            "require independently reviewed evidence before history can be certified.",
        ],
        "legacy_preserved": legacy,
        "counts": counts,
        "recorded_count": 0,
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    load_dotenv(BACKEND_ROOT / ".env", override=False)
    p = argparse.ArgumentParser()
    p.add_argument("--record-verified", action="store_true")
    p.add_argument("--report-out", type=Path, default=None)
    args = p.parse_args(argv)
    if args.record_verified:
        print(json.dumps({"ok": False, "error": "Automatic historical recording is disabled."}))
        return 2

    entries, _ = mr.validate_manifest(mr.DEFAULT_MANIFEST, REPO_ROOT)
    raw = os.getenv("LOOMSTACK_VALIDATION_MIGRATOR_URL", "").strip()
    if not raw:
        raw = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    if not raw:
        print(json.dumps({"ok": False, "error": "No validation URL configured."}))
        return 2

    from sqlalchemy import create_engine as _ce

    engine = _ce(mr._driver_url(raw, require_direct=True), pool_pre_ping=True)
    try:
        with engine.connect() as conn, conn.begin():
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            mr.assert_migration_authority(conn)
            report = reconcile(conn, entries, record_verified=False)
        text_out = json.dumps(report, indent=2)
        if args.report_out:
            args.report_out.write_text(text_out + "\n", encoding="utf-8")
        print(text_out)
        return 0 if report["ok"] else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
