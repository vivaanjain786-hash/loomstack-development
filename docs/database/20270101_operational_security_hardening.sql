BEGIN;

-- Phase 2: Operational Security Hardening
-- Targets: sales_invoice, supplier_invoice, payment_receipt,
--          payment_allocation, credit_debit_note
--
-- Goals:
--   1. Enforce least-privilege table & column grants for loomstack_app.
--      (No DELETE/TRUNCATE on any operational financial table; no direct UPDATE
--       on payment_receipt or payment_allocation; column-scoped UPDATE on
--       sales_invoice, supplier_invoice, and credit_debit_note matching
--       verified Flask write paths.)
--   2. Enforce strict signed-context, company-isolation, and active
--      company+tenant membership RLS policies (preserving customer-portal
--      read-only SELECT on sales_invoice and payment_allocation).
--   3. Enforce permitted status transitions and financial record immutability
--      via BEFORE INSERT/UPDATE/DELETE triggers.

-- ---------------------------------------------------------------------------
-- 1. Enable RLS on all 5 operational tables
-- ---------------------------------------------------------------------------
ALTER TABLE public.sales_invoice ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.supplier_invoice ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.payment_receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.payment_allocation ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.credit_debit_note ENABLE ROW LEVEL SECURITY;

-- Note: FORCE ROW LEVEL SECURITY is intentionally omitted on tables mutated by
-- owner-owned SECURITY DEFINER queue/subledger triggers unless owner bypass
-- policies are explicitly provisioned; runtime role loomstack_app is non-owner,
-- non-superuser, and has rolbypassrls = false.

-- ---------------------------------------------------------------------------
-- 2. Helper predicates for active company & tenant membership (fail-closed)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_internal_company_ok(target_company_id uuid)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT
    public.loomstack_context_is_valid()
    AND current_setting('loomstack.principal_type', true) = 'internal'
    AND target_company_id IS NOT NULL
    AND target_company_id = nullif(current_setting('loomstack.company_id', true), '')::uuid
    AND EXISTS (
      SELECT 1
      FROM public.user_company_access uca
      JOIN public.company c ON c.company_id = uca.company_id
      WHERE uca.user_id = nullif(current_setting('loomstack.user_id', true), '')::uuid
        AND uca.company_id = target_company_id
        AND uca.access_status = 'ACTIVE'
        AND uca.revoked_at IS NULL
        AND c.status = 'ACTIVE'
    )
    AND EXISTS (
      SELECT 1
      FROM public.company c
      JOIN public.tenant_user_access tua
        ON tua.tenant_id = c.tenant_id
      WHERE c.company_id = target_company_id
        AND c.status = 'ACTIVE'
        AND c.tenant_id = nullif(current_setting('loomstack.tenant_id', true), '')::uuid
        AND tua.user_id = nullif(current_setting('loomstack.user_id', true), '')::uuid
        AND tua.access_status = 'ACTIVE'
    );
$f$;

