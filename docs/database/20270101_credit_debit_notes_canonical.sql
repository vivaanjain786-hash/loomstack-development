BEGIN;

-- 1. Extend credit_debit_note with GST breakdown, customer linkage, and maker-checker audit.
ALTER TABLE public.credit_debit_note
  ADD COLUMN IF NOT EXISTS customer_account_id uuid,
  ADD COLUMN IF NOT EXISTS note_date date NOT NULL DEFAULT CURRENT_DATE,
  ADD COLUMN IF NOT EXISTS taxable_value numeric(20,2),
  ADD COLUMN IF NOT EXISTS cgst_amount numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS sgst_amount numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS igst_amount numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS tax_total numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS rounding_adjustment numeric(20,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS created_by uuid REFERENCES public.app_user(user_id),
  ADD COLUMN IF NOT EXISTS approved_at timestamptz,
  ADD COLUMN IF NOT EXISTS journal_id uuid;

-- Backfill customer_account_id from linked sales_invoice for any existing rows.
UPDATE public.credit_debit_note n
SET customer_account_id = si.customer_account_id
FROM public.sales_invoice si
WHERE si.company_id = n.company_id
  AND si.invoice_id = n.invoice_id
  AND n.customer_account_id IS NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.credit_debit_note'::regclass
      AND conname = 'credit_debit_note_journal_fk'
  ) THEN
    ALTER TABLE public.credit_debit_note
      ADD CONSTRAINT credit_debit_note_journal_fk
      FOREIGN KEY (company_id, journal_id)
      REFERENCES public.journal_entry(company_id, journal_id);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.credit_debit_note'::regclass
      AND conname = 'credit_debit_note_tax_nonneg_check'
  ) THEN
    ALTER TABLE public.credit_debit_note
      ADD CONSTRAINT credit_debit_note_tax_nonneg_check
      CHECK (
        cgst_amount >= 0 AND sgst_amount >= 0 AND igst_amount >= 0
        AND tax_total >= 0 AND amount > 0
        AND (taxable_value IS NULL OR taxable_value >= 0)
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.credit_debit_note'::regclass
      AND conname = 'credit_debit_note_status_check'
  ) AND NOT EXISTS (
    SELECT 1 FROM public.credit_debit_note
    WHERE status NOT IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'POSTED', 'REVERSED')
  ) THEN
    ALTER TABLE public.credit_debit_note
      ADD CONSTRAINT credit_debit_note_status_check
      CHECK (
        status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'POSTED', 'REVERSED')
      );
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.credit_debit_note'::regclass
      AND conname = 'credit_debit_note_company_number_unique'
  ) THEN
    ALTER TABLE public.credit_debit_note
      ADD CONSTRAINT credit_debit_note_company_number_unique
      UNIQUE (company_id, note_number);
  END IF;
END $$;

-- 2. Integrity and maker-checker guard for credit/debit notes.
CREATE OR REPLACE FUNCTION public.guard_credit_debit_note_integrity()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
DECLARE
  inv_cust uuid;
  inv_status text;
BEGIN
  SELECT customer_account_id, status INTO inv_cust, inv_status
  FROM public.sales_invoice
  WHERE company_id = NEW.company_id AND invoice_id = NEW.invoice_id;

  IF inv_cust IS NULL OR inv_status IS DISTINCT FROM 'ISSUED' THEN
    RAISE EXCEPTION 'Note must link to an issued invoice in the same company';
  END IF;

  NEW.customer_account_id := inv_cust;

  IF NEW.taxable_value IS NOT NULL THEN
    IF NEW.cgst_amount + NEW.sgst_amount + NEW.igst_amount <> NEW.tax_total THEN
      RAISE EXCEPTION 'Note GST components do not equal tax total';
    END IF;
    IF NEW.taxable_value + NEW.tax_total + NEW.rounding_adjustment <> NEW.amount THEN
      RAISE EXCEPTION 'Note total does not equal taxable + tax + rounding';
    END IF;
  END IF;

  IF TG_OP = 'UPDATE' AND OLD.status IN ('APPROVED', 'POSTED', 'REVERSED') THEN
    IF (OLD.invoice_id, OLD.note_type, OLD.amount, OLD.taxable_value,
        OLD.cgst_amount, OLD.sgst_amount, OLD.igst_amount,
        OLD.tax_total, OLD.rounding_adjustment, OLD.note_date)
       IS DISTINCT FROM
       (NEW.invoice_id, NEW.note_type, NEW.amount, NEW.taxable_value,
        NEW.cgst_amount, NEW.sgst_amount, NEW.igst_amount,
        NEW.tax_total, NEW.rounding_adjustment, NEW.note_date)
    THEN
      RAISE EXCEPTION 'Approved credit/debit note financial content is immutable';
    END IF;
  END IF;

  IF NEW.status = 'APPROVED' THEN
    IF NEW.approved_by IS NULL THEN
      RAISE EXCEPTION 'Approver is required';
    END IF;
    IF NEW.created_by IS NOT NULL AND NEW.approved_by = NEW.created_by THEN
      RAISE EXCEPTION 'Independent approver required for credit/debit note';
    END IF;
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_credit_debit_note_integrity() FROM PUBLIC;

