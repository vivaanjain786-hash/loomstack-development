# Migration policy

The Neon validation branch already contains a substantial schema. Never target the
parent development branch or production. Do not generate an initial migration from
scratch and apply it to an existing database.

Before migrations:
1. Verify the live Neon project, branch, database and database role before any catalog query.
2. Export/inspect the live validation schema.
3. Compare every table, constraint, index, trigger, function, grant and RLS policy with the canonical ERD and DB-00.
4. Create a reviewed baseline strategy for existing databases.
5. Test the migration chain against a fresh disposable PostgreSQL database.
6. Recompute and record checksums from committed migration source files.

Alembic is the migration orchestrator. PostgreSQL-specific RLS policies, functions,
triggers and grants should be maintained as explicit, version-controlled SQL within
Alembic revisions or a rigorously coordinated SQL migration set. There must be only
one ordered migration history.

## Validation target and database roles

Online Alembic execution must use `LOOMSTACK_VALIDATION_DATABASE_URL`; generic
`DATABASE_URL` is never a fallback. The URL must select database `neondb` and its
username must match the explicitly configured `LOOMSTACK_VALIDATION_MIGRATION_ROLE`.
Before any revision runs, the connection must report project
`round-sunset-88148264`, branch `br-wandering-bar-bio3699x`, database `neondb`, and
matching `current_user`/`session_user`. Missing or mismatched Neon metadata fails closed.
Offline Alembic execution is disabled because it cannot verify the live branch.

Live inspection on 2026-12-26 confirmed that the validation branch has only
`neondb_owner` and `loomstack_app`; no dedicated migration role is provisioned.
`neondb_owner` has `BYPASSRLS`, role/database creation and schema DDL privileges.
`loomstack_app` is the restricted runtime role and must not be used as migration
authority. Both roles are rejected by the target guard. Do not work around this
guard with Neon owner credentials.

The approved migration role must be a dedicated login role, match both the URL user and
the live `current_user`/`session_user`, and have `rolsuper = false` and
`rolbypassrls = false`. It must not be able to create roles or databases. Grant only the
capabilities required by the reviewed revision set: connect to `neondb`; use the
target schema; create/maintain the Alembic version table; and ownership or tightly
controlled owner-role membership for only those existing objects whose policies,
RLS flags, triggers, constraints, or grants the revisions must change. PostgreSQL
requires object ownership (or equivalent controlled ownership authority) for many
such DDL changes; ordinary DML grants are insufficient. Do not grant broad ownership,
superuser, `BYPASSRLS`, or extension-install privileges as a shortcut. Confirm exact
object ownership and required privileges from the current catalog export, then obtain
explicit role approval before provisioning or use.

A successful connection alone is not proof of branch identity. Do not run a revision
until the project, branch and database identity query passes. Do not stamp, replay,
adopt, or create migration history until the validation-branch catalog and existing
history have been reconciled and a baseline strategy approved.

## Live reconciliation (2026-12-26)

The validation branch has 84 public tables, all with RLS enabled but none forced,
29 policies across 25 tables, four legacy `schema_migrations` rows, and no
`alembic_version`. The first legacy checksum is a placeholder and source files for
the four legacy revisions are absent. Repository revisions `20261226_01` through
`20261226_05` have not been reconciled or applied. The full object comparison,
security findings, per-check statuses, and exact blockers are recorded in
`docs/NEON_RECONCILIATION_REPORT.md`. No development or production writes were made.
