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
- Company chart-of-accounts API and web workflow.
- Posted journal reversal with idempotent replay protection.
- Trial-balance API and web reporting.
- Digital catalogue: company settings, canonical product publishing, public product URLs,
  search/filtering, secure images, public GST-valid enquiry submission, enquiry inbox,
  internal notes, quotations, favourites and catalogue-to-sales-order conversion.
- Manual journals, credit/debit-note posting, journal reversal audit, profit-and-loss,
  balance-sheet, cash-flow, financial-period controls, general ledger and CSV export.
- Real OCR extraction adapters: local Tesseract for images, digital-PDF text extraction,
  and Google Vision adapter support with external credentials.
- OCR fields include mill/design/quality/shade/grade/quantity/metres/rate/discount/HSN/GST
  and bill/challan/invoice date, with parser and engine confidence metadata.
- OCR web review and mobile capture/review workflows. Approved OCR results never
  automatically post inventory or financial transactions.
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
- Gmail OAuth polling and mill-email parsing with database idempotency.
- Official Meta WhatsApp Cloud API sender with canonical outbox, retries and attempt logs.
- Mock outbox processor for provider integration retries.
- Read-only reconciliation of the live Neon validation branch.
- Migration guard rejects the owner and runtime roles as migration authorities.
- Neon integration tests load `backend/.env`, require explicit opt-in and verify the target before test queries.
- Backend `DATABASE_URL` resolves as `loomstack_app` on `loomstack-rls-validation`; the privileged URL is isolated to provisioning and never used for tests.
- Signed transaction-context HMAC implementation and fail-closed PostgreSQL verifier/customer-account RLS applied to the validation branch only. Exactly one matching private DB key is provisioned and verified through `loomstack_app`. See `docs/NEON_RLS_SECURITY_REMEDIATION.md`.
- Neon integration harness now requires `loomstack_app`, a context signing key, and all 11 synthetic fixture UUID variables when explicitly enabled; missing setup raises a pytest usage error.

- Deterministic mill OCR parsers consolidated in `backend/app/domain/ocr_parsers.py` with
  `ocr_service.py` orchestration; `backend/app/domain/integrations.py` reuses the canonical
  helpers without duplicating business rules.
- Mobile OCR client (`mobile/lib/api_client.dart`) restored with `uploadAndExtractOcr` and
  `reviewOcrJob`; misplaced `_reviewJob` handler moved into `_OcrWorkflowPageState` in
  `mobile/lib/main.dart`, and `google_mlkit_barcode_scanning` aligned to `^0.15.0` to match
  `google_mlkit_text_recognition: ^0.15.0`.
- Migrations `20261226_01` and `20261226_03` through `20261226_09` hardened for repeatability
  (`pg_constraint` checks, `DROP POLICY IF EXISTS`, orphan guard on `lr_record`), strict UUID
  regex backfill in `20261226_05`, signed-context RLS (`public.loomstack_context_is_valid()` plus
  active company/tenant membership), and removal of the unsigned permissive `inventory_unit`
  bypass policy from `20261226_08`.
- Public catalogue pagination now filters before slicing `(page, limit)` and returns `total`;
  public `specifications` strip reserved internal cost/margin keys.
- Signed worker transaction context helper (`apply_signed_transaction_context`) added in
  `backend/app/security/signed_context.py` and wired into `mill_notification_worker.py` when
  `DATABASE_CONTEXT_SIGNING_KEY` and `GMAIL_SYSTEM_USER_ID` are set.
- Read-only `SECURITY DEFINER` availability projection `public.catalogue_public_availability`
  added in migration `20261226_08` (returns aggregate metres/takas/rolls only for `PUBLISHED`
  products when `display_availability=TRUE`) and wired into public catalogue routes so
  `public.inventory_unit` stays fail-closed.
- Shared-store rate limiter (`backend/app/security/rate_limit.py`) supporting `REDIS_URL` with
  bounded in-memory fallback wired into public enquiry submission.
- Catalogue admin UI expanded with categories, checkbox bulk publish, product image
  listing/cover/reorder/delete (`GET`/`PATCH`/`DELETE` image routes), and enquiry status
  actions; public product detail page now includes specifications and an enquiry/share form.

## Verified

- Backend: 167 passed, 9 skipped (live Neon integration requires explicit opt-in and guarded validation connection).
- Opt-in Neon test gate check: confirmed `loomstack_app` URL and signing key are set; stopped cleanly on missing `LOOMSTACK_RLS_TEST_NO_TENANT_USER_ID` fixture UUID (no writes performed).
- Ruff: passed across `backend/app`, `backend/tests`, `backend/migrations`, and `backend/integrations`.
- Current security-remediation verification: earlier validation-branch run passed seven Neon integration tests through `loomstack_app`; no live Neon writes were made in this pass.
- Web: `eslint .` passed and `next build` passed (Next.js 15.5.31, 19/19 static pages).
- Git: `51a7ffe` and `0f0c9b2` committed earlier; latest milestone committed and pushed.
- Neon catalog identity and migration-history inspection passed earlier; no live schema writes were made in this pass.

## Remaining

- Flutter SDK is unavailable in this environment; Flutter analyzer, tests and Android build are not executed.
- LR, collection confirmation and supplier-return physical settlement.
- Persist canonical accounting ledger tables and post approved source journals; migration authority is not configured.
- Production OCR, barcode, Gmail and WhatsApp provider credentials and background outbox workers.
- Accounting posting engine and Tally migration workflows.
- Complete Flutter catalogue/scanning/offline workflows.
- Complete web catalogue, portal, reports and analytics.
- Live Neon validation, RLS policy hardening and migration reconciliation.
- Validation branch has 84 RLS-enabled tables and 36 policies after the approved signed-context/customer-account migration; customer account, customer identity and portal membership now force RLS. Positive company/customer fixture-based isolation passed all seven Neon integration tests.
- The legacy migration ledger has four rows, including one placeholder checksum; Alembic has no version table and revisions 20261226_01 through 20261226_05 have no approved baseline.
- Full Neon RLS, Solo/Meghaji, tenant, workflow, concurrency and query-plan tests remain blocked until canonical schema sources and restricted database test/migration roles are available.
- See `docs/NEON_RECONCILIATION_REPORT.md`, `docs/DATABASE_ARCHITECTURE.md`, `docs/DATABASE_SECURITY.md` and `docs/NEON_DEPLOYMENT.md`.
