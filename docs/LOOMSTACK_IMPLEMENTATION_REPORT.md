# LoomStack implementation report

**As of:** 2026-12-26  
**Scope:** Repository state, local Git publication state, and a read-only check of the Neon validation branch.  
**Purpose:** Record what is implemented, what is partial or mocked, and the work still required before production.

## Executive summary

LoomStack is a substantial textile ERP application foundation, not a production-complete ERP. Its Flask API contains working implementations across master data, procurement, receipt/inventory, sales, invoicing, payment allocation, dispatch/returns, accounting journal logic, document capture, and integrations. A Next.js web app exposes operational workflows and a Flutter app provides mobile login, company selection, dashboard, and API-backed modules. The backend has a security-context framework and the Neon validation branch has materially improved signed-context RLS.

The main release blockers are migration authority and canonical schema reconciliation; production identity and account lifecycle; complete, reviewed RLS and grants across all business tables; durable accounting posting and reconciliation; real providers and background workers; mobile offline/scanning workflows; production operations and acceptance evidence. Some repository documents predate the current implementation and disagree with each other, so this report uses current source plus live read-only Neon evidence where available.

## Git and publication state

- Current branch is `main`, at local commit `3a885f6` (`Pass Neon signed-context integration tests`).
- The branch tracks `origin/main` and is **11 commits ahead**. These commits have not been pushed to `origin/main`.
- The worktree also has uncommitted changes in `backend/migrations/README.md`, `backend/migrations/drafts/20261226_signed_context_tenant_write_scope.sql`, and `backend/tests/test_postgres_security_integration.py`.
- New untracked files include `backend/migrations/ledger.py`, `backend/scripts/provision_neon_tenant_scope_fixture.py`, `backend/scripts/reconcile_neon_migration_history.py`, and `backend/tests/test_migration_ledger.py`.
- There is also an untracked file literally named `tatus --short`; it appears unrelated and should be reviewed before staging.
- Therefore the current report includes both committed-but-unpushed work and worktree-only changes. Neither category is present on the remote until pushed/committed as appropriate.

## Implemented capabilities

### Backend foundation and security

- Flask API with versioned routes, health liveness/readiness endpoints, structured errors, SQLAlchemy connections, configuration, and Alembic scaffolding.
- Request security decorators distinguish internal and customer principals, require server-side authentication, validate active user/company/customer membership, derive permission checks from role/permission records, and keep database context inside a transaction on one connection.
- Runtime database role validation rejects elevated roles such as the Neon owner and requires the configured restricted role.
- Transaction-local context includes user, tenant, company, customer account, and principal type. HMAC-SHA256 signed context support binds claims to the PostgreSQL backend PID and a short validity window.
- Idempotency support and migration-target guards are present. Migration scripts validate Neon target identity and role before writes.
- Important qualification: the signed verifier and customer/account policies are live on the validation branch, but this does not establish complete tenant isolation across every table or certify production security.

### Business workflows and API surface

- **Master data:** list/create mills, suppliers, and customers; list canonical catalogue designs; customer-facing catalogue.
- **Procurement:** create/list/read purchase orders, approve orders, enforce mill-specific rules and new-purchase freeze behavior, capture/approve mill confirmations, record supplier challans/invoices, review invoices, and link receipts to challans.
- **Receiving and inventory:** create goods receipts, verify receipts before posting, record partial counts and quarantined units, create inventory locations and adjustments, maintain stock movements, expose availability and movement projections, reserve stock for approved orders, and reserve backorders.
- **Sales:** create/list/read/approve sales orders, customer and internal enquiries, enquiry closure/history, and invoice issuance/download. Invoice logic includes company and financial-year numbering, discount confirmation, tax splitting, and rounding rules described in the implementation status and workflow code.
- **Payments and customer balances:** create receipts and invoice allocations, post the payment accounting event through the current domain path, and project customer outstanding balances.
- **Dispatch and returns:** create draft dispatches/lines, finalize customer challans with atomic company/FY numbering, create stock-out movement at finalization, record tracking/delivery status and documents, manage customer return cases and inspection, restore saleable stock, and create/approve credit/debit notes.
- **Accounting:** balanced idempotent journal-domain logic for sales invoices and customer payments, journal listing, policy configuration, and pending-post processing. Persistent accounting schema exists as an Alembic revision but was absent in the validation database snapshot documented before recent work; it must not be treated as safely deployed until schema/migration reconciliation proves otherwise.
- **Accounting additions:** company chart-of-accounts CRUD, posted-journal reversal, and a posted-line trial balance were added. The chart-of-accounts migration is source revision `20261226_06` and has not been applied or deployed by this implementation pass.
- **Digital catalogue:** public Solo/Meghaji-compatible slugged catalogues, published canonical
  inventory products, visibility settings, image metadata, GST-validated enquiries, enquiry
  management, quotations, favourites and draft sales-order conversion are implemented. Migration
  `20261226_08` and live object-storage configuration remain deployment prerequisites.
