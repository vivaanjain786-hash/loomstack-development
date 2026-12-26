# Security implementation gates

This starter does not claim that authentication or RLS is complete.

## Implementation register

Live schema inspection was performed read-only as `loomstack_app` on
2026-12-22. No database changes or migrations were applied.

| Area | Status | Evidence |
|---|---|---|
| Restricted application role | Implemented and live-verified | `loomstack_app` is login-enabled, non-superuser, and does not have `BYPASSRLS`. The backend engine checks these attributes on each new connection. |
| Trusted application authentication | Partially implemented | The backend requires a configured server-side authenticator; this repository has no provider configured. |
| Tenant hierarchy and membership schema | Missing from live schema; not specified in ERD | User-provided [DB-00](https://www.notion.so/DB-00-Cross-Database-Consistency-Audit-43c5f62daa2f81a5b8d1f38ccf82e88b) assigns company/legal-entity, identity, and access ownership to DB-01. [ERD-01](https://www.notion.so/ERD-01-Canonical-Logical-Entity-Relationship-Design-43c5f62daa2f8101b61ec6bbec91ce32) shows Company, AppUser, UserCompanyAccess, Role, and Permission relationships, but no SaaS tenant or tenant-membership entities. The live schema likewise has no tenant-named objects, no `tenant_id`, and no company-to-tenant relationship. |
| Company membership validation | Partially implemented | Request code validates `user_company_access`; the live database has zero RLS policies, so the bootstrap lookup is denied and positive authorization is not live-tested. |
| Customer portal context | Partially implemented | Request code validates portal membership and sets account/principal context. No live RLS policy enforces that scope; no positive portal access test was possible. |
| RLS policy coverage | Missing: 0 of 82 tables | Live catalog query found 82 RLS-enabled public tables and zero policies. No table is currently covered by an RLS policy. All 82 names are listed in `backend/schema_inventory.txt`. |
| Runtime table grants | Needs least-privilege migration | Live `information_schema.role_table_grants` reports SELECT, INSERT, UPDATE, and DELETE for `loomstack_app` on all 82 tables. |
| Audit event append-only | Implemented at trigger layer; grants need review | Live catalog has BEFORE UPDATE/DELETE and BEFORE TRUNCATE rejection triggers on `audit_event`. The role still has UPDATE and DELETE grants. |
| Stock movement append-only | Missing | Live catalog has no trigger on `stock_movement`; `loomstack_app` has UPDATE and DELETE grants. |
| Migration history | Blocked pending reconciliation | The repository has no Alembic `versions` directory. The live schema has a separate `schema_migrations` table; its relationship to Alembic is not reconciled. |
| Temporary Neon branch | Branch exists; connection blocked | User provided the validation branch identity, but `LOOMSTACK_VALIDATION_DATABASE_URL` is not present in the secure environment. `neonctl` and Neon API credential variables are unavailable. No migration was applied. |
| Live PostgreSQL security tests | Partially tested; validation branch unverified | Earlier read-only checks on the configured PostgreSQL endpoint verified role flags, transaction-local reset on commit/rollback and pooled reuse, and missing-context denial on `company`. The endpoint was not verified as the provided disposable branch. The integration test suite now requires `LOOMSTACK_VALIDATION_DATABASE_URL` to avoid accidentally using the default endpoint. |
| Positive and negative business isolation tests | Missing | Solo/Meghaji, cross-tenant, cross-company, child-table, customer-to-customer, and append-only DML tests cannot pass meaningfully with no policies, no tenant schema, and no authorized fixtures visible to the restricted role. |

### Policy table coverage

**Covered by policies: none.** All 82 RLS-enabled tables are currently
uncovered. The table names and current columns are recorded in
`backend/schema_inventory.txt`; policy SQL must not be inferred solely from
whether a table happens to have a `company_id` column.

### Migration and data-safety blockers

- DB-00 and ERD-01 are available in Notion and have been inspected. They define
  module ownership and the company/user/access core, but do not define the
  SaaS tenant hierarchy, tenant membership, or detailed RLS ownership for
  background/child records. Those design decisions remain unspecified.
- The restricted role cannot see company records while the live database has
  no policies (missing-context access is default-denied). Mapping Solo Fashion
  and Meghaji & Co. to a tenant therefore cannot be verified or safely
  performed through this runtime connection.
- The requested Neon validation branch exists, but its secure connection
  variable is missing. A migration must be reviewed and tested on that
  disposable branch before any request to apply it to the parent development
  branch.
- No migration files are provided by this phase: the migration chain and
  custom `schema_migrations` baseline need reconciliation first. In
  particular, the audit/stock grant reductions and stock append-only trigger
  require a tested, reversible database migration.

Do not treat this register as production approval. Final policies, grants,
tenant data mapping, and append-only enforcement remain gated on the missing
schema specifications and a disposable Neon branch.

## Required controls
- Argon2id password hashing.
- Verified email and secure session lifecycle.
- HttpOnly, Secure, SameSite cookies and CSRF protection for cookie-authenticated writes.
- MFA/step-up verification for privileged owner actions.
- Rate limiting and account recovery controls.
- Backend-derived identity and active company membership; never trust browser role/user/company claims.
- Transaction-local tenant/user context, set only through a trusted backend path.
- Fail-closed RLS policies with USING and WITH CHECK coverage.
- Customer portal membership isolation.
- Audit logging for privileged and material changes.
- Secrets in environment/secret manager only.

## Mandatory tests
Run as `loomstack_app`, not the database owner:
- missing/malformed context denies access;
- Solo cannot read/write Meghaji rows and vice versa;
- customer A cannot read customer B records;
- INSERT/UPDATE cannot move records across companies;
- revoked access is denied;
- pooled connections do not retain context;
- views, functions, triggers and SECURITY DEFINER routines cannot bypass policy.

Do not expose business CRUD routes until these gates are implemented and tested.
