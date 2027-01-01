# Migration Readiness Report

- **Manifest:** `docs/database/migration_manifest.json` (version 1, **49 tracked SQL migrations** with LF-normalized SHA-256 checksums and explicit dependency ordering)
- **Line-ending policy:** `.gitattributes` enforces `*.sql text eol=lf` and `*.sh text eol=lf` to prevent cross-platform CRLF checksum drift. CI validates the manifest via `.github/workflows/backend.yml`.
- **Runner:** `backend/scripts/migration_runner.py` (`validate`, `status`, `dry-run`, `apply`) — requires direct non-pooled Neon URL (`-pooler.` stripped automatically), advisory lock, and blocks `loomstack_app`, `neondb_owner`, `SET ROLE`, and inherited privileged memberships (`neondb_owner`, `neon_superuser`, `cloud_admin`).
- **Seeds separated:** `docs/database/seeds/provisional_company_ledgers.sql` is intentionally outside the structural migration manifest.

## Migration Authority Model (`loomstack_migrator`)
Provisioned via `backend/scripts/provision_validation_migrator.py` on Neon validation branch (`round-sunset-88148264` / `br-wandering-bar-bio3699x` / `neondb`) using CSPRNG credentials written directly to `backend/.env`:
- Attributes: `LOGIN`, `NOSUPERUSER`, `NOBYPASSRLS`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`
- Role memberships: `[]` (no inherited owner/superuser/admin roles)
- `loomstack_private` schema usage: `false`
- `public.schema_migrations`: append-only (`SELECT`, `INSERT` only; matching RLS policies, zero `UPDATE`/`DELETE`)
- Ownership transferred for **17 target tables** (using temporary PG 16+/18 `GRANT loomstack_migrator TO neondb_owner WITH SET TRUE`, revoked immediately afterward).
- All 22 pre-existing `SECURITY DEFINER` functions remain owned by `neondb_owner` so they continue working safely without giving `BYPASSRLS` to `loomstack_migrator`.

## Verified State on Neon Validation (`br-wandering-bar-bio3699x`, PostgreSQL 18.7)
- `migration_runner.py status`: **49 / 49 `applied-verified`**, **4 / 4 `legacy-preserved`**, **0 `pending`**, **0 `checksum-mismatch`**.
- `public.schema_migrations`: **53 total rows** (all 50 historical rows preserved intact).
- Legacy rows preserved unchanged (never fabricated or rewritten):
  - `0001_db01_foundation`
  - `0002_db01_integrity_and_permissions`
  - `0003_db02_to_db09_core`
  - `0004_db02_db09_integrity_hardening`
- Historical reconciliation (`backend/scripts/reconcile_manifest_history.py --record-verified`): verified all **41** earlier unrecorded `20270101_*` migrations against live catalog objects before inserting ledger rows under advisory lock.
- Newly applied migrations (in manifest order, atomically committed, idempotency verified on rerun with `skipped-already-applied`):
  1. `20270101_operational_security_hardening` — `d5688f480690792cdbea8b2023b000fbcdb350cd561754b8bd8b11c51cbafee4`
  2. `20270101_customer_portal_onboarding` — `bb8a68a4c6e033ac41cd2f8048e6af5c53e21b5105039d52af14cc520e38b26f`
  3. `20270101_provisional_policies_and_audit` — `017b0eb9fd53448aaf36819607395222df74b3862d96d516fedc2062e68f2311`
  4. `20270102_auth_hardening_and_sessions` — `7801767e7040d21fe239707d29a3fdd571d18eeb8a7a61233b3e1c34c9b792dc` (restricted auth authority functions, server-side expiring/revocable sessions, single-use activation & reset tokens, OTP verification challenges, TOTP MFA & recovery codes, pre-membership signed `customer_onboarding` invitation claims, and staff invitation listing)
  5. `20270102_gmail_email_verification_and_dispatch` — `d64fb9b776887efb19158302c47dc4a978790f6237e34c7cae8baefaff076e15` (purpose-bound 5-minute OTP verification, atomic email OTP password reset, company sender registry, and idempotent company-scoped email dispatch log)
  6. `20270102_fix_auth_conflict_target` — `f0f943d6744b13318a5f1b4118be712339fea15f4b584f4a50033b04f807c52d` (explicit `auth_user_security_pkey` conflict target in `RETURNS TABLE` PL/pgSQL functions)

## Live Integrity Audit Results
- Invalid/unready indexes: `0`
- Disabled triggers: `0`
- Unvalidated constraints: `2` (intentionally `NOT VALID` anti-placeholder checks on `customer_contact.email` and `customer_contact.phone` — legacy rows preserved, all new writes enforced)
- Duplicate customer GSTIN / PAN: `0` / `0`
- Unbalanced posted journals: `0`
- Orphan ledger mappings: `0`
- RLS coverage (`public` tables): **`114 / 114` enabled**, `3` `FORCE RLS`
- All `SECURITY DEFINER` functions enforce explicit `search_path` (`pg_catalog, public` or `pg_catalog, loomstack_private`).
- Seeded company configuration preserved: `SOLO` and `MEGHAJI` each have `5` account groups, `23` ledger accounts, `27` source mappings (`10 / 46 / 54` total).

## Isolated Empty DB Replay Command
```powershell
.\backend\.venv\Scripts\python.exe backend\scripts\migration_runner.py apply --allow-isolated-db --url-env ISOLATED_REPLAY_DATABASE_URL
```
(Pending external isolated PostgreSQL / disposable Neon branch provisioning — no local Postgres or Docker daemon is installed in this workspace, and no Neon management API key is present in `backend/.env`.)

## Alphabetical Execution Warning
Do **NOT** execute `docs/database/*.sql` alphabetically — `migration_runner.py validate` detects **20 alphabetical-order hazards** (including `accounting_reporting_and_helpers` sorting before `invoice_control_guard` and `subledger_due_date`, `customer_portal_onboarding` before `operational_security_hardening`, and `provisional_policies_and_audit` before `tally_staging`). Always execute via `migration_runner.py`.
