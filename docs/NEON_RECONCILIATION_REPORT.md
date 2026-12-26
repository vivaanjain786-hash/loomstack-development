# Neon reconciliation report

**Inspected:** 2026-12-26 (UTC)

**Project:** `round-sunset-88148264`

**Database:** `neondb`

**Target:** `loomstack-rls-validation` (`br-wandering-bar-bio3699x`)
**Access used:** Neon connector catalog reads as `neondb_owner`; no DDL or data writes.

## Summary

The validation branch is reachable and identifies itself as the requested project,
branch, and database. It has 84 public tables, 155 indexes, 816 constraints, 16
functions, 16 user triggers, 29 policies, and an existing `schema_migrations`
ledger. Alembic has no `alembic_version` table. No migration was applied.

The repository's five Alembic revisions are not reconciled to the live ledger or a
canonical baseline. The first four deployed migration sources are absent; the first
ledger checksum is a placeholder. `DB-00` and `ERD-01` were not found in this
checkout, so the database cannot be certified against those decisions. The
validation schema also differs from its Neon parent branch; a catalog comparison
reported differences involving tenant schema, customer identity constraints and
RLS policies. The comparison is informational only and no parent branch was changed.

## Migration reconciliation

The live ledger has four rows, `0001_db01_foundation` through
`0004_db02_db09_integrity_hardening`. The first checksum is
`db01-foundation-pending-canonical-checksum`; the remaining rows have SHA-256-shaped
values but their source files are not in this repository. There is no Alembic
revision state. Thus there is no safe way to establish that a no-op baseline would
represent the actual schema, or that revisions 01–05 have not been partially or
otherwise applied.

| Repository revision | Live validation difference | Risk in current source |
| --- | --- | --- |
| `20261226_01` | `requested_roll_count`, `confirmed_roll_count`, and `declared_roll_count` are absent. | Constraint additions lack an existence check. A partially applied/manual run can fail on retry. |
| `20261226_02` | `sales_invoice.due_date` is absent. | Additive and guarded at the column level. |
| `20261226_03` | `accounting_policy`, `accounting_journal`, and `accounting_journal_line` are absent. | `CREATE TABLE IF NOT EXISTS` does not validate an existing incompatible definition; policy creation is not repeatable. Policies trust caller-settable company context without a membership predicate. |
| `20261226_04` | Dispatch delivery columns, `lr_record.company_id`, and `dispatch_document` are absent. | Constraint and policy creation are not repeatable. Backfill/`NOT NULL` can fail on orphaned LR rows. |
| `20261226_05` | `document_asset.company_id` and its company index/policy are absent. | Existing keys are backfilled by a permissive UUID regex; malformed matching keys can abort the update. Policy creation is not repeatable. |

No rows were read from or changed in business tables. No migration was stamped or
recorded as applied.

## Tracking decision and guard

Alembic remains the intended ordered migration orchestrator. The existing
`schema_migrations` rows are legacy evidence, not an Alembic baseline. Do not stamp
or replay until canonical migration sources/checksums and the baseline schema are
reconciled. Alembic environment checks already require the explicit validation URL,
project, branch, database, and migration role. This implementation additionally
rejects `loomstack_app` as a migration role; it is a runtime role.

The live roles are `loomstack_app` and `neondb_owner`. The latter has `BYPASSRLS`,
role/database creation and schema creation privileges. It is not an acceptable
migration or application role under the repository policy. No dedicated restricted
migration role is configured. The migration guard therefore prevents execution.

## RLS and role findings

- RLS is enabled on all 84 public tables; `FORCE ROW LEVEL SECURITY` is enabled on
  zero.
- There are 29 policies on 25 tables. 59 tables have no policy and therefore deny
  rows to ordinary roles subject to RLS. Several child and master tables are in this
  group; whether each should be shared or company-scoped must be decided from the
  missing canonical ERD.
- Existing policies target `loomstack_app`. Many include active company and tenant
  membership predicates. The new accounting, dispatch-document, LR, and document
  policies in the repository only compare a company GUC and do not include those
  membership predicates.