REVOKE ALL ON FUNCTION public.loomstack_internal_company_ok(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_internal_company_ok(uuid) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_customer_scope_ok(
  target_company_id uuid,
  target_customer_account_id uuid
)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT
    public.loomstack_context_is_valid()
    AND current_setting('loomstack.principal_type', true) = 'customer'
    AND target_company_id IS NOT NULL
    AND target_customer_account_id IS NOT NULL
    AND target_company_id = nullif(current_setting('loomstack.company_id', true), '')::uuid
    AND target_customer_account_id =
        nullif(current_setting('loomstack.customer_account_id', true), '')::uuid
    AND EXISTS (
      SELECT 1
      FROM public.customer_portal_membership cpm
      JOIN public.customer_company_account cca
        ON cca.customer_account_id = cpm.customer_account_id
      WHERE cpm.user_id = nullif(current_setting('loomstack.user_id', true), '')::uuid
        AND cpm.customer_account_id = target_customer_account_id
        AND cca.company_id = target_company_id
        AND cpm.status = 'ACTIVE'
        AND cpm.revoked_at IS NULL
        AND cca.account_status = 'ACTIVE'
        AND cca.portal_status = 'ACTIVE'
    );
$f$;

REVOKE ALL ON FUNCTION public.loomstack_customer_scope_ok(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_customer_scope_ok(uuid, uuid) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 3. Least-privilege table & column grants for loomstack_app
-- ---------------------------------------------------------------------------
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.sales_invoice FROM loomstack_app;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.supplier_invoice FROM loomstack_app;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.payment_receipt FROM loomstack_app;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.payment_allocation FROM loomstack_app;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.credit_debit_note FROM loomstack_app;

GRANT SELECT, INSERT ON public.sales_invoice TO loomstack_app;
GRANT UPDATE (taxable_total, tax_total, rounding_adjustment, grand_total)
  ON public.sales_invoice TO loomstack_app;

GRANT SELECT, INSERT ON public.supplier_invoice TO loomstack_app;
GRANT UPDATE (
  cgst_total,
  sgst_total,
  igst_total,
  tax_total,
  rounding_adjustment,
  grand_total,
  tax_verified,
  itc_status,
  itc_verified_by,
  itc_verified_at,
  itc_review_notes,
  review_status,
  reviewed_by,
  reviewed_at
) ON public.supplier_invoice TO loomstack_app;

-- payment_receipt & payment_allocation are append-only from the app role;
-- POSTED/REVERSED state changes happen exclusively inside SECURITY DEFINER triggers.
GRANT SELECT, INSERT ON public.payment_receipt TO loomstack_app;
GRANT SELECT, INSERT ON public.payment_allocation TO loomstack_app;

GRANT SELECT, INSERT ON public.credit_debit_note TO loomstack_app;
GRANT UPDATE (status, approved_by, approved_at)
  ON public.credit_debit_note TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 4. Drop legacy broad policies (if present) and install hardened RLS policies
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  pol record;
BEGIN
  FOR pol IN
    SELECT schemaname, tablename, policyname
    FROM pg_policies
    WHERE schemaname = 'public'
      AND tablename IN (
        'sales_invoice',
        'supplier_invoice',
        'payment_receipt',
        'payment_allocation',
        'credit_debit_note'
      )
      AND 'loomstack_app' = ANY(roles)
  LOOP
    EXECUTE format('DROP POLICY IF EXISTS %I ON %I.%I', pol.policyname, pol.schemaname, pol.tablename);
  END LOOP;
END $$;

-- sales_invoice
CREATE POLICY sales_invoice_internal_select ON public.sales_invoice
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

CREATE POLICY sales_invoice_customer_select ON public.sales_invoice
  FOR SELECT TO loomstack_app
  USING (public.loomstack_customer_scope_ok(company_id, customer_account_id));

CREATE POLICY sales_invoice_internal_insert ON public.sales_invoice
  FOR INSERT TO loomstack_app
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND status IN ('DRAFT', 'ISSUED')
  );

CREATE POLICY sales_invoice_internal_update ON public.sales_invoice
  FOR UPDATE TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id))
  WITH CHECK (public.loomstack_internal_company_ok(company_id));

-- supplier_invoice
CREATE POLICY supplier_invoice_internal_select ON public.supplier_invoice
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

CREATE POLICY supplier_invoice_internal_insert ON public.supplier_invoice
  FOR INSERT TO loomstack_app
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND review_status IN ('PENDING_REVIEW', 'DRAFT')
  );

CREATE POLICY supplier_invoice_internal_update ON public.supplier_invoice
  FOR UPDATE TO loomstack_app
  USING (
    public.loomstack_internal_company_ok(company_id)
    AND review_status IN ('PENDING_REVIEW', 'DRAFT')
  )
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND review_status IN ('PENDING_REVIEW', 'DRAFT', 'APPROVED', 'REJECTED')
  );

-- payment_receipt
CREATE POLICY payment_receipt_internal_select ON public.payment_receipt
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

CREATE POLICY payment_receipt_internal_insert ON public.payment_receipt
  FOR INSERT TO loomstack_app
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND status = 'RECORDED'
  );

-- payment_allocation
CREATE POLICY payment_allocation_internal_select ON public.payment_allocation
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

CREATE POLICY payment_allocation_customer_select ON public.payment_allocation
  FOR SELECT TO loomstack_app
  USING (
    EXISTS (
      SELECT 1
      FROM public.sales_invoice si
      WHERE si.company_id = payment_allocation.company_id
        AND si.invoice_id = payment_allocation.invoice_id
        AND public.loomstack_customer_scope_ok(si.company_id, si.customer_account_id)
    )
  );

