# Production Readiness Checklist (Do NOT Deploy Until Signed Off)

## Database & Migration Authority
- [x] Dedicated non-owner, non-runtime migration role (`loomstack_migrator`) provisioned and verified on Neon validation (`NOSUPERUSER`, `NOBYPASSRLS`, zero privileged memberships, append-only `schema_migrations`). Production role provisioning remains pending authorization.
- [ ] `migration_runner.py replay` verified on an empty isolated validation database (pending external Postgres / disposable Neon branch).
- [x] Pending migrations (`operational_security_hardening`, `customer_portal_onboarding`, `provisional_policies_and_audit`, `auth_hardening_and_sessions`, `gmail_email_verification_and_dispatch`, `fix_auth_conflict_target`) applied and verified idempotent on Neon validation branch (`49/49 applied-verified`, `4/4 legacy-preserved`).
- [x] Live Gmail API sending provider (`gmail.send`, sender `meghajico@gmail.com`) wired separately from `gmail.readonly`, with 11 responsive HTML/text templates, auto token refresh, bounded retries, timeouts, keyed HMAC-SHA256 5-minute OTP verification, and atomic password-reset OTP verified live.
- [ ] Remaining external providers (WhatsApp Cloud API / SMS, GST verification, S3/R2 object storage) provisioned and tested end-to-end.
- [x] Pre-authentication hardened on Neon validation: `loomstack_app` denied direct access to `app_user` (including `password_hash`) and all `auth_*` tables; single-identity lookup via `SECURITY DEFINER`, server-side revocable sessions, expiring single-use activation/reset tokens, OTP challenges, TOTP MFA, recovery codes, rate limiting, and signed `customer_onboarding` pre-membership claim context verified live.
- [ ] Activate chosen staff/owner accounts via `backend/scripts/activate_staff_user.py` (hidden password prompt; never default passwords).
- [ ] Automated Neon point-in-time recovery / backup schedule and restore drill completed.
- [ ] Rollback SQL / snapshot strategy verified before cutover.

## Security & Credentials
- [ ] Strong unique `SECRET_KEY`, `DATABASE_CONTEXT_SIGNING_KEY`, and `LOOMSTACK_CONTEXT_SIGNING_KEY` stored in secret manager (no dev fallbacks).
- [x] On Neon validation, `loomstack_app` confirmed non-superuser, `rolbypassrls = false`, no `DELETE`/`TRUNCATE` on financial tables, append-only `payment_receipt`/`payment_allocation`/`accounting_period_reopen_audit`, no access to `loomstack_private.context_signing_key` or `schema_migrations` writes (25/25 live security assertions passed). Re-verify on production before cutover.
- [ ] Production Android release keystore configured via CI secrets (do not use debug signing).
- [ ] HTTPS enforced everywhere (`cleartextTrafficPermitted="false"` verified in release APK).
- [ ] External provider credentials (Email/SMTP/Gmail, WhatsApp Cloud API, GST verification, S3/R2 object storage) provisioned and tested end-to-end.

## CA & Accounting Approval Gate
- [ ] Formal CA review and sign-off on every policy in `docs/PROVISIONAL_ACCOUNTING_POLICIES.md`.
- [ ] `accounting_policy_config.ca_approved` flipped from `false` to `true` ONLY after written CA approval.
- [ ] Verified opening balances and real bank accounts configured (zero provisional placeholders).
- [ ] Tally historical migration reconciled (`tally_reconciliation_check` variances = 0 or explained/approved).

## Business Acceptance Testing (15 Core Scenarios)
- [ ] PO → confirmation → GRN → stock → supplier invoice → payable.
- [ ] Enquiry → approved SO → reservation → GST invoice → dispatch → receivable.
- [ ] Payment → allocation → posted journal → updated balance.
- [ ] Customer advance → unapplied receipt → subsequent allocation.
- [ ] Sales return → stock adjustment → credit note → adjusted receivable.
- [ ] Supplier return → inventory adjustment → settlement.
- [ ] Payment reversal → restored balance.
- [ ] Customer onboarding (missing contact master → staff invite → verified email/phone/MFA → portal unlock).
- [ ] Owner dashboard → approval → posting → updated financial statements.
- [ ] Cross-company unauthorized access denied with zero leakage.
- [ ] Stock count → adjustment → updated ledger & valuation.
- [ ] Supplier payment → payable allocation → updated balance.
- [ ] Bank statement import → reconciliation → verified bank ledger.
- [ ] Period closing → unauthorized posting blocked → audited reopen works only for `SOFT_CLOSED`.
- [ ] Historical Tally import → staging → duplicate detection → approval → reconciliation.
