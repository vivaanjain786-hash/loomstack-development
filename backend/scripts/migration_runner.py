"""Explicit manifest-driven SQL migration runner for LoomStack.

Supports:
  - validate   : verify manifest structure, topological order, SHA-256 checksums,
                 and untracked SQL files (offline, read-only).
  - status     : compare manifest against public.schema_migrations (read-only),
                 preserving legacy rows without fabricating checksums.
  - dry-run    : print exact ordered execution plan after checksum & target checks.
  - apply      : transactionally apply pending migrations under advisory lock.
  - reconcile  : record already-applied migrations ONLY after explicit schema checks.

Never executes SQL alphabetically, never deletes or rewrites legacy ledger rows,
and refuses runtime role (loomstack_app) or database owner (neondb_owner) unless
explicitly overridden for an isolated non-Neon replay database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, make_url

ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "docs" / "database" / "migration_manifest.json"
LEGACY_LEDGER_IDS = frozenset(
    {
        "0001_db01_foundation",
        "0002_db01_integrity_and_permissions",
        "0003_db02_to_db09_core",
        "0004_db02_db09_integrity_hardening",
    }
)
ADVISORY_LOCK_KEY = "loomstack_schema_migrations"

sys.path.insert(0, str(BACKEND_ROOT))
from migrations.ledger import migration_action, migration_checksum, split_sql_statements  # noqa: E402
from migrations.target_guard import (  # noqa: E402
    EXPECTED_DATABASE_NAME,
    EXPECTED_NEON_BRANCH_ID,
    EXPECTED_NEON_PROJECT_ID,
    RUNTIME_DATABASE_ROLE,
)

PROHIBITED_MIGRATION_ROLES = frozenset({"neondb_owner", RUNTIME_DATABASE_ROLE})


@dataclass(frozen=True)
class ManifestEntry:
    migration_id: str
    path: str
    sha256: str
    depends_on: tuple[str, ...]
    category: str
    mode: str
    description: str
    replaces_functions: tuple[str, ...]
    creates_triggers: tuple[str, ...]


class ManifestError(ValueError):
    """Raised when the migration manifest fails validation."""


def _driver_url(raw_url: str, *, require_direct: bool = False):
    url = make_url(raw_url)
    if url.drivername.lower() in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    if require_direct and url.host and "-pooler." in url.host:
        url = url.set(host=url.host.replace("-pooler.", ".", 1))
    return url


def load_manifest(manifest_path: Path = DEFAULT_MANIFEST) -> dict[str, Any]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("manifest_version") != 1:
        raise ManifestError("Unsupported or invalid migration manifest version.")
    if not isinstance(data.get("migrations"), list) or not data["migrations"]:
        raise ManifestError("Manifest must contain a non-empty migrations list.")
    return data


def parse_entries(manifest: dict[str, Any]) -> list[ManifestEntry]:
    entries: list[ManifestEntry] = []
    seen_ids: set[str] = set()
    seen_paths: set[str] = set()
    for raw in manifest["migrations"]:
        mid = str(raw["migration_id"]).strip()
        rel_path = str(raw["path"]).strip().replace("\\", "/")
        sha = str(raw["sha256"]).strip().lower()
        mode = str(raw.get("mode", "apply")).strip()
        if not mid or mid in seen_ids:
            raise ManifestError(f"Duplicate or empty migration_id: {mid!r}")
        if not rel_path or rel_path in seen_paths:
            raise ManifestError(f"Duplicate or empty migration path: {rel_path!r}")
        if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
            raise ManifestError(f"Invalid SHA-256 checksum for {mid}: {sha!r}")
        if mode not in {"apply", "record-existing", "manual-only"}:
            raise ManifestError(f"Invalid migration mode for {mid}: {mode!r}")
        seen_ids.add(mid)
        seen_paths.add(rel_path)
        entries.append(
            ManifestEntry(
                migration_id=mid,
                path=rel_path,
                sha256=sha,
                depends_on=tuple(raw.get("depends_on", ())),
                category=str(raw.get("category", "general")),
                mode=mode,
                description=str(raw.get("description", mid)),
                replaces_functions=tuple(raw.get("replaces_functions", ())),
                creates_triggers=tuple(raw.get("creates_triggers", ())),
            )
        )
    return entries


def topological_order(entries: list[ManifestEntry]) -> list[ManifestEntry]:
    by_id = {entry.migration_id: entry for entry in entries}
    for entry in entries:
        for dep in entry.depends_on:
            if dep not in by_id:
                raise ManifestError(
                    f"Migration {entry.migration_id} depends on unknown migration {dep!r}."
                )

    indegree = {entry.migration_id: 0 for entry in entries}
    dependents: dict[str, list[str]] = {entry.migration_id: [] for entry in entries}
    for entry in entries:
        for dep in entry.depends_on:
            dependents[dep].append(entry.migration_id)
            indegree[entry.migration_id] += 1

    # Preserve manifest declaration order as deterministic tie-breaker.
    position = {entry.migration_id: idx for idx, entry in enumerate(entries)}
    ready = deque(sorted((mid for mid, deg in indegree.items() if deg == 0), key=position.get))
    ordered: list[ManifestEntry] = []
    while ready:
        current = ready.popleft()
        ordered.append(by_id[current])
        next_items = []
        for child in dependents[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                next_items.append(child)
        for child in sorted(next_items, key=position.get):
            ready.append(child)

    if len(ordered) != len(entries):
        remaining = sorted(mid for mid, deg in indegree.items() if deg > 0)
        raise ManifestError(f"Dependency cycle detected among migrations: {remaining}")
    return ordered


def validate_manifest(
    manifest_path: Path = DEFAULT_MANIFEST,
    repo_root: Path = ROOT,
    *,
    verify_untracked: bool = True,
) -> tuple[list[ManifestEntry], list[str]]:
    manifest = load_manifest(manifest_path)
    entries = parse_entries(manifest)
    ordered = topological_order(entries)
    warnings: list[str] = []

    for entry in ordered:
        file_path = repo_root / entry.path
        if not file_path.is_file():
            raise ManifestError(f"Missing migration file for {entry.migration_id}: {entry.path}")
        actual_sha = migration_checksum(file_path)
        if actual_sha != entry.sha256:
            raise ManifestError(
                f"Checksum mismatch for {entry.migration_id}: "
                f"manifest={entry.sha256}, actual={actual_sha}"
            )

    # Confirm manifest declaration order itself satisfies every dependency.
    decl_index = {entry.migration_id: idx for idx, entry in enumerate(entries)}
    for entry in entries:
        for dep in entry.depends_on:
            if decl_index[dep] >= decl_index[entry.migration_id]:
                raise ManifestError(
                    f"Manifest order violation: {entry.migration_id} "
                    f"appears before dependency {dep}"
                )

    # Flag alphabetical order hazards so operators never run glob-sorted SQL.
    alpha_index = {
        entry.migration_id: idx
        for idx, entry in enumerate(sorted(entries, key=lambda e: Path(e.path).name))
    }
    by_id = {e.migration_id: e for e in entries}
    for entry in entries:
        for dep in entry.depends_on:
            if (
                Path(entry.path).parent == Path(by_id[dep].path).parent
                and alpha_index[dep] >= alpha_index[entry.migration_id]
            ):
                warnings.append(
                    f"Alphabetical-order hazard: {entry.migration_id} sorts before dependency {dep}"
                )

    if verify_untracked:
        non_exec = {
            str(p).replace("\\", "/") for p in manifest.get("non_executable_files", [])
        }
        tracked = {entry.path for entry in entries}
        sql_dirs = (
            repo_root / "docs" / "database",
            repo_root / "backend" / "migrations" / "drafts",
        )
        for sql_dir in sql_dirs:
            if not sql_dir.is_dir():
                continue
            for candidate in sorted(sql_dir.glob("*.sql")):
                rel = candidate.relative_to(repo_root).as_posix()
                if rel not in tracked and rel not in non_exec:
                    raise ManifestError(f"Untracked SQL file found outside manifest: {rel}")

    return ordered, warnings


def assert_migration_authority(
    connection: Connection,
    *,
    allow_isolated_db: bool = False,
    allow_owner_on_isolated: bool = False,
) -> dict[str, Any]:
    row = (
        connection.execute(
            text(
                """
                SELECT current_user AS current_role,
                       session_user AS session_role,
                       current_database() AS database_name,
                       current_setting('neon.project_id', true) AS project_id,
                       current_setting('neon.branch_id', true) AS branch_id,
                       (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS is_super,
                       (SELECT rolbypassrls FROM pg_roles
                         WHERE rolname = current_user) AS bypass_rls
                """
            )
        )
        .mappings()
        .one()
    )
    role = row["current_role"]
    if role == RUNTIME_DATABASE_ROLE:
        raise RuntimeError(f"Runtime role {RUNTIME_DATABASE_ROLE} cannot execute migrations.")
    if role != row["session_role"]:
        raise RuntimeError("SET ROLE migration execution is prohibited.")

    is_neon_validation = (
        row["project_id"] == EXPECTED_NEON_PROJECT_ID
        and row["branch_id"] == EXPECTED_NEON_BRANCH_ID
        and row["database_name"] == EXPECTED_DATABASE_NAME
    )

    if is_neon_validation:
        if role in PROHIBITED_MIGRATION_ROLES:
            raise RuntimeError(f"Role {role!r} is prohibited on the Neon validation branch.")
        if row["is_super"] or row["bypass_rls"]:
            raise RuntimeError("Superuser/BYPASSRLS roles are prohibited on Neon validation.")
        priv_memberships = connection.execute(
            text(
                """
                SELECT r.rolname
                FROM pg_auth_members am
                JOIN pg_roles r ON r.oid = am.roleid
                JOIN pg_roles m ON m.oid = am.member
                WHERE m.rolname = :role
                  AND r.rolname IN ('neondb_owner', 'neon_superuser', 'cloud_admin')
                """
            ),
            {"role": role},
        ).all()
        if priv_memberships:
            names = [m[0] for m in priv_memberships]
            raise RuntimeError(
                f"Migration role {role!r} must not inherit privileged roles: {names}"
            )
    elif allow_isolated_db:
        if (
            row["project_id"] == EXPECTED_NEON_PROJECT_ID
            and row["branch_id"] != EXPECTED_NEON_BRANCH_ID
        ):
            raise RuntimeError(
                "Refusing to run migrations against a non-validation branch of the Neon project "
                "(production/development protection)."
            )
        if role == "neondb_owner" and not allow_owner_on_isolated:
            raise RuntimeError("neondb_owner is prohibited without explicit isolated-db override.")
    else:
        raise RuntimeError(
            "Connected database does not match the approved Neon validation target "
            "(project/branch/database). Use --allow-isolated-db for an isolated empty replay DB."
        )

    return dict(row)


def read_ledger(connection: Connection) -> dict[str, str]:
    exists = connection.execute(
        text("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
    ).scalar_one()
    if not exists:
        return {}
    rows = connection.execute(
        text("SELECT migration_id, checksum_sha256 FROM public.schema_migrations")
    ).all()
    return {str(mid): str(chk).strip() for mid, chk in rows}


def compute_status(
    entries: list[ManifestEntry], ledger: dict[str, str]
) -> list[dict[str, str | None]]:
    report: list[dict[str, str | None]] = []
    manifest_ids = {entry.migration_id for entry in entries}

    for mid, stored in sorted(ledger.items()):
        if mid not in manifest_ids:
            kind = "legacy-preserved" if mid in LEGACY_LEDGER_IDS else "unknown-ledger-row"
            report.append(
                {
                    "migration_id": mid,
                    "state": kind,
                    "stored_checksum": stored,
                    "expected_checksum": None,
                }
            )

    for entry in entries:
        stored = ledger.get(entry.migration_id)
        if stored is None:
            state = "pending"
        elif stored == entry.sha256:
            state = "applied-verified"
        else:
            state = "checksum-mismatch"
        report.append(
            {
                "migration_id": entry.migration_id,
                "state": state,
                "stored_checksum": stored,
                "expected_checksum": entry.sha256,
            }
        )
    return report


def ensure_ledger_table(connection: Connection) -> None:
    connection.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS public.schema_migrations (
              migration_id text PRIMARY KEY,
              description text NOT NULL,
              checksum_sha256 text NOT NULL,
              applied_at timestamptz NOT NULL DEFAULT now(),
              applied_by text NOT NULL DEFAULT current_user
            )
            """
        )
    )