- The application role is a non-superuser, non-`BYPASSRLS` login with no schema
  `CREATE`, role creation, or database creation. It has `INSERT` on
  `schema_migrations`, and `UPDATE`/`DELETE` privileges on `audit_event`. Audit
  mutation and truncate triggers exist, but the extra DML grants should be revoked
  in a reviewed security migration.
- The database owner bypasses RLS. No database super-admin login was identified;
  the application uses role records for business super-admin checks.
- PostgreSQL custom GUCs can be set by the shared runtime role. The application
  authenticates users before setting transaction-local GUCs, but a shared database
  credential cannot cryptographically prove that a supplied `loomstack.user_id` is
  the authenticated user. Trusted database context verification remains unresolved.
- Shared master-data visibility and customer-master sharing are not verified.

The counts alone do not establish tenant isolation. Two-tenant, Solo/Meghaji, and
negative RLS tests were not run against the runtime role. Neon connector role-scoped
SQL inspection returned `INVALID_ARGUMENT`, so live queries as `loomstack_app` were
not available in this session.

## Performance and integrity

The branch has 155 indexes and 816 constraints. Existing endpoint query plans,
foreign-key index coverage, Neon query statistics, connection-pool behavior and
long-running queries were not available from the checked-in configuration. No
indexes were added without query-pattern evidence. Existing unique invoice key
`(company_id, financial_year, invoice_number)` is company/year scoped. Full
reservation concurrency and payment-allocation checks require a runtime-role
integration connection and were not exercised.

## Test results

| Check | Result | Evidence |
| --- | --- | --- |
| Project/branch/database identity | PASSED | Live validation identity matched all three expected IDs/names. |
| Migration ledger inspection | PASSED | Four `schema_migrations` records; no `alembic_version`. |
| Live schema inspection | PASSED | Catalog reads collected table, column, constraint, index, function, trigger, role, RLS and policy metadata. |
| Migration 01–05 schema comparison | PASSED | Expected target objects/columns are absent as listed above; no writes made. |
| Backend unit suite | PASSED | 113 passed. |
| Ruff | PASSED | Full backend lint passed after formatting three pre-existing migration lines. |
| Migration guard regression tests | PASSED | Included in the backend suite; owner/runtime rejection and legacy-history fail-closed checks passed. |
| Integration harness configuration | PASSED | Loads `backend/.env`, accepts `DATABASE_URL` or the explicit validation URL, requires opt-in, and checks target identity before test queries. |
| URL-based read-only connection and target identity | PASSED | Connection matched project `round-sunset-88148264`, branch `br-wandering-bar-bio3699x`, and database `neondb`. No business data was queried. |
| URL-selected runtime-role verification | FAILED | The configured URL role does not match `loomstack_app`; the connected role has `BYPASSRLS`. The URL is unsafe for runtime-role RLS testing and was not used by the integration suite. |
| Restricted-role live RLS tests | SKIPPED | The URL role fails the runtime-role check and the explicit integration enable flag is unset. |
| Solo/Meghaji and two-tenant isolation | SKIPPED | No live runtime-role test connection or canonical tenant fixtures. |
| Full database lifecycle and rollback/concurrency tests | SKIPPED | Migration baseline and authorized restricted DB test connection are missing. |
| Query-plan and workload review | SKIPPED | No live workload/query-statistics access was established. |
| Development branch writes | PASSED (none) | No writes were issued to development or production. The validation connection used one read-only transaction only. |

## Promotion status

**No migrations are ready for promotion.** Do not promote to `loomstack-development`.
Before validation execution, recover the four canonical baseline migration sources
and checksums (including the correct first checksum), reconcile the DB-00/ERD-01
files, provision and approve a dedicated restricted migration role, and establish a
runtime-role test connection. Then make revisions repeatable, prepare them on a
temporary branch, run migration and full workflow/security tests, and compare the
resulting schema. No promotion to development is authorized by this report.
