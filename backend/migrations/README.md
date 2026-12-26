# Migration tracking and deployment

## Authoritative status mechanism

For the existing Neon validation database, `public.schema_migrations` is the authoritative record of applied migrations. It is the only populated migration ledger on that branch. Alembic has no `alembic_version` table, and its online environment intentionally rejects the database while the legacy baseline is unreconciled. Do not treat Alembic repository files as applied state.

The ledger contains four older rows (`0001_db01_foundation` through `0004_db02_db09_integrity_hardening`). Their source files are absent from this repository and the first row has a placeholder checksum. Preserve those rows; do not rewrite or delete them. Their historical source checksums cannot currently be independently verified, but the ledger entries remain the database's recorded state.

The repository Alembic revisions `20261226_01` through `20261226_05` are **not applied** on `loomstack-rls-validation`: read-only catalog checks found their expected columns and tables absent. Do not stamp them or create an Alembic baseline that implies otherwise. Alembic remains disabled by the legacy-history guard until a separate canonical baseline reconciliation is completed.

Version-controlled SQL changes for this validation branch are applied and recorded through `scripts/reconcile_neon_migration_history.py`. The script verifies project, branch, database, role, source checksum and post-migration schema, and writes DDL and its ledger row in one transaction. A previously applied migration is recorded only after its live schema is verified. A matching ledger row is a no-op; a checksum mismatch fails closed. Do not insert ledger rows manually or mark unverified migrations applied.

## Validation target and roles

Target: project `round-sunset-88148264`, branch `br-wandering-bar-bio3699x` (`loomstack-rls-validation`), database `neondb`. `LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL` is used only by explicit migration/key/fixture scripts, which verify Neon metadata before writes. Normal `DATABASE_URL` and `LOOMSTACK_VALIDATION_DATABASE_URL` remain on `loomstack_app`; all RLS and business access tests run as that restricted role. Never route normal Flask queries or tests through the privileged URL.

These scripts do not create roles or change grants and must not target `loomstack-development` or production. Keep `loomstack_app` non-superuser with `BYPASSRLS=false` and without access to the private signing-key table.

## Current validation-branch entries

The signed transaction-context/customer-account RLS SQL was applied after approval, verified against the live schema, and recorded in `schema_migrations`. The tenant-membership policy amendment is recorded only after its policies are applied and verified. See [`NEON_RLS_SECURITY_REMEDIATION.md`](../../docs/NEON_RLS_SECURITY_REMEDIATION.md) for current checksums, test results and remaining Alembic baseline work.