def apply_migrations(
    connection: Connection,
    entries: list[ManifestEntry],
    *,
    repo_root: Path = ROOT,
    allow_isolated_db: bool = False,
    allow_owner_on_isolated: bool = False,
    target_ids: set[str] | None = None,
) -> list[dict[str, str]]:
    assert_migration_authority(
        connection,
        allow_isolated_db=allow_isolated_db,
        allow_owner_on_isolated=allow_owner_on_isolated,
    )
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": ADVISORY_LOCK_KEY})
    ensure_ledger_table(connection)
    ledger = read_ledger(connection)

    results: list[dict[str, str]] = []
    for entry in entries:
        if target_ids is not None and entry.migration_id not in target_ids:
            continue
        stored = ledger.get(entry.migration_id)
        action = migration_action(stored, entry.sha256)
        if action == "skip":
            results.append(
                {"migration_id": entry.migration_id, "action": "skipped-already-applied"}
            )
            continue
        if entry.mode == "manual-only":
            results.append({"migration_id": entry.migration_id, "action": "skipped-manual-only"})
            continue
        if entry.mode == "record-existing":
            raise RuntimeError(
                f"Migration {entry.migration_id} is mode=record-existing; use reconcile after "
                "verifying live schema rather than re-running DDL."
            )

        sql_path = repo_root / entry.path
        source = sql_path.read_text(encoding="utf-8")
        actual_sha = hashlib.sha256(sql_path.read_bytes()).hexdigest()
        if actual_sha != entry.sha256:
            raise ManifestError(f"Checksum changed during apply for {entry.migration_id}")

        for statement in split_sql_statements(source):
            # Escape literal '%' for psycopg/SQLAlchemy exec_driver_sql parameter scanning
            # (e.g., PostgreSQL format('%I.%I') inside DO $$ blocks).
            safe_sql = statement.replace("%", "%%") if "%" in statement else statement
            connection.exec_driver_sql(safe_sql)

        connection.execute(
            text(
                """
                INSERT INTO public.schema_migrations
                  (migration_id, description, checksum_sha256)
                VALUES (:migration_id, :description, :checksum)
                """
            ),
            {
                "migration_id": entry.migration_id,
                "description": entry.description,
                "checksum": entry.sha256,
            },
        )
        ledger[entry.migration_id] = entry.sha256
        results.append({"migration_id": entry.migration_id, "action": "applied"})
    return results