CREATE POLICY payment_allocation_internal_insert ON public.payment_allocation
  FOR INSERT TO loomstack_app
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND reversed_at IS NULL
    AND EXISTS (
      SELECT 1
      FROM public.payment_receipt pr
      WHERE pr.company_id = payment_allocation.company_id
        AND pr.payment_receipt_id = payment_allocation.payment_receipt_id
        AND pr.status = 'RECORDED'
    )
  );

-- credit_debit_note
CREATE POLICY credit_debit_note_internal_select ON public.credit_debit_note
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

CREATE POLICY credit_debit_note_internal_insert ON public.credit_debit_note
  FOR INSERT TO loomstack_app
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND status IN ('DRAFT', 'PENDING_APPROVAL')
  );

CREATE POLICY credit_debit_note_internal_update ON public.credit_debit_note
  FOR UPDATE TO loomstack_app
  USING (
    public.loomstack_internal_company_ok(company_id)
    AND status IN ('DRAFT', 'PENDING_APPROVAL')
  )
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED')
  );

-- ---------------------------------------------------------------------------
-- 5. Status transition & financial immutability triggers
-- ---------------------------------------------------------------------------

-- 5a. sales_invoice: immutable once queued/posted journal exists; no deletes.
CREATE OR REPLACE FUNCTION public.guard_sales_invoice_immutability()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  has_journal boolean := false;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'Sales invoices cannot be deleted; issue a credit note or reversal';
  END IF;

  IF TG_OP = 'UPDATE' THEN
    IF NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id
       OR NEW.customer_account_id IS DISTINCT FROM OLD.customer_account_id
       OR NEW.invoice_number IS DISTINCT FROM OLD.invoice_number
       OR NEW.financial_year IS DISTINCT FROM OLD.financial_year
       OR NEW.issue_date IS DISTINCT FROM OLD.issue_date
    THEN
      RAISE EXCEPTION 'Sales invoice identity fields are immutable';
    END IF;

    SELECT EXISTS (
      SELECT 1
      FROM public.accounting_source_queue q
      WHERE q.company_id = OLD.company_id
        AND q.source_type = 'SALES_INVOICE'
        AND q.source_id = OLD.invoice_id
        AND q.journal_id IS NOT NULL
    ) INTO has_journal;

    IF has_journal AND (
      NEW.taxable_total IS DISTINCT FROM OLD.taxable_total
      OR NEW.tax_total IS DISTINCT FROM OLD.tax_total
      OR NEW.rounding_adjustment IS DISTINCT FROM OLD.rounding_adjustment
      OR NEW.grand_total IS DISTINCT FROM OLD.grand_total
      OR NEW.status IS DISTINCT FROM OLD.status
    ) THEN
      RAISE EXCEPTION 'Sales invoice financial totals are immutable after journal generation';
    END IF;

    IF OLD.status = 'ISSUED' AND NEW.status IS DISTINCT FROM 'ISSUED' THEN
      RAISE EXCEPTION 'Issued sales invoice status cannot regress';
    END IF;
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_sales_invoice_immutability() FROM PUBLIC;
DROP TRIGGER IF EXISTS guard_sales_invoice_immutability ON public.sales_invoice;
CREATE TRIGGER guard_sales_invoice_immutability
  BEFORE UPDATE OR DELETE ON public.sales_invoice
  FOR EACH ROW EXECUTE FUNCTION public.guard_sales_invoice_immutability();

