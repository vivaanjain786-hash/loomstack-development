BEGIN;

-- Provisional Accounting Policy Registry, Period Reopen Audit Log,
-- Tally Staging RLS Policies, and Performance Indexes.
--
-- IMPORTANT: Provisional policy rows are explicitly flagged
--   approval_status = 'PROVISIONAL_PENDING_CA_REVIEW', ca_approved = false.
-- Never misrepresent provisional policies as CA-approved production policy.

-- ---------------------------------------------------------------------------
-- 1. Provisional Accounting Policy Configuration (per company)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.accounting_policy_config (
  company_id uuid PRIMARY KEY REFERENCES public.company(company_id),
  accounting_basis text NOT NULL DEFAULT 'ACCRUAL'
    CHECK (accounting_basis IN ('ACCRUAL', 'CASH')),
  inventory_valuation_method text NOT NULL DEFAULT 'WEIGHTED_AVERAGE'
    CHECK (inventory_valuation_method IN ('WEIGHTED_AVERAGE', 'FIFO')),
  financial_year_start_month integer NOT NULL DEFAULT 4
    CHECK (financial_year_start_month BETWEEN 1 AND 12),
  gst_rounding_policy text NOT NULL DEFAULT 'EXPLICIT_ROUNDING_COMPONENT'
    CHECK (gst_rounding_policy IN ('EXPLICIT_ROUNDING_COMPONENT', 'MANUAL_ONLY')),
  approval_status text NOT NULL DEFAULT 'PROVISIONAL_PENDING_CA_REVIEW'
    CHECK (approval_status IN ('PROVISIONAL_PENDING_CA_REVIEW', 'CA_APPROVED')),
  ca_approved boolean NOT NULL DEFAULT false,
  ca_approved_by uuid REFERENCES public.app_user(user_id),
  ca_approved_at timestamptz,
  notes text,
  updated_by uuid REFERENCES public.app_user(user_id),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (
    (NOT ca_approved AND approval_status = 'PROVISIONAL_PENDING_CA_REVIEW')
    OR (ca_approved AND approval_status = 'CA_APPROVED' AND ca_approved_by IS NOT NULL AND ca_approved_at IS NOT NULL)
  )
);

ALTER TABLE public.accounting_policy_config ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.accounting_policy_config FROM PUBLIC, loomstack_app;

DROP POLICY IF EXISTS accounting_policy_config_read ON public.accounting_policy_config;
CREATE POLICY accounting_policy_config_read ON public.accounting_policy_config
  FOR SELECT TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'READ'));

DROP POLICY IF EXISTS accounting_policy_config_write ON public.accounting_policy_config;
CREATE POLICY accounting_policy_config_write ON public.accounting_policy_config
  FOR ALL TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'CONFIGURE'))
  WITH CHECK (public.accounting_has_capability(company_id, 'CONFIGURE'));

GRANT SELECT, INSERT, UPDATE ON public.accounting_policy_config TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 2. Immutable Audit Log for Authorized Accounting Period Reopenings
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.accounting_period_reopen_audit (
  audit_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL REFERENCES public.company(company_id),
  period_id uuid NOT NULL,
  previous_status text NOT NULL,
  new_status text NOT NULL,
  reason text NOT NULL CHECK (length(btrim(reason)) >= 5),
  reopened_by uuid NOT NULL REFERENCES public.app_user(user_id),
  reopened_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (company_id, period_id)
    REFERENCES public.accounting_period(company_id, period_id)
);

ALTER TABLE public.accounting_period_reopen_audit ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.accounting_period_reopen_audit FROM PUBLIC, loomstack_app;

DROP POLICY IF EXISTS period_reopen_audit_read ON public.accounting_period_reopen_audit;
CREATE POLICY period_reopen_audit_read ON public.accounting_period_reopen_audit
  FOR SELECT TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'READ'));

DROP POLICY IF EXISTS period_reopen_audit_insert ON public.accounting_period_reopen_audit;
CREATE POLICY period_reopen_audit_insert ON public.accounting_period_reopen_audit
  FOR INSERT TO loomstack_app
  WITH CHECK (
    public.accounting_has_capability(company_id, 'CONFIGURE')
    AND reopened_by = nullif(current_setting('loomstack.user_id', true), '')::uuid
  );

-- Append-only: no UPDATE, DELETE, or TRUNCATE granted.
GRANT SELECT, INSERT ON public.accounting_period_reopen_audit TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 3. RLS Policies for Tally Historical Migration Staging Tables
--    (Tally is historical migration staging only — never parallel accounting.)
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY[
    'tally_source_archive',
    'tally_migration_batch',
    'tally_staging_record',
    'tally_migration_exception',
    'tally_posted_reference',
    'tally_reconciliation_check'
  ] LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', tbl);
    EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, loomstack_app', tbl);
    EXECUTE format('DROP POLICY IF EXISTS tally_read ON public.%I', tbl);
    EXECUTE format(
      'CREATE POLICY tally_read ON public.%I FOR SELECT TO loomstack_app '
      'USING (public.accounting_has_capability(company_id, ''READ''))',
      tbl
    );
    EXECUTE format('DROP POLICY IF EXISTS tally_configure_insert ON public.%I', tbl);
    EXECUTE format(
      'CREATE POLICY tally_configure_insert ON public.%I FOR INSERT TO loomstack_app '
      'WITH CHECK (public.accounting_has_capability(company_id, ''CONFIGURE''))',
      tbl
    );
    EXECUTE format('GRANT SELECT, INSERT ON public.%I TO loomstack_app', tbl);
  END LOOP;
END $$;

DROP POLICY IF EXISTS tally_staging_record_update ON public.tally_staging_record;
CREATE POLICY tally_staging_record_update ON public.tally_staging_record
  FOR UPDATE TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'CONFIGURE'))
  WITH CHECK (public.accounting_has_capability(company_id, 'CONFIGURE'));
GRANT UPDATE (status, mapped_payload) ON public.tally_staging_record TO loomstack_app;

DROP POLICY IF EXISTS tally_migration_batch_update ON public.tally_migration_batch;
CREATE POLICY tally_migration_batch_update ON public.tally_migration_batch
  FOR UPDATE TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'CONFIGURE'))
  WITH CHECK (public.accounting_has_capability(company_id, 'CONFIGURE'));
GRANT UPDATE (status) ON public.tally_migration_batch TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 4. Performance Indexes for High-Frequency ERP & Accounting Queries
-- ---------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS ix_journal_entry_company_status_date
  ON public.journal_entry (company_id, status, accounting_date DESC);

CREATE INDEX IF NOT EXISTS ix_accounting_source_queue_pending
  ON public.accounting_source_queue (company_id, source_type, queued_at)
  WHERE journal_id IS NULL;

CREATE INDEX IF NOT EXISTS ix_sales_invoice_company_customer_status
  ON public.sales_invoice (company_id, customer_account_id, status);

CREATE INDEX IF NOT EXISTS ix_supplier_invoice_company_review_itc
  ON public.supplier_invoice (company_id, review_status, itc_status);

CREATE INDEX IF NOT EXISTS ix_payment_receipt_company_customer_status
  ON public.payment_receipt (company_id, customer_account_id, status);

CREATE INDEX IF NOT EXISTS ix_accounting_period_company_dates
  ON public.accounting_period (company_id, starts_on, ends_on);

COMMIT;
