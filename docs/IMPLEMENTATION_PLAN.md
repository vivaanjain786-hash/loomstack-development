# Implementation plan

## Phase 0 — repository foundation
- Install backend, web and mobile toolchains.
- Configure CI and environment secrets.
- Confirm local tests and builds.

## Phase 1 — database reconciliation
- Export schema from development branch.
- Compare 82-table live schema with DB-00 and ERD-01.
- Review all keys, indexes, triggers, functions, grants and RLS policies.
- Establish reproducible migration baseline without destructive changes.

## Phase 2 — identity and tenant security
- Implement authentication and session lifecycle.
- Define SaaS tenant / organization / legal entity / membership model.
- Implement trusted transaction-local context and RLS policies.
- Add positive and negative isolation tests.

## Phase 3 — ERP modules
- Master data and sample catalogue.
- Procurement and mill confirmation.
- Receiving and discrepancy handling.
- Roll/taka inventory and reservations.
- Customer, enquiry and sales order.
- Billing, GST and payment allocation.
- Dispatch, LR and returns.
- Accounting engine and reconciliation.

## Phase 4 — integrations
- On-device OCR and barcode.
- Offline draft persistence and idempotent sync.
- Gmail and WhatsApp adapters.
- Private document storage and outbox workers.

## Phase 5 — production
- Deployment, monitoring, alerting.
- Backup and restore drill.
- Security and end-to-end acceptance testing.
- Controlled production cutover.
