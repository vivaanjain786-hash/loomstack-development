BEGIN;

-- 1. Extend payment_receipt with audit and optional bank-account linkage.
ALTER TABLE public.payment_receipt
  ADD COLUMN IF NOT EXISTS created_by uuid REFERENCES public.app_user(user_id),
  ADD COLUMN IF NOT EXISTS bank_account_id uuid,
  ADD COLUMN IF NOT EXISTS reversed_at timestamptz,
  ADD COLUMN IF NOT EXISTS reversal_journal_id uuid;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.payment_receipt'::regclass
      AND conname = 'payment_receipt_bank_account_fk'
  ) THEN
    ALTER TABLE public.payment_receipt
      ADD CONSTRAINT payment_receipt_bank_account_fk
      FOREIGN KEY (company_id, bank_account_id)
      REFERENCES public.cash_bank_account(company_id, bank_account_id);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.payment_receipt'::regclass
      AND conname = 'payment_receipt_reversal_journal_fk'
  ) THEN
    ALTER TABLE public.payment_receipt
      ADD CONSTRAINT payment_receipt_reversal_journal_fk
      FOREIGN KEY (company_id, reversal_journal_id)
      REFERENCES public.journal_entry(company_id, journal_id);
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.payment_receipt'::regclass
      AND conname = 'payment_receipt_status_check'
  ) AND NOT EXISTS (
    SELECT 1 FROM public.payment_receipt
    WHERE status NOT IN ('RECORDED', 'POSTED', 'REVERSED')
  ) THEN
    ALTER TABLE public.payment_receipt
      ADD CONSTRAINT payment_receipt_status_check
      CHECK (status IN ('RECORDED', 'POSTED', 'REVERSED'));
  END IF;
END $$;

-- 2. Immutable append-only reversal log for canonical receivable allocations.
CREATE TABLE IF NOT EXISTS public.receivable_allocation_reversal (
  company_id uuid NOT NULL,
  reversal_id uuid NOT NULL DEFAULT gen_random_uuid(),
  allocation_id uuid NOT NULL,
  reversal_journal_id uuid NOT NULL,
  amount numeric(20,2) NOT NULL CHECK (amount > 0),
  reversed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company_id, reversal_id),
  UNIQUE (company_id, allocation_id),
  FOREIGN KEY (company_id, allocation_id)
    REFERENCES public.receivable_allocation(company_id, allocation_id),
  FOREIGN KEY (company_id, reversal_journal_id)
    REFERENCES public.journal_entry(company_id, journal_id)
);

ALTER TABLE public.receivable_allocation_reversal ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.receivable_allocation_reversal FROM PUBLIC, loomstack_app;

DROP POLICY IF EXISTS accounting_read ON public.receivable_allocation_reversal;
CREATE POLICY accounting_read ON public.receivable_allocation_reversal
  FOR SELECT TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'READ'));
GRANT SELECT ON public.receivable_allocation_reversal TO loomstack_app;

-- 3. Immutable append-only adjustments table for credit/debit notes (created here if absent so
--    allocation guards can reference net receivable balance consistently).
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.credit_debit_note'::regclass
      AND conname = 'credit_debit_note_company_note_unique'
  ) THEN
    ALTER TABLE public.credit_debit_note
      ADD CONSTRAINT credit_debit_note_company_note_unique
      UNIQUE (company_id, note_id);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.accounting_receivable_adjustment (
  company_id uuid NOT NULL,
  adjustment_id uuid NOT NULL DEFAULT gen_random_uuid(),
  receivable_id uuid NOT NULL,
  note_id uuid,
  journal_id uuid NOT NULL,
  adjustment_type text NOT NULL CHECK (
    adjustment_type IN (
      'CREDIT_NOTE',
      'DEBIT_NOTE',
      'CREDIT_NOTE_REVERSAL',
      'DEBIT_NOTE_REVERSAL'
    )
  ),
  signed_amount numeric(20,2) NOT NULL CHECK (signed_amount <> 0),
  reversal_of_adjustment_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company_id, adjustment_id),
  UNIQUE (company_id, journal_id),
  FOREIGN KEY (company_id, receivable_id)
    REFERENCES public.accounting_receivable(company_id, receivable_id),
  FOREIGN KEY (company_id, note_id)
    REFERENCES public.credit_debit_note(company_id, note_id),
  FOREIGN KEY (company_id, journal_id)
    REFERENCES public.journal_entry(company_id, journal_id),
  FOREIGN KEY (company_id, reversal_of_adjustment_id)
    REFERENCES public.accounting_receivable_adjustment(company_id, adjustment_id)
);

ALTER TABLE public.accounting_receivable_adjustment ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.accounting_receivable_adjustment FROM PUBLIC, loomstack_app;

