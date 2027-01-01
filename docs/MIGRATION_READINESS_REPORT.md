# Migration Readiness Report

- **Manifest:** `docs/database/migration_manifest.json` (version 1, **46 tracked SQL migrations** with SHA-256 checksums and explicit dependency ordering)
- **Runner:** `backend/scripts/migration_runner.py` (`validate`, `status`, `dry-run`, `apply`)
- **Seeds separated:** `docs/database/seeds/provisional_company_ledgers.sql` is intentionally outside the structural migration manifest.

## Verified State on Neon Validation (`br-wandering-bar-bio3699x`)
- `0001_db01_foundation` — legacy row preserved (placeholder checksum NOT rewritten)
- `0002_db01_integrity_and_permissions` — legacy row preserved
- `0003_db02_to_db09_core` — legacy row preserved
- `0004_db02_db09_integrity_hardening` — legacy row preserved
- `20261226_signed_context_customer_rls` — `applied-verified` (exact SHA-256 match)
- `20261226_signed_context_tenant_write_scope` — `applied-verified` (exact SHA-256 match)
- `20270101_*` — reported honestly as `pending` in `schema_migrations` (no checksums fabricated; do not mark applied without verification)

## Newly Added Pending Migrations (manifest tail order)
1. `20270101_operational_security_hardening.sql` — least-privilege grants, signed-context RLS, and immutability triggers on the 5 operational financial tables.
2. `20270101_customer_portal_onboarding.sql` — anti-placeholder checks on nullable `customer_contact.email`/`phone`, `customer_portal_invitation`, onboarding/MFA gates, and atomic claim RPC.
3. `20270101_provisional_policies_and_audit.sql` — provisional policy registry, period reopen audit log, Tally staging RLS, and operational query indexes.

## Isolated Empty DB Replay Command
```powershell
.\backend\.venv\Scripts\python.exe backend\scripts\migration_runner.py apply --allow-isolated-db --url-env ISOLATED_REPLAY_DATABASE_URL
```
(No local Postgres or Docker daemon is installed in this workspace, so isolated empty DB replay remains pending external DB provisioning.)

## Alphabetical Execution Warning
Do **NOT** execute `docs/database/*.sql` alphabetically — `migration_runner.py validate` detects 19 alphabetical-order hazards (including `accounting_reporting_and_helpers` sorting before `invoice_control_guard` and `subledger_due_date`). Always execute via `migration_runner.py`.
