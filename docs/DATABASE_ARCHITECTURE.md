# Database architecture

LoomStack uses Flask as the only database access layer. Flutter, Next.js and the
customer portal call authorized backend APIs; they do not connect to PostgreSQL.
PostgreSQL on Neon stores transactional business records and metadata. Large
documents belong in object storage, with company-scoped references and extracted
text/results in PostgreSQL.

Alembic is the intended single migration orchestrator. Revisions must be ordered,
transactional where PostgreSQL permits, repeatable where safe, and guarded by live
Neon project/branch/database identity. A schema update is not complete until the
same migration set has passed against a disposable branch and its actual schema has
been inspected.

Business ownership boundaries:

- Procurement, goods receipt and inventory movements belong to one company.
- Enquiries, sales orders, invoices, payment receipts/allocations and dispatches
  belong to one company. Cross-company references are invalid.
- Invoice numbering is unique within company and financial year.
- General-ledger journals are separate from invoices, payments and inventory, and
  are idempotently linked to their source event.
- Shared catalogue and customer identity rules require the canonical DB-00 and
  ERD-01 decisions. Those documents were absent from the inspected checkout, so
  their actual sharing model remains unverified.

## Live validation snapshot

The 2026-12-26 read-only inspection of `loomstack-rls-validation` found 84 public
tables, 155 indexes, 816 constraints, 16 public functions and 16 user triggers. A
Neon comparison with the branch parent reported differences including tenant
membership schema, customer identity constraints and RLS policy definitions. See
the [reconciliation report](NEON_RECONCILIATION_REPORT.md) for the exact findings
and blockers.

## Company and tenant context

The backend authenticates the user, validates active membership and sets
transaction-local `loomstack.user_id` and `loomstack.company_id` values. Handlers
must use the same validated connection and transaction. Clients cannot choose an
identity by sending a header or JSON user ID. However, PostgreSQL custom GUC values
are caller-settable by a session using the shared runtime credential. Until a
trusted database verifier is approved and implemented, GUC-backed policies alone
do not prove identity to PostgreSQL. Do not claim database-enforced tenant
isolation on this basis.

## Migration history

The validation database contains four legacy `schema_migrations` records and no
`alembic_version` table. Their original source revisions are not in this checkout;
one checksum is explicitly a pending placeholder. Alembic cannot safely adopt that
schema yet. Do not stamp, replay, or apply the five current revisions until the
legacy baseline, canonical documents, and checksums have been reconciled.