DROP POLICY IF EXISTS accounting_read ON public.accounting_receivable_adjustment;
CREATE POLICY accounting_read ON public.accounting_receivable_adjustment
  FOR SELECT TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'READ'));
GRANT SELECT ON public.accounting_receivable_adjustment TO loomstack_app;

-- 4. Guard receivable allocations against duplicates, unposted journals, and overpayments,
--    accounting for reversed allocations and posted credit/debit note adjustments.
CREATE OR REPLACE FUNCTION public.guard_receivable_allocation()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
DECLARE
  cap numeric;
  adjusted numeric;
  used numeric;
  reversed numeric;
  st text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'Allocation corrections require controlled workflow';
  END IF;

  SELECT original_amount INTO cap
  FROM public.accounting_receivable
  WHERE company_id = NEW.company_id AND receivable_id = NEW.receivable_id
  FOR UPDATE;

  SELECT status INTO st
  FROM public.journal_entry
  WHERE company_id = NEW.company_id AND journal_id = NEW.payment_journal_id
  FOR UPDATE;

  IF cap IS NULL OR st IS DISTINCT FROM 'POSTED' THEN
    RAISE EXCEPTION 'Invalid allocation';
  END IF;

  SELECT COALESCE(SUM(amount), 0) INTO used
  FROM public.receivable_allocation
  WHERE company_id = NEW.company_id AND receivable_id = NEW.receivable_id;

  SELECT COALESCE(SUM(rar.amount), 0) INTO reversed
  FROM public.receivable_allocation_reversal rar
  JOIN public.receivable_allocation ra
    ON ra.company_id = rar.company_id AND ra.allocation_id = rar.allocation_id
  WHERE rar.company_id = NEW.company_id AND ra.receivable_id = NEW.receivable_id;

  SELECT COALESCE(SUM(signed_amount), 0) INTO adjusted
  FROM public.accounting_receivable_adjustment
  WHERE company_id = NEW.company_id AND receivable_id = NEW.receivable_id;

  IF (used - reversed) + NEW.amount > (cap + adjusted) THEN
    RAISE EXCEPTION 'Outstanding amount exceeded';
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_receivable_allocation() FROM PUBLIC;

-- 5. Queue payment receipts inserted or updated as RECORDED or POSTED.
CREATE OR REPLACE FUNCTION public.queue_payment_accounting()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
BEGIN
  IF NEW.status IN ('RECORDED', 'POSTED') THEN
    INSERT INTO public.accounting_source_queue(company_id, source_type, source_id)
    VALUES (NEW.company_id, 'PAYMENT_RECEIPT', NEW.payment_receipt_id)
    ON CONFLICT (company_id, source_type, source_id) DO NOTHING;
  END IF;
  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.queue_payment_accounting() FROM PUBLIC;

-- 6. Generate balanced canonical DRAFT payment journal with partial allocations and advances.
CREATE OR REPLACE FUNCTION public.generate_payment_journal(cid uuid, sid uuid)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
DECLARE
  jid uuid;
  dt date;
  total numeric;
  allocated numeric := 0;
  pid uuid;
  aid uuid;
  bank_acct_id uuid;
  bank_ledger_id uuid;
  cust_id uuid;
  actor uuid;
  rec record;
  alloc record;
  avail numeric;
  n integer := 0;
