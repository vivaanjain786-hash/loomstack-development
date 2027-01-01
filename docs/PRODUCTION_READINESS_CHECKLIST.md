# Production Readiness Checklist (Do NOT Deploy Until Signed Off)

## Database & Migration Authority
- [ ] Dedicated non-owner, non-runtime migration role provisioned for production.
- [ ] `migration_runner.py replay` verified on an empty isolated validation database.
- [ ] Pending migrations (`operational_security_hardening`, `customer_portal_onboarding`, `provisional_policies_and_audit`) applied and verified on validation branch first.
- [ ] Automated Neon point-in-time recovery / backup schedule and restore drill completed.
- [ ] Rollback SQL / snapshot strategy verified before cutover.

## Security & Credentials
- [ ] Strong unique `SECRET_KEY`, `DATABASE_CONTEXT_SIGNING_KEY`, and `LOOMSTACK_CONTEXT_SIGNING_KEY` stored in secret manager (no dev fallbacks).
- [ ] `loomstack_app` confirmed non-superuser, `rolbypassrls = false`, no `DELETE`/`TRUNCATE` on financial tables, no access to `loomstack_private.context_signing_key` or `schema_migrations` writes.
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