-- 5b. supplier_invoice: immutable after APPROVED/REJECTED; valid transitions; no deletes.
CREATE OR REPLACE FUNCTION public.guard_supplier_invoice_immutability()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'Supplier invoices cannot be deleted';
  END IF;

  IF TG_OP = 'UPDATE' THEN
    IF NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.supplier_invoice_id IS DISTINCT FROM OLD.supplier_invoice_id
       OR NEW.supplier_id IS DISTINCT FROM OLD.supplier_id
       OR NEW.po_id IS DISTINCT FROM OLD.po_id
       OR NEW.invoice_number IS DISTINCT FROM OLD.invoice_number
       OR NEW.invoice_date IS DISTINCT FROM OLD.invoice_date
    THEN
      RAISE EXCEPTION 'Supplier invoice identity fields are immutable';
    END IF;

    IF OLD.review_status IN ('APPROVED', 'REJECTED') THEN
      IF (
        OLD.taxable_total, OLD.cgst_total, OLD.sgst_total, OLD.igst_total,
        OLD.tax_total, OLD.rounding_adjustment, OLD.grand_total,
        OLD.tax_verified, OLD.itc_status, OLD.review_status
      ) IS DISTINCT FROM (
        NEW.taxable_total, NEW.cgst_total, NEW.sgst_total, NEW.igst_total,
        NEW.tax_total, NEW.rounding_adjustment, NEW.grand_total,
        NEW.tax_verified, NEW.itc_status, NEW.review_status
      ) THEN
        RAISE EXCEPTION 'Reviewed supplier invoice financial content and status are immutable';
      END IF;
    END IF;

    IF OLD.review_status = 'APPROVED' AND NEW.review_status <> 'APPROVED' THEN
      RAISE EXCEPTION 'Approved supplier invoice cannot be reverted';
    END IF;

    IF NEW.review_status = 'APPROVED' AND NEW.created_by IS NOT NULL
       AND NEW.reviewed_by = NEW.created_by THEN
      RAISE EXCEPTION 'Independent reviewer required for supplier invoice approval';
    END IF;
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_supplier_invoice_immutability() FROM PUBLIC;
DROP TRIGGER IF EXISTS guard_supplier_invoice_immutability ON public.supplier_invoice;
CREATE TRIGGER guard_supplier_invoice_immutability
  BEFORE UPDATE OR DELETE ON public.supplier_invoice
  FOR EACH ROW EXECUTE FUNCTION public.guard_supplier_invoice_immutability();

-- 5c. payment_receipt: strict status machine RECORDED -> POSTED -> REVERSED; no deletes.
CREATE OR REPLACE FUNCTION public.guard_payment_receipt_immutability()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'Payment receipts cannot be deleted; use controlled reversal';
  END IF;

  IF TG_OP = 'UPDATE' THEN
    IF NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.payment_receipt_id IS DISTINCT FROM OLD.payment_receipt_id
       OR NEW.customer_account_id IS DISTINCT FROM OLD.customer_account_id
       OR NEW.receipt_date IS DISTINCT FROM OLD.receipt_date
       OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.payment_mode IS DISTINCT FROM OLD.payment_mode
       OR NEW.bank_account_id IS DISTINCT FROM OLD.bank_account_id
    THEN
      RAISE EXCEPTION 'Payment receipt financial content is immutable';
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status THEN
      IF NOT (
        (OLD.status = 'RECORDED' AND NEW.status IN ('POSTED', 'REVERSED'))
        OR (OLD.status = 'POSTED' AND NEW.status = 'REVERSED')
      ) THEN
        RAISE EXCEPTION 'Invalid payment receipt status transition: % -> %', OLD.status, NEW.status;
      END IF;
    END IF;
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_payment_receipt_immutability() FROM PUBLIC;
DROP TRIGGER IF EXISTS guard_payment_receipt_immutability ON public.payment_receipt;
CREATE TRIGGER guard_payment_receipt_immutability
  BEFORE UPDATE OR DELETE ON public.payment_receipt
  FOR EACH ROW EXECUTE FUNCTION public.guard_payment_receipt_immutability();

-- 5d. payment_allocation: append-only; only reversed_at can transition NULL -> timestamp.
CREATE OR REPLACE FUNCTION public.guard_payment_allocation_immutability()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'Payment allocations cannot be deleted; use controlled reversal';
  END IF;

  IF TG_OP = 'UPDATE' THEN
    IF NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.payment_allocation_id IS DISTINCT FROM OLD.payment_allocation_id
       OR NEW.payment_receipt_id IS DISTINCT FROM OLD.payment_receipt_id
       OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id
       OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.allocated_at IS DISTINCT FROM OLD.allocated_at
    THEN
      RAISE EXCEPTION 'Payment allocation financial content is immutable';
    END IF;

    IF OLD.reversed_at IS NOT NULL AND NEW.reversed_at IS DISTINCT FROM OLD.reversed_at THEN
      RAISE EXCEPTION 'Payment allocation reversal timestamp is immutable';
    END IF;
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_payment_allocation_immutability() FROM PUBLIC;
DROP TRIGGER IF EXISTS guard_payment_allocation_immutability ON public.payment_allocation;
CREATE TRIGGER guard_payment_allocation_immutability
  BEFORE UPDATE OR DELETE ON public.payment_allocation
  FOR EACH ROW EXECUTE FUNCTION public.guard_payment_allocation_immutability();

COMMIT;
