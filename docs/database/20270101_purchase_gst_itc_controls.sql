BEGIN;

-- 1. Extend supplier_invoice with verified GST components, rounding, ITC review, and audit fields.
ALTER TABLE public.supplier_invoice
  ADD COLUMN IF NOT EXISTS due_date date,
  ADD COLUMN IF NOT EXISTS supplier_state_code text,
  ADD COLUMN IF NOT EXISTS place_of_supply_state_code text,
  ADD COLUMN IF NOT EXISTS cgst_total numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS sgst_total numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS igst_total numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS rounding_adjustment numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS itc_status text NOT NULL DEFAULT 'PENDING_REVIEW',
  ADD COLUMN IF NOT EXISTS itc_verified_by uuid REFERENCES public.app_user(user_id),
  ADD COLUMN IF NOT EXISTS itc_verified_at timestamptz,
  ADD COLUMN IF NOT EXISTS itc_review_notes text,
  ADD COLUMN IF NOT EXISTS tax_verified boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS created_by uuid REFERENCES public.app_user(user_id),
  ADD COLUMN IF NOT EXISTS reviewed_by uuid REFERENCES public.app_user(user_id),
  ADD COLUMN IF NOT EXISTS reviewed_at timestamptz;

ALTER TABLE public.supplier_invoice_line
  ADD COLUMN IF NOT EXISTS gst_rate numeric(7,4),
  ADD COLUMN IF NOT EXISTS cgst_amount numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS sgst_amount numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS igst_amount numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS tax_components jsonb NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS itc_status text NOT NULL DEFAULT 'PENDING_REVIEW';

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.supplier_invoice'::regclass
      AND conname = 'supplier_invoice_gst_nonneg_check'
  ) THEN
    ALTER TABLE public.supplier_invoice
      ADD CONSTRAINT supplier_invoice_gst_nonneg_check
      CHECK (cgst_total >= 0 AND sgst_total >= 0 AND igst_total >= 0);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.supplier_invoice'::regclass
      AND conname = 'supplier_invoice_itc_status_check'
  ) THEN
    ALTER TABLE public.supplier_invoice
      ADD CONSTRAINT supplier_invoice_itc_status_check
      CHECK (itc_status IN ('ELIGIBLE', 'INELIGIBLE', 'PENDING_REVIEW'));
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.supplier_invoice'::regclass
      AND conname = 'supplier_invoice_itc_verified_check'
  ) THEN
    ALTER TABLE public.supplier_invoice
      ADD CONSTRAINT supplier_invoice_itc_verified_check
      CHECK (
        itc_status = 'PENDING_REVIEW'
        OR (itc_verified_by IS NOT NULL AND itc_verified_at IS NOT NULL)
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.supplier_invoice'::regclass
      AND conname = 'supplier_invoice_tax_verified_totals_check'
  ) THEN
    ALTER TABLE public.supplier_invoice
      ADD CONSTRAINT supplier_invoice_tax_verified_totals_check
      CHECK (
        NOT tax_verified
        OR (
          taxable_total IS NOT NULL
          AND tax_total IS NOT NULL
          AND grand_total IS NOT NULL
          AND cgst_total + sgst_total + igst_total = tax_total
          AND taxable_total + tax_total + rounding_adjustment = grand_total
        )
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.supplier_invoice_line'::regclass
      AND conname = 'supplier_invoice_line_gst_nonneg_check'
  ) THEN
    ALTER TABLE public.supplier_invoice_line
      ADD CONSTRAINT supplier_invoice_line_gst_nonneg_check
      CHECK (
        cgst_amount >= 0 AND sgst_amount >= 0 AND igst_amount >= 0
        AND (gst_rate IS NULL OR gst_rate >= 0)
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.supplier_invoice_line'::regclass
      AND conname = 'supplier_invoice_line_itc_status_check'
  ) THEN
    ALTER TABLE public.supplier_invoice_line
      ADD CONSTRAINT supplier_invoice_line_itc_status_check
      CHECK (itc_status IN ('ELIGIBLE', 'INELIGIBLE', 'PENDING_REVIEW'));
  END IF;
END $$;

-- 2. Upgrade generate_invoice_journal to enforce verified Purchase GST, ITC classification,
--    and signed rounding adjustments using explicit company-configured ledger mappings.
CREATE OR REPLACE FUNCTION public.generate_invoice_journal(cid uuid, kind text, sid uuid)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
DECLARE
  jid uuid;
  dt date;
  total numeric;
  net numeric;
  tax numeric;
  pid uuid;
  rec record;
  aid uuid;
  n integer := 0;
  actor uuid;
  rounding numeric := 0;
  cgst numeric := 0;
  sgst numeric := 0;
  igst numeric := 0;
  inv_itc_status text := 'PENDING_REVIEW';
  tax_verified_flag boolean := false;
  line_count integer := 0;
  line_cgst numeric := 0;
  line_sgst numeric := 0;
  line_igst numeric := 0;
  eligible_cgst numeric := 0;
  eligible_sgst numeric := 0;
  eligible_igst numeric := 0;
  ineligible_tax numeric := 0;
  pending_tax numeric := 0;