BEGIN
  IF public.accounting_has_capability(cid, 'DRAFT') IS DISTINCT FROM true THEN
    RAISE EXCEPTION 'Draft capability required';
  END IF;

  actor := nullif(current_setting('loomstack.user_id', true), '')::uuid;

  SELECT journal_id INTO jid
  FROM public.accounting_source_queue
  WHERE company_id = cid AND source_type = 'PAYMENT_RECEIPT' AND source_id = sid
  FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Receipt not queued';
  END IF;
  IF jid IS NOT NULL THEN
    RETURN jid;
  END IF;

  SELECT receipt_date, amount, customer_account_id, bank_account_id
  INTO STRICT dt, total, cust_id, bank_acct_id
  FROM public.payment_receipt
  WHERE company_id = cid
    AND payment_receipt_id = sid
    AND status IN ('RECORDED', 'POSTED')
  FOR UPDATE;

  IF total IS NULL OR total <= 0 THEN
    RAISE EXCEPTION 'Invalid receipt amount';
  END IF;

  -- Validate every active allocation for ownership, company isolation, and posted balance.
  FOR alloc IN
    SELECT pa.invoice_id, SUM(pa.amount) AS alloc_amount, COUNT(*) AS row_count
    FROM public.payment_allocation pa
    WHERE pa.company_id = cid
      AND pa.payment_receipt_id = sid
      AND pa.reversed_at IS NULL
    GROUP BY pa.invoice_id
  LOOP
    IF alloc.row_count > 1 THEN
      RAISE EXCEPTION 'Duplicate invoice allocation on receipt';
    END IF;
    IF alloc.alloc_amount <= 0 THEN
      RAISE EXCEPTION 'Allocation amount must be positive';
    END IF;

    PERFORM 1
    FROM public.sales_invoice si
    WHERE si.company_id = cid
      AND si.invoice_id = alloc.invoice_id
      AND si.customer_account_id = cust_id
      AND si.status = 'ISSUED';
    IF NOT FOUND THEN
      RAISE EXCEPTION 'Allocated invoice does not belong to customer or is not issued';
    END IF;

    SELECT
      r.original_amount
      + COALESCE((
          SELECT SUM(adj.signed_amount)
          FROM public.accounting_receivable_adjustment adj
          WHERE adj.company_id = cid AND adj.receivable_id = r.receivable_id
        ), 0)
      - COALESCE((
          SELECT SUM(ra.amount)
          FROM public.receivable_allocation ra
          WHERE ra.company_id = cid AND ra.receivable_id = r.receivable_id
        ), 0)
      + COALESCE((
          SELECT SUM(rar.amount)
          FROM public.receivable_allocation_reversal rar
          JOIN public.receivable_allocation ra
            ON ra.company_id = rar.company_id AND ra.allocation_id = rar.allocation_id
          WHERE rar.company_id = cid AND ra.receivable_id = r.receivable_id
        ), 0)
    INTO avail
    FROM public.accounting_receivable r
    JOIN public.journal_entry je
      ON je.company_id = r.company_id AND je.journal_id = r.journal_id
    WHERE r.company_id = cid
      AND r.invoice_id = alloc.invoice_id
      AND je.status = 'POSTED';

    IF avail IS NULL THEN
      RAISE EXCEPTION 'Referenced invoice receivable is not posted';
    END IF;
    IF alloc.alloc_amount > avail THEN
      RAISE EXCEPTION 'Allocation exceeds posted receivable outstanding';
    END IF;

    allocated := allocated + alloc.alloc_amount;
  END LOOP;

  IF allocated < 0 OR allocated > total THEN
    RAISE EXCEPTION 'Invalid receipt allocation total';
  END IF;

  IF bank_acct_id IS NOT NULL THEN
    SELECT cba.ledger_account_id INTO STRICT bank_ledger_id
    FROM public.cash_bank_account cba
    JOIN public.ledger_account la
      ON la.company_id = cba.company_id AND la.account_id = cba.ledger_account_id
    WHERE cba.company_id = cid
      AND cba.bank_account_id = bank_acct_id
      AND la.active;
  END IF;

  SELECT period_id INTO STRICT pid
  FROM public.accounting_period
  WHERE company_id = cid AND dt BETWEEN starts_on AND ends_on AND status = 'OPEN';

  INSERT INTO public.journal_entry(
    company_id, period_id, accounting_date, voucher_type,
    source_key, origin, created_by, narration
  )
  VALUES (
    cid, pid, dt, 'PAYMENT_RECEIPT',
    'payment_receipt:' || sid, 'NATIVE', actor,
    'Customer payment receipt ' || sid
  )
  RETURNING journal_id INTO jid;

  FOR rec IN
    SELECT * FROM (VALUES
      ('bank', total, 0::numeric),
      ('receivables', 0::numeric, allocated),
      ('unapplied_receipts', 0::numeric, total - allocated)
    ) AS v(role, d, c)
    WHERE d + c > 0
  LOOP
    IF rec.role = 'bank' AND bank_ledger_id IS NOT NULL THEN
      aid := bank_ledger_id;
    ELSE
      SELECT m.account_id INTO STRICT aid
      FROM public.accounting_source_mapping m
      JOIN public.ledger_account a USING (company_id, account_id)
      WHERE m.company_id = cid
        AND m.source_type = 'PAYMENT_RECEIPT'
        AND m.account_role = rec.role
        AND a.active;
    END IF;
    n := n + 1;
    INSERT INTO public.journal_entry_line(company_id, journal_id, line_no, account_id, debit, credit)
    VALUES (cid, jid, n, aid, rec.d, rec.c);
  END LOOP;

  UPDATE public.accounting_source_queue
  SET journal_id = jid
  WHERE company_id = cid AND source_type = 'PAYMENT_RECEIPT' AND source_id = sid;

  RETURN jid;
END $f$;

REVOKE ALL ON FUNCTION public.generate_payment_journal(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.generate_payment_journal(uuid, uuid) TO loomstack_app;

COMMIT;