def _resolve_db_url(args: argparse.Namespace) -> str:
    if args.url_env:
        raw = os.getenv(args.url_env, "").strip()
        if not raw:
            raise RuntimeError(f"Environment variable {args.url_env} is not set.")
        return raw
    if args.command == "status":
        url_keys = (
            "LOOMSTACK_VALIDATION_MIGRATOR_URL",
            "LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL",
            "LOOMSTACK_VALIDATION_DATABASE_URL",
        )
        for key in url_keys:
            raw = os.getenv(key, "").strip()
            if raw:
                return raw
        raise RuntimeError("No validation database URL configured.")
    for key in ("LOOMSTACK_VALIDATION_MIGRATOR_URL", "LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL"):
        raw = os.getenv(key, "").strip()
        if raw:
            return raw
    raise RuntimeError(
        "LOOMSTACK_VALIDATION_MIGRATOR_URL is required for migration execution."
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LoomStack manifest-driven SQL migration runner")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--url-env", default="", help="Optional env var name for DB URL")
    parser.add_argument("--allow-isolated-db", action="store_true")
    parser.add_argument("--allow-owner-on-isolated", action="store_true")
    parser.add_argument("--only", nargs="*", default=None, help="Restrict apply to specific IDs")
    parser.add_argument(
        "command",
        choices=("validate", "status", "dry-run", "apply"),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv(BACKEND_ROOT / ".env", override=False)
    args = build_parser().parse_args(argv)
    try:
        entries, warnings = validate_manifest(args.manifest, ROOT)
    except Exception as exc:
        print(json.dumps({"ok": False, "stage": "validate", "error": str(exc)}, indent=2))
        return 2

    if args.command == "validate":
        print(
            json.dumps(
                {
                    "ok": True,
                    "migration_count": len(entries),
                    "alphabetical_hazard_count": len(warnings),
                    "alphabetical_hazards": warnings,
                },
                indent=2,
            )
        )
        return 0

    try:
        raw_url = _resolve_db_url(args)
    except Exception as exc:
        print(json.dumps({"ok": False, "stage": "config", "error": str(exc)}, indent=2))
        return 2

    engine = create_engine(
        _driver_url(raw_url, require_direct=True),
        pool_pre_ping=True,
    )
    try:
        if args.command == "status":
            with engine.connect() as conn, conn.begin():
                ledger = read_ledger(conn)
            report = compute_status(entries, ledger)
            counts: dict[str, int] = {}
            for item in report:
                state = str(item["state"])
                counts[state] = counts.get(state, 0) + 1
            print(json.dumps({"ok": True, "counts": counts, "migrations": report}, indent=2))
            return 0 if counts.get("checksum-mismatch", 0) == 0 else 1

        if args.command == "dry-run":
            with engine.connect() as conn, conn.begin():
                target = assert_migration_authority(
                    conn,
                    allow_isolated_db=args.allow_isolated_db,
                    allow_owner_on_isolated=args.allow_owner_on_isolated,
                )
                ledger = read_ledger(conn)
            report = compute_status(entries, ledger)
            plan = [r["migration_id"] for r in report if r["state"] == "pending"]
            if args.only:
                allowed = set(args.only)
                plan = [mid for mid in plan if mid in allowed]
            print(
                json.dumps(
                    {
                        "ok": True,
                        "role": target["current_role"],
                        "database": target["database_name"],
                        "planned_apply": plan,
                        "alphabetical_hazards_avoided": len(warnings),
                    },
                    indent=2,
                )
            )
            return 0

        # apply
        target_ids = set(args.only) if args.only else None
        with engine.begin() as conn:
            results = apply_migrations(
                conn,
                entries,
                repo_root=ROOT,
                allow_isolated_db=args.allow_isolated_db,
                allow_owner_on_isolated=args.allow_owner_on_isolated,
                target_ids=target_ids,
            )
        print(json.dumps({"ok": True, "results": results}, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "stage": args.command, "error": str(exc)}, indent=2))
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