BEGIN
  IF public.accounting_has_capability(cid, 'DRAFT') IS DISTINCT FROM true THEN
    RAISE EXCEPTION 'Draft capability required';
  END IF;

  actor := nullif(current_setting('loomstack.user_id', true), '')::uuid;

  SELECT journal_id INTO jid
  FROM public.accounting_source_queue
  WHERE company_id = cid AND source_type = kind AND source_id = sid
  FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Source not queued';
  END IF;
  IF jid IS NOT NULL THEN
    RETURN jid;
  END IF;

  IF kind = 'SALES_INVOICE' THEN
    SELECT issue_date, grand_total, taxable_total, tax_total, rounding_adjustment
    INTO STRICT dt, total, net, tax, rounding
    FROM public.sales_invoice
    WHERE company_id = cid AND invoice_id = sid AND status = 'ISSUED';

    SELECT
      COALESCE(SUM((tax_components->>'CGST')::numeric), 0),
      COALESCE(SUM((tax_components->>'SGST')::numeric), 0),
      COALESCE(SUM((tax_components->>'IGST')::numeric), 0)
    INTO cgst, sgst, igst
    FROM public.sales_invoice_line
    WHERE invoice_id = sid;

    IF cgst < 0 OR sgst < 0 OR igst < 0 OR cgst + sgst + igst <> tax THEN
      RAISE EXCEPTION 'GST breakdown mismatch';
    END IF;
    IF total IS NULL OR net IS NULL OR tax IS NULL OR total <= 0 OR net < 0 OR tax < 0
       OR rounding IS NULL OR total <> net + tax + rounding THEN
      RAISE EXCEPTION 'Invoice requires explicit rounding or tax review';
    END IF;

    SELECT period_id INTO STRICT pid
    FROM public.accounting_period
    WHERE company_id = cid AND dt BETWEEN starts_on AND ends_on AND status = 'OPEN';

    INSERT INTO public.journal_entry(
      company_id, period_id, accounting_date, voucher_type,
      source_key, origin, created_by
    )
    VALUES (
      cid, pid, dt, kind,
      lower(kind) || ':' || sid, 'NATIVE', actor
    )
    RETURNING journal_id INTO jid;

    FOR rec IN
      SELECT * FROM (VALUES
        ('receivables', total, 0::numeric),
        ('revenue', 0::numeric, net),
        ('cgst_payable', 0::numeric, cgst),
        ('sgst_payable', 0::numeric, sgst),
        ('igst_payable', 0::numeric, igst),
        ('rounding_gain', 0::numeric, GREATEST(rounding, 0)),
        ('rounding_loss', GREATEST(-rounding, 0), 0::numeric)
      ) AS v(role, d, c)
      WHERE d + c > 0
    LOOP
      SELECT m.account_id INTO STRICT aid
      FROM public.accounting_source_mapping m
      JOIN public.ledger_account a USING (company_id, account_id)
      WHERE m.company_id = cid
        AND m.source_type = kind
        AND m.account_role = rec.role
        AND a.active;
      n := n + 1;
      INSERT INTO public.journal_entry_line(company_id, journal_id, line_no, account_id, debit, credit)
      VALUES (cid, jid, n, aid, rec.d, rec.c);
    END LOOP;

  ELSIF kind = 'SUPPLIER_INVOICE' THEN
    SELECT
      invoice_date, grand_total, taxable_total, tax_total,
      cgst_total, sgst_total, igst_total, rounding_adjustment,
      itc_status, tax_verified
    INTO STRICT
      dt, total, net, tax,
      cgst, sgst, igst, rounding,
      inv_itc_status, tax_verified_flag
    FROM public.supplier_invoice
    WHERE company_id = cid
      AND supplier_invoice_id = sid
      AND review_status = 'APPROVED'
      AND btrim(currency_code) = 'INR';

    IF NOT tax_verified_flag THEN
      RAISE EXCEPTION 'Supplier invoice GST components require verification';
    END IF;
    IF cgst < 0 OR sgst < 0 OR igst < 0 OR cgst + sgst + igst <> tax THEN
      RAISE EXCEPTION 'Purchase GST breakdown mismatch';
    END IF;
    IF total IS NULL OR net IS NULL OR tax IS NULL OR total <= 0 OR net < 0 OR tax < 0
       OR rounding IS NULL OR total <> net + tax + rounding THEN
      RAISE EXCEPTION 'Invoice requires explicit rounding or tax review';
    END IF;

    SELECT
      COUNT(*),
      COALESCE(SUM(cgst_amount), 0),
      COALESCE(SUM(sgst_amount), 0),
      COALESCE(SUM(igst_amount), 0),
      COALESCE(SUM(CASE WHEN itc_status = 'ELIGIBLE' THEN cgst_amount ELSE 0 END), 0),
      COALESCE(SUM(CASE WHEN itc_status = 'ELIGIBLE' THEN sgst_amount ELSE 0 END), 0),
      COALESCE(SUM(CASE WHEN itc_status = 'ELIGIBLE' THEN igst_amount ELSE 0 END), 0),
      COALESCE(SUM(CASE WHEN itc_status = 'INELIGIBLE'
                        THEN cgst_amount + sgst_amount + igst_amount ELSE 0 END), 0),
      COALESCE(SUM(CASE WHEN itc_status = 'PENDING_REVIEW'
                        THEN cgst_amount + sgst_amount + igst_amount ELSE 0 END), 0)
    INTO
      line_count, line_cgst, line_sgst, line_igst,
      eligible_cgst, eligible_sgst, eligible_igst,
      ineligible_tax, pending_tax
    FROM public.supplier_invoice_line
    WHERE supplier_invoice_id = sid;

    IF line_count > 0 AND (line_cgst <> 0 OR line_sgst <> 0 OR line_igst <> 0) THEN
      IF line_cgst <> cgst OR line_sgst <> sgst OR line_igst <> igst THEN
        RAISE EXCEPTION 'Supplier invoice line GST totals do not match header';
      END IF;
    ELSE
      IF inv_itc_status = 'ELIGIBLE' THEN
        eligible_cgst := cgst;
        eligible_sgst := sgst;
        eligible_igst := igst;
      ELSIF inv_itc_status = 'INELIGIBLE' THEN
        ineligible_tax := cgst + sgst + igst;
      ELSE
        pending_tax := cgst + sgst + igst;
      END IF;
    END IF;

    SELECT period_id INTO STRICT pid
    FROM public.accounting_period
    WHERE company_id = cid AND dt BETWEEN starts_on AND ends_on AND status = 'OPEN';

    INSERT INTO public.journal_entry(
      company_id, period_id, accounting_date, voucher_type,
      source_key, origin, created_by
    )
    VALUES (
      cid, pid, dt, kind,
      lower(kind) || ':' || sid, 'NATIVE', actor
    )
    RETURNING journal_id INTO jid;

    -- Purchase entry:
    --   Dr purchase (net)
    --   Dr cgst_input_itc / sgst_input_itc / igst_input_itc (eligible ITC)
    --   Dr ineligible_itc (ineligible ITC)
    --   Dr pending_itc_review (pending-review ITC; fails closed if unmapped)
    --   Dr rounding_loss (positive rounding)
    --   Cr payables (total)
    --   Cr rounding_gain (negative rounding)
    FOR rec IN
      SELECT * FROM (VALUES
        ('payables', 0::numeric, total),
        ('purchase', net, 0::numeric),
        ('cgst_input_itc', eligible_cgst, 0::numeric),
        ('sgst_input_itc', eligible_sgst, 0::numeric),
        ('igst_input_itc', eligible_igst, 0::numeric),
        ('ineligible_itc', ineligible_tax, 0::numeric),
        ('pending_itc_review', pending_tax, 0::numeric),
        ('rounding_loss', GREATEST(rounding, 0), 0::numeric),
        ('rounding_gain', 0::numeric, GREATEST(-rounding, 0))
      ) AS v(role, d, c)
      WHERE d + c > 0
    LOOP
      SELECT m.account_id INTO STRICT aid
      FROM public.accounting_source_mapping m
      JOIN public.ledger_account a USING (company_id, account_id)
      WHERE m.company_id = cid
        AND m.source_type = kind
        AND m.account_role = rec.role
        AND a.active;
      n := n + 1;
      INSERT INTO public.journal_entry_line(company_id, journal_id, line_no, account_id, debit, credit)
      VALUES (cid, jid, n, aid, rec.d, rec.c);
    END LOOP;
  ELSE
    RAISE EXCEPTION 'Unsupported invoice type';
  END IF;

  UPDATE public.accounting_source_queue
  SET journal_id = jid
  WHERE company_id = cid AND source_type = kind AND source_id = sid;

  RETURN jid;
END $f$;

REVOKE ALL ON FUNCTION public.generate_invoice_journal(uuid, text, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.generate_invoice_journal(uuid, text, uuid) TO loomstack_app;

COMMIT;