DROP TRIGGER IF EXISTS guard_credit_debit_note_integrity ON public.credit_debit_note;
CREATE TRIGGER guard_credit_debit_note_integrity
  BEFORE INSERT OR UPDATE ON public.credit_debit_note
  FOR EACH ROW EXECUTE FUNCTION public.guard_credit_debit_note_integrity();

-- 3. Ensure queue_note_accounting queues approved notes idempotently.
CREATE OR REPLACE FUNCTION public.queue_note_accounting()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
BEGIN
  IF NEW.status = 'APPROVED' THEN
    INSERT INTO public.accounting_source_queue(company_id, source_type, source_id)
    VALUES (NEW.company_id, 'CREDIT_DEBIT_NOTE', NEW.note_id)
    ON CONFLICT (company_id, source_type, source_id) DO NOTHING;
  END IF;
  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.queue_note_accounting() FROM PUBLIC;

-- 4. Generate canonical balanced DRAFT journal for approved credit/debit notes.
CREATE OR REPLACE FUNCTION public.generate_credit_debit_note_journal(cid uuid, sid uuid)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
DECLARE
  jid uuid;
  note public.credit_debit_note%ROWTYPE;
  pid uuid;
  aid uuid;
  actor uuid;
  rec record;
  net_billed numeric;
  n integer := 0;
  is_credit boolean;