- **Accounting closure:** manual balanced journals, period open/close controls, reversal audit metadata,
  credit/debit-note posting, P&L, balance sheet, bank cash-flow, general ledger and accounting CSV
  export were added. Migration `20261226_07` has not been applied or deployed.
- **Integrations:** document upload/download URL endpoints and metadata confirmation; OCR job lifecycle, extraction/review and mill-specific parsing; Gmail message capture and procurement-confirmation processing; WhatsApp notification creation; barcode resolution; authenticated Gmail/WhatsApp webhook routes; outbox records and a manually invoked mock outbox processor.
- **Gmail/WhatsApp automation:** Gmail OAuth refresh/polling, mill-specific confirmation parsing,
  duplicate email protection, canonical outbox and notification records, exponential retries,
  Meta WhatsApp Cloud API delivery, webhook delivery-state tracking and admin status APIs are
  implemented. Live delivery requires authorized Google and Meta credentials.
- **OCR:** Tesseract image OCR, digital-PDF text extraction, optional Google Vision, mill-specific
  field parsing, confidence values, company-scoped job queues, web review, mobile ML Kit capture,
  and human approve/reject decisions are implemented. OCR approval remains a separate review event
  and cannot directly post inventory or accounting transactions.

### Web application

- Next.js/TypeScript app with login, session-backed API proxy, company workspace/dashboard and live API-health status.
- Operational pages/components for sales, procurement, inventory, dispatch, billing, accounting, catalogue, customer/supplier listings, and customer portal/login.
- API table and master-data form components are present. The web app is an API client; it does not connect directly to PostgreSQL.
- The implementation status document reports production build and lint passing at the time of that check. This report did not rerun them.

### Mobile application

- Flutter app with API client, login, company selection, dashboard, searchable API module lists, document upload support, and local storage service scaffolding.
- Dependencies include Drift/SQLite, ML Kit text recognition, image compression, crypto, and UUID support.
- The implementation status records that the Flutter SDK was unavailable for prior verification. Analyzer, Flutter tests, and Android build are therefore not established as passing. Complete offline sync, conflict handling, catalogue/scanning and field workflows remain unfinished.

### Tests and engineering checks already documented

- Backend tests cover business rules, billing/accounting, auth, tenant/security context, inventory, procurement, dispatch, idempotency, integrations, health, migration guards and opt-in PostgreSQL security integration.
- The latest status record reports 121 backend tests passing, seven opt-in Neon integration tests skipped by default, and Ruff passing; it separately reports the seven live Neon integration tests passing when explicitly enabled. Web build and lint were recorded as passing. These are historical repository claims, not freshly rerun in this report.

## Neon and PostgreSQL status

### Live validation branch check

A read-only query was made against project `round-sunset-88148264`, branch `loomstack-rls-validation` (`br-wandering-bar-bio3699x`), database `neondb`.

- Connected as `loomstack_app` for runtime-visible checks; owner-level access was used only to read the migration ledger, not to change data or schema.
- Public base tables: **84**.
- RLS policies: **36**, on **30** tables (runtime-role query).
- `schema_migrations` ledger: **six** entries: four legacy rows plus `20261226_signed_context_customer_rls` and `20261226_signed_context_tenant_write_scope`.
- The legacy `0001_db01_foundation` checksum remains a placeholder; the four original migration sources/checksums are not recoverable from this checkout. This keeps canonical baseline reconciliation open.
- Alembic revisions `20261226_01` through `20261226_05` were reported absent from the validation schema before signed-context remediation. No evidence reviewed here shows those revisions were applied. The ledger additions are separate from those Alembic revisions.
- The current validation-branch migration ledger rows and source checksums for the two signed-context migrations were confirmed by read-only inspection. No Neon schema/data writes were performed for this report.

