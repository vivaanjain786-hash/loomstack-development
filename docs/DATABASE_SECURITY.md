# Database security status

The backend runtime role is `loomstack_app`. It is a login role without superuser,
`BYPASSRLS`, role creation, database creation, or schema creation privileges. The
owner role `neondb_owner` has `BYPASSRLS` and broad DDL powers; never use it as the
application runtime or as an unreviewed migration workaround.

The validation branch has row-level security enabled on all 84 public tables, but
none has forced RLS. It has 29 policies covering 25 tables; 59 tables have no
policy. Tables with RLS and no applicable policy deny ordinary runtime-role access,
which can block legitimate application operations. A complete table-by-table
policy matrix cannot be approved without the absent canonical DB-00/ERD-01.

Many current company policies compare company context and validate active user
company/tenant membership. The repository's new accounting, dispatch-document, LR
and document policies do not all include those membership checks. More broadly,
custom PostgreSQL settings can be set by a session with the shared application
credential, so they are not signed identity claims. The backend validates them
before requests, but database-level proof against a compromised or direct runtime
session remains unresolved.

The audit table has append-only mutation and truncate triggers. The runtime role
nevertheless has UPDATE and DELETE grants; remove these grants in a reviewed,
tested migration. The runtime role also has INSERT on `schema_migrations`, although
Alembic is the intended migration orchestrator. Reconcile privileges after the
legacy history is adopted.

No RLS, policy, grant, or role changes were made during the live inspection. The
complete findings and tests are in the [Neon reconciliation report](NEON_RECONCILIATION_REPORT.md).