BEGIN
  IF public.accounting_has_capability(cid, 'DRAFT') IS DISTINCT FROM true THEN
    RAISE EXCEPTION 'Draft capability required';
  END IF;

  actor := nullif(current_setting('loomstack.user_id', true), '')::uuid;

  SELECT journal_id INTO jid
  FROM public.accounting_source_queue
  WHERE company_id = cid AND source_type = 'CREDIT_DEBIT_NOTE' AND source_id = sid
  FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Credit/debit note not queued';
  END IF;
  IF jid IS NOT NULL THEN
    RETURN jid;
  END IF;

  SELECT * INTO STRICT note
  FROM public.credit_debit_note
  WHERE company_id = cid AND note_id = sid AND status = 'APPROVED'
  FOR UPDATE;

  IF note.created_by IS NOT NULL AND note.approved_by = note.created_by THEN
    RAISE EXCEPTION 'Independent approver required for credit/debit note';
  END IF;

  IF note.taxable_value IS NULL THEN
    RAISE EXCEPTION 'Verified taxable value and GST breakdown required before journal generation';
  END IF;
  IF note.cgst_amount + note.sgst_amount + note.igst_amount <> note.tax_total THEN
    RAISE EXCEPTION 'Note GST breakdown mismatch';
  END IF;
  IF note.amount <= 0 OR note.taxable_value + note.tax_total + note.rounding_adjustment <> note.amount THEN
    RAISE EXCEPTION 'Note amount mismatch';
  END IF;

  -- Linked invoice must already have a posted canonical receivable.
  SELECT
    r.original_amount
    + COALESCE((
        SELECT SUM(adj.signed_amount)
        FROM public.accounting_receivable_adjustment adj
        WHERE adj.company_id = cid AND adj.receivable_id = r.receivable_id
      ), 0)
  INTO net_billed
  FROM public.accounting_receivable r
  JOIN public.journal_entry je
    ON je.company_id = r.company_id AND je.journal_id = r.journal_id
  WHERE r.company_id = cid
    AND r.invoice_id = note.invoice_id
    AND je.status = 'POSTED';

  IF net_billed IS NULL THEN
    RAISE EXCEPTION 'Referenced invoice receivable is not posted';
  END IF;

  is_credit := (note.note_type = 'CREDIT');
  IF is_credit AND note.amount > net_billed THEN
    RAISE EXCEPTION 'Credit note exceeds net billed invoice amount';
  END IF;

  SELECT period_id INTO STRICT pid
  FROM public.accounting_period
  WHERE company_id = cid AND note.note_date BETWEEN starts_on AND ends_on AND status = 'OPEN';

  INSERT INTO public.journal_entry(
    company_id, period_id, accounting_date, voucher_type,
    source_key, origin, created_by, narration
  )
  VALUES (
    cid, pid, note.note_date,
    CASE WHEN is_credit THEN 'CREDIT_NOTE' ELSE 'DEBIT_NOTE' END,
    'credit_debit_note:' || sid, 'NATIVE', actor,
    note.note_type || ' note ' || note.note_number || ': ' || note.reason
  )
  RETURNING journal_id INTO jid;

  IF is_credit THEN
    -- Credit note reduces receivable without duplicating revenue:
    --   Dr credit_note_adjustment (taxable), Dr CGST/SGST/IGST payable, Dr rounding_loss (+round)
    --   Cr receivables (amount), Cr rounding_gain (-round)
    FOR rec IN
      SELECT * FROM (VALUES
        ('receivables', 0::numeric, note.amount),
        ('credit_note_adjustment', note.taxable_value, 0::numeric),
        ('cgst_payable', note.cgst_amount, 0::numeric),
        ('sgst_payable', note.sgst_amount, 0::numeric),
        ('igst_payable', note.igst_amount, 0::numeric),
        ('rounding_loss', GREATEST(note.rounding_adjustment, 0), 0::numeric),
        ('rounding_gain', 0::numeric, GREATEST(-note.rounding_adjustment, 0))
      ) AS v(role, d, c)
      WHERE d + c > 0
    LOOP
      SELECT m.account_id INTO STRICT aid
      FROM public.accounting_source_mapping m
      JOIN public.ledger_account a USING (company_id, account_id)
      WHERE m.company_id = cid
        AND m.source_type = 'CREDIT_DEBIT_NOTE'
        AND m.account_role = rec.role
        AND a.active;
      n := n + 1;
      INSERT INTO public.journal_entry_line(company_id, journal_id, line_no, account_id, debit, credit)
      VALUES (cid, jid, n, aid, rec.d, rec.c);
    END LOOP;
  ELSE
    -- Debit note increases receivable:
    --   Dr receivables (amount), Dr rounding_loss (-round)
    --   Cr debit_note_adjustment (taxable), Cr CGST/SGST/IGST payable, Cr rounding_gain (+round)
    FOR rec IN
      SELECT * FROM (VALUES
        ('receivables', note.amount, 0::numeric),
        ('debit_note_adjustment', 0::numeric, note.taxable_value),
        ('cgst_payable', 0::numeric, note.cgst_amount),
        ('sgst_payable', 0::numeric, note.sgst_amount),
        ('igst_payable', 0::numeric, note.igst_amount),
        ('rounding_gain', 0::numeric, GREATEST(note.rounding_adjustment, 0)),
        ('rounding_loss', GREATEST(-note.rounding_adjustment, 0), 0::numeric)
      ) AS v(role, d, c)
      WHERE d + c > 0
    LOOP
      SELECT m.account_id INTO STRICT aid
      FROM public.accounting_source_mapping m
      JOIN public.ledger_account a USING (company_id, account_id)
      WHERE m.company_id = cid
        AND m.source_type = 'CREDIT_DEBIT_NOTE'
        AND m.account_role = rec.role
        AND a.active;
      n := n + 1;
      INSERT INTO public.journal_entry_line(company_id, journal_id, line_no, account_id, debit, credit)
      VALUES (cid, jid, n, aid, rec.d, rec.c);
    END LOOP;
  END IF;

  UPDATE public.accounting_source_queue
  SET journal_id = jid
  WHERE company_id = cid AND source_type = 'CREDIT_DEBIT_NOTE' AND source_id = sid;

  UPDATE public.credit_debit_note
  SET journal_id = jid
  WHERE company_id = cid AND note_id = sid;

  RETURN jid;
END $f$;

REVOKE ALL ON FUNCTION public.generate_credit_debit_note_journal(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.generate_credit_debit_note_journal(uuid, uuid) TO loomstack_app;

COMMIT;
