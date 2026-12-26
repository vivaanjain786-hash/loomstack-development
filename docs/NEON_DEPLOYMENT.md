# Neon deployment and migration workflow

## Branches

The Neon project is `round-sunset-88148264`. Use `loomstack-rls-validation`
(`br-wandering-bar-bio3699x`) for read-only inspection and validation. Never use a
generic/default URL for migration execution. Do not apply an unverified migration
to `loomstack-development` or production. Promotion to development requires a
separate explicit approval after the validation report passes.

## Backend settings

For local/runtime operation, `DATABASE_URL` must use the least-privilege
`loomstack_app` login and `DATABASE_RUNTIME_ROLE=loomstack_app`. Do not put any
database password in source, logs, test reports, or command output.

Alembic accepts only `LOOMSTACK_VALIDATION_DATABASE_URL` and
`LOOMSTACK_VALIDATION_MIGRATION_ROLE`; it does not fall back to `DATABASE_URL`.
The connection must identify the expected Neon project, validation branch, and
`neondb`, and `current_user` and `session_user` must match the restricted migration
role. `neondb_owner` and `loomstack_app` are rejected as migration roles. Offline
Alembic execution is disabled.

## Safe promotion sequence

1. Recover and review the source/checksum for every existing `schema_migrations`
   row; resolve the placeholder checksum and reconcile DB-00 and ERD-01.
2. Establish an explicit baseline bridge from the existing schema to Alembic. Do
   not stamp a baseline based only on matching table counts.
3. Provision/approve a dedicated non-superuser, non-`BYPASSRLS` migration role with
   only the object ownership/DDL capabilities reviewed for those revisions.
4. Compare the validation schema and migration source, then make changes repeatable
   and test them on a disposable Neon branch.
5. Run backend migrations and the full integration suite against that branch,
   including negative tenant/company tests and cross-company financial checks.
6. Inspect schema, grants, policies, triggers, constraints and query plans; publish
   a reconciliation report with each check marked PASSED, FAILED or SKIPPED.
7. Ask for explicit promotion approval. Without it, stop at the validation branch.

Current state: steps 1–3 are blocked; no migration is ready to promote. See the
[reconciliation report](NEON_RECONCILIATION_REPORT.md).
