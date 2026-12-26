# LoomStack implementation status

## Working

- Flask health and tenant-context foundation.
- Restricted database-role validation.
- Canonical mill and supplier master APIs.
- Canonical fabric catalogue design API.
- Company-scoped customer master API.
- Mill purchase order creation and Raymond/Modern Creation validation.
- Cadini/Jtex new-purchase freeze.
- Goods receipt creation.
- Taka/roll inventory-unit creation and receipt stock movements.
- Stock availability projection.
- Sales-order creation and approval.
- Partial unit reservation by approved sales order.
- Independent Solo/Meghaji invoice numbering.
- Indian financial-year allocation.
- Bill-wise discount confirmation gate.
- Upward rounding and CGST/SGST/IGST tax splitting.
- Web company-workspace dashboard and live API-health status.
- Human verification of goods receipts before stock posting.
- Receipt partial counts and quarantined inventory units.
- Payment receipts, invoice allocations and outstanding-balance projection.
- DRAFT dispatch lines without premature stock-out.
- Father-finalised customer challans with atomic company/FY numbering.
- Dispatch stock-out movement only at challan finalisation.
- Customer return cases, line-level inspection and saleable stock restoration.
- Credit/debit note draft and approval workflow.
- Balanced, idempotent accounting journal domain engine for sales invoices.
- Mock OCR document jobs, mill-specific extraction parsers and human review decisions.
- Gmail message capture and WhatsApp notification/outbox framework.
- Barcode resolution across inventory unit codes and canonical sample labels.
- Mill confirmation capture and approval.
- Supplier challan and purchase-invoice capture with human review.
- Receipt-to-challan same-PO document linking.
- Session-backed Next.js login and company-context API proxy.
- Next.js operational dashboard, data tables and customer master forms.
- Next.js customer catalogue and enquiry history portal.
- Flutter login, company selection, dashboard and searchable live API module lists.
- Secret-authenticated WhatsApp and Gmail webhook handlers.
- Mock outbox processor for provider integration retries.
- Read-only reconciliation of the live Neon validation branch.
- Migration guard rejects the owner and runtime roles as migration authorities.
- Neon integration tests load `backend/.env`, require explicit opt-in and verify the target before test queries.
- Backend `DATABASE_URL` now resolves read-only as `loomstack_app` on `loomstack-rls-validation`; the app signing key is configured locally, but Neon still needs the matching private DB key and synthetic fixtures.
- Signed transaction-context HMAC implementation and fail-closed PostgreSQL verifier/customer-account RLS applied to the validation branch only. The private DB key table remains empty; access currently fails closed. See `docs/NEON_RLS_SECURITY_REMEDIATION.md`.
- Neon integration harness now requires `loomstack_app`, a context signing key, and all 11 synthetic fixture UUID variables when explicitly enabled; missing setup raises a pytest usage error.

## Verified

- Backend: 113 passed, 7 skipped (live Neon integration requires the guarded validation connection and reconciled baseline).
- Ruff: passed.
- Current security-remediation verification: backend 121 passed, 7 skipped; Ruff passed. Signed-context unit tests passed. The current app-role Neon connection was verified against the validation branch, but integration tests remain blocked by the empty private DB key table and missing synthetic fixtures.
- Web: production build passed.
- Web lint: passed.
- Git: baseline commit and core-workflow milestone committed.
- Neon catalog identity and migration-history inspection passed; no live schema writes were made.

## Remaining

- Flutter SDK is unavailable in this environment; Flutter analyzer, tests and Android build are not executed.
- LR, collection confirmation and supplier-return physical settlement.
- Persist canonical accounting ledger tables and post approved source journals; migration authority is not configured.
- Production OCR, barcode, Gmail and WhatsApp provider credentials and background outbox workers.
- Accounting posting engine and Tally migration workflows.
- Complete Flutter catalogue/scanning/offline workflows.
- Complete web catalogue, portal, reports and analytics.
- Live Neon validation, RLS policy hardening and migration reconciliation.
- Validation branch has 84 RLS-enabled tables and 36 policies after the approved signed-context/customer-account migration; customer account, customer identity and portal membership now force RLS. Positive fixture-based isolation remains unverified.
- The legacy migration ledger has four rows, including one placeholder checksum; Alembic has no version table and revisions 20261226_01 through 20261226_05 have no approved baseline.
- Full Neon RLS, Solo/Meghaji, tenant, workflow, concurrency and query-plan tests remain blocked until canonical schema sources and restricted database test/migration roles are available.
- See `docs/NEON_RECONCILIATION_REPORT.md`, `docs/DATABASE_ARCHITECTURE.md`, `docs/DATABASE_SECURITY.md` and `docs/NEON_DEPLOYMENT.md`.