### Implemented Neon security work

- Runtime connection is verified as `loomstack_app`, a non-superuser role without `BYPASSRLS`; the owner role is not used for runtime queries/tests.
- Signed transaction claims include identity and scope, backend PID, issued/expiry times, nonce, and HMAC-SHA256 signature. The key is kept outside source and in private database storage; the application role can execute the verifier but cannot read the private key table.
- Validation branch customer-account, customer-identity, and portal-membership access is covered by policy changes; those tables have forced RLS according to the remediation record.
- Existing policies that depend on context GUCs are gated by the signed verifier. The remediation notes describe seven successful opt-in restricted-role tests, including positive fixtures and cross-company/account/forgery denials.
- The tenant write-scope amendment is now documented as applied and recorded in the live ledger. Older `NEON_RECONCILIATION_REPORT.md`, `DATABASE_SECURITY.md`, `DATABASE_ARCHITECTURE.md`, and `IMPLEMENTATION_STATUS.md` passages still contain earlier 29-policy / not-applied states. Update them to remove contradictions.

### Neon work still required

1. Recover canonical sources and checksums for all four legacy migrations; replace the placeholder only through an approved, evidenced reconciliation.
2. Reconcile DB-00 and ERD-01 ownership decisions and establish a truthful baseline bridge between `schema_migrations` and Alembic. No Alembic stamp/replay should imply an unverified state.
3. Review all 84 tables for intended shared/company/customer/tenant access. 36 policies on 30 tables do not mean complete RLS coverage; 54 tables currently have no policy according to the live counts, and policy-less RLS tables deny ordinary role access.
4. Verify exact `FORCE ROW LEVEL SECURITY`, grants, policy predicates, and cross-company/tenant/customer behavior table by table. The pre-remediation report found zero forced-RLS tables globally; the remediation forces selected customer tables, not necessarily every table.
5. Review and remove unnecessary runtime grants, including audit mutation and migration-ledger write privileges where still present. Add append-only stock movement protections if required by canonical decisions.
6. Establish a restricted, dedicated migration role and a fully reconciled migration process. Do not use `neondb_owner` as the application or unreviewed migration role.
7. Run complete restricted-role integration and workflow tests on a disposable branch: tenant/company/customer isolation, Solo/Meghaji separation, rollback, pooled connection reset, concurrency, constraints, and query plans.
8. Promote to development only after the validation evidence is complete and promotion is explicitly authorized. Validation-branch work is not production approval.

## Incomplete, mocked, or not yet production-ready

### Identity and release security

- A token/session implementation and web login UI exist, but real provider choice, password/session policy, account recovery, email verification, MFA/step-up, rate limiting, cookie/CSRF configuration, deployment secret management and end-to-end lifecycle need production review/implementation.
- Configure and verify the trusted authenticators in each deployment; avoid relying on development/test injection paths.
- Complete RLS/policy/grant coverage and negative tests for every owned table, child table, background job, view, trigger and security-definer function.
- Define SaaS tenant/organization/legal-entity relationships with canonical schema sources. Tenant membership is currently an application callback/configuration point in code and is not a substitute for a complete canonical model.

### ERP workflow gaps

- LR/transport physical settlement, collection confirmation and supplier-return settlement remain listed as unfinished.
- Define and validate inventory valuation, costing, returns, reservation concurrency and cross-company financial invariants with business/accounting owners.
- Persist canonical general-ledger journals and post every approved source event, including reversals/adjustments; finish chart-of-accounts setup, close/reconciliation and Tally import/migration workflows.
- Expand web reports, analytics, catalogue and portal workflows beyond the current screens and endpoints.
- Finish Flutter catalogue, barcode/camera scanning, OCR capture/review, offline draft persistence, sync, retries and conflict resolution.

### Integrations and operations

- Gmail, WhatsApp and outbox paths include mock adapters. Configure real provider credentials, consent/webhook verification, retries and delivery-state handling. OCR uses Tesseract or Google Vision configuration; live OCR availability still depends on the deployed executable or Google credentials.
- Add durable background workers/schedulers for OCR, outbox delivery, email/WhatsApp and retries. Current outbox processing is an API-triggered mock path, not an operated worker system.
- Production object-storage configuration, lifecycle/retention, encryption, malware scanning, upload limits and restore procedures need completion and verification.
- Select and deploy hosting, environment secrets, observability/alerts, backups, restore drills, incident response and capacity controls.
- Complete end-to-end and acceptance testing with representative data and signed business/accounting approval.

