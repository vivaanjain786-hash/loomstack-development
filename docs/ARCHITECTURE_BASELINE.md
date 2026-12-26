# Architecture baseline — implementation starter

## Current agreed direction
- Modular monolith.
- Flask backend, SQLAlchemy 2 data access, PostgreSQL on Neon.
- Alembic as the single migration orchestrator; PostgreSQL-specific RLS, functions,
  triggers and grants maintained as reviewed version-controlled SQL migrations.
- Flutter Android client and Next.js web client.
- One backend/API and one central database; separate company workspaces and customer
  portal experiences enforced server-side.
- On-device ML Kit OCR as the default capture/extraction path.
- DB-09 is the single owner of shared audit, business-event, outbox and notification
  infrastructure.
- DB-05 owns physical inventory; DB-07 owns invoices and payment records;
  ARCH-11 owns the general ledger.

## Superseded proposals
- FastAPI in 07 — Proposed Technical Direction.
- Django + DRF in older System Design wording.
- These are historical proposals, not active implementation alternatives.

## Important unresolved design work
- Confirm SaaS tenant, organization and legal-entity relationship.
- Reconcile physical schema against ERD-01.
- Define trusted RLS context establishment and policy coverage.
- Define auth/session/MFA recovery details.
- Define accounting event posting and inventory valuation with the accountant.
- Define offline sync conflict handling.
- Select production hosting, object storage, notification and backup configuration.

## Release gate
No production release until RLS policies and negative isolation tests pass using the
restricted application role, migrations are reproducible, backups are restorable,
and business/accounting validation is signed off.
