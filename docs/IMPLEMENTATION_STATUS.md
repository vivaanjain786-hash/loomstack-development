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

## Verified

- Backend: 84 passed, 7 skipped (real Neon tests require explicitly enabled validation settings).
- Ruff: passed.
- Web: production build passed.
- Web lint: passed.
- Git: baseline commit and core-workflow milestone committed.

## Remaining

- Flutter SDK is unavailable in this environment; Flutter analyzer, tests and Android build are not executed.
- LR, collection confirmation and supplier-return physical settlement.
- Persist canonical accounting ledger tables and post approved source journals; migration authority is not configured.
- Production OCR, barcode, Gmail and WhatsApp provider credentials and background outbox workers.
- Accounting posting engine and Tally migration workflows.
- Complete Flutter catalogue/scanning/offline workflows.
- Complete web catalogue, portal, reports and analytics.
- Live Neon validation, RLS policy hardening and migration reconciliation.