## Recommended order of work

1. **Publish and reconcile current changes:** review the untracked `tatus --short` artifact and all worktree diffs, commit intended migration-ledger/tenant-scope changes, then push the 11 local commits plus intended new commit(s). Confirm remote tracking state afterward.
2. **Make documentation consistent:** update older Neon/security/status docs against the live 84-table/36-policy/six-ledger-entry state and label validation-only evidence clearly.
3. **Close schema authority:** obtain canonical DB-00/ERD-01 and legacy migration sources/checksums, reconcile schema ownership, and establish an auditable baseline/migration chain without stamping assumptions.
4. **Finish database controls:** dedicated migration role, least-privilege grant review, full table policy matrix, RLS/forced-RLS verification, append-only controls and complete restricted-role test fixtures.
5. **Finish accounting and business workflows:** persist/post the full canonical ledger, implement the remaining settlement flows, and validate financial/inventory invariants.
6. **Productionize auth and integrations:** real provider setup, secure session lifecycle, workers, object storage controls, observability and restore drills.
7. **Finish mobile/web product workflows and release acceptance:** offline/scanning, reports/analytics, end-to-end tests, Android/web deployment and controlled production readiness review.

- **2026-12-28 hardening pass:**
  - Committed `51a7ffe` (`Complete deterministic mill OCR parsers and fix mobile OCR client`), consolidating `ocr_service.py`, eliminating duplicate rule helpers between `integrations.py` and `ocr_parsers.py`, fixing Ruff issues across OCR modules, restoring `mobile/lib/api_client.dart` with `uploadAndExtractOcr` and `reviewOcrJob`, moving `_reviewJob` into `_OcrWorkflowPageState` with missing imports added in `mobile/lib/main.dart`, and aligning `google_mlkit_barcode_scanning` to `^0.15.0`.
  - Hardened migrations `20261226_01` and `20261226_03`–`20261226_09` with repeatable constraint/policy guards, strict UUID backfill regex (`20261226_05`), `public.loomstack_context_is_valid()` plus active company/tenant membership predicates targeting `loomstack_app`, narrow read-only public catalogue policies (`status = 'PUBLISHED'`), and removed the unsigned permissive `catalogue_inventory_public_company` bypass policy on `public.inventory_unit` (`20261226_08`). Added `backend/tests/test_migration_security_guards.py`.
  - Fixed `public_products` pagination in `backend/app/routes/catalogue.py` to filter before slicing and return `total`, and sanitized public `specifications` to strip internal cost/margin keys.
  - Note: `mill_notification_worker.py` now signs transaction context via `apply_signed_transaction_context` when `DATABASE_CONTEXT_SIGNING_KEY` and `GMAIL_SYSTEM_USER_ID` are set, and `20261226_08` exposes the read-only `SECURITY DEFINER` `public.catalogue_public_availability` projection so `public.inventory_unit` stays fail-closed.
  - Added shared-store Redis rate limiting (`backend/app/security/rate_limit.py`, fallback to bounded in-process windows when `REDIS_URL` is unset), admin image list/reorder/cover/delete APIs and UI, category and checkbox bulk-publish UI, and product-detail enquiry/share form (`web/src/components/PublicProductEnquiry.tsx`).
  - Opt-in Neon check confirmed `loomstack_app`, signing key, and 11/12 fixture UUIDs are configured; the harness stopped cleanly on missing `LOOMSTACK_RLS_TEST_NO_TENANT_USER_ID`.
  - Verification: Ruff passed across `backend/app`, `backend/tests`, `backend/migrations`, and `backend/integrations`; backend pytest passed (`167 passed, 9 skipped`); web `eslint .` and `next build` passed (Next.js 15.5.31, 19/19 static pages). Flutter SDK, live Gmail OAuth credentials, live Meta WhatsApp credentials, live S3 credentials, and an approved restricted migration role remain unavailable in this environment.

## Evidence and limitations

This report is based on checked-in source/docs, Git status/log, and read-only queries to the named Neon validation branch. It does not inspect secret values, make database changes, run builds/tests, certify production security, or assert that unpushed work exists on GitHub. Repository docs have stale and conflicting snapshots; the live Neon figures above should be treated as current for the validation branch at the time of inspection.
