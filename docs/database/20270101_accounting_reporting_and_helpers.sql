BEGIN;

-- 1. Upgrade guard_invoice_journal_source to validate control accounts for all four source types.
CREATE OR REPLACE FUNCTION public.guard_invoice_journal_source()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
DECLARE
  q record;
  total numeric;
  actual numeric;
  role_name text;
  note_type_val text;
  alloc_total numeric;
  alloc_actual numeric;
BEGIN
  IF NEW.status <> 'POSTED' OR OLD.status = 'POSTED' THEN
    RETURN NEW;
  END IF;

  SELECT * INTO q
  FROM public.accounting_source_queue
  WHERE company_id = NEW.company_id AND journal_id = NEW.journal_id;
  IF NOT FOUND THEN
    RETURN NEW;
  END IF;

  IF q.source_type = 'SALES_INVOICE' THEN
    SELECT grand_total INTO STRICT total
    FROM public.sales_invoice
    WHERE company_id = q.company_id AND invoice_id = q.source_id AND status = 'ISSUED';
    role_name := 'receivables';
    SELECT COALESCE(SUM(l.debit - l.credit), 0) INTO actual
    FROM public.journal_entry_line l
    JOIN public.accounting_source_mapping m
      ON m.company_id = l.company_id AND m.account_id = l.account_id
    WHERE l.company_id = NEW.company_id
      AND l.journal_id = NEW.journal_id
      AND m.source_type = q.source_type
      AND m.account_role = role_name;
    IF total IS NULL OR actual <> total THEN
      RAISE EXCEPTION 'Invoice control account amount mismatch';
    END IF;

  ELSIF q.source_type = 'SUPPLIER_INVOICE' THEN
    SELECT grand_total INTO STRICT total
    FROM public.supplier_invoice
    WHERE company_id = q.company_id
      AND supplier_invoice_id = q.source_id
      AND review_status = 'APPROVED';
    role_name := 'payables';
    SELECT COALESCE(SUM(l.credit - l.debit), 0) INTO actual
    FROM public.journal_entry_line l
    JOIN public.accounting_source_mapping m
      ON m.company_id = l.company_id AND m.account_id = l.account_id
    WHERE l.company_id = NEW.company_id
      AND l.journal_id = NEW.journal_id
      AND m.source_type = q.source_type
      AND m.account_role = role_name;
    IF total IS NULL OR actual <> total THEN
      RAISE EXCEPTION 'Invoice control account amount mismatch';
    END IF;

  ELSIF q.source_type = 'PAYMENT_RECEIPT' THEN
    DECLARE
      pr_bank_id uuid;
      bank_ledger_id uuid;
      bank_actual numeric;
      unapplied_expected numeric;
      unapplied_actual numeric;
    BEGIN
      SELECT amount, bank_account_id INTO STRICT total, pr_bank_id
      FROM public.payment_receipt
      WHERE company_id = q.company_id
        AND payment_receipt_id = q.source_id
        AND status IN ('RECORDED', 'POSTED');

      SELECT COALESCE(SUM(amount), 0) INTO alloc_total
      FROM public.payment_allocation
      WHERE company_id = q.company_id
        AND payment_receipt_id = q.source_id
        AND reversed_at IS NULL;

      IF pr_bank_id IS NOT NULL THEN
        SELECT ledger_account_id INTO bank_ledger_id
        FROM public.cash_bank_account
        WHERE company_id = q.company_id AND bank_account_id = pr_bank_id;
      ELSE
        SELECT account_id INTO bank_ledger_id
        FROM public.accounting_source_mapping
        WHERE company_id = q.company_id
          AND source_type = 'PAYMENT_RECEIPT'
          AND account_role = 'bank';
      END IF;

      SELECT COALESCE(SUM(l.debit - l.credit), 0) INTO bank_actual
      FROM public.journal_entry_line l
      WHERE l.company_id = NEW.company_id
        AND l.journal_id = NEW.journal_id
        AND l.account_id = bank_ledger_id;

      IF bank_ledger_id IS NULL OR bank_actual <> total THEN
        RAISE EXCEPTION 'Payment bank control account mismatch';
      END IF;

      SELECT COALESCE(SUM(l.credit - l.debit), 0) INTO alloc_actual
      FROM public.journal_entry_line l
      JOIN public.accounting_source_mapping m
        ON m.company_id = l.company_id AND m.account_id = l.account_id
      WHERE l.company_id = NEW.company_id
        AND l.journal_id = NEW.journal_id
        AND m.source_type = 'PAYMENT_RECEIPT'
        AND m.account_role = 'receivables';

      IF alloc_total <> alloc_actual THEN
        RAISE EXCEPTION 'Payment receivables control account mismatch';
      END IF;

      unapplied_expected := total - alloc_total;
      IF unapplied_expected > 0 THEN
        SELECT COALESCE(SUM(l.credit - l.debit), 0) INTO unapplied_actual
        FROM public.journal_entry_line l
        JOIN public.accounting_source_mapping m
          ON m.company_id = l.company_id AND m.account_id = l.account_id
        WHERE l.company_id = NEW.company_id
          AND l.journal_id = NEW.journal_id
          AND m.source_type = 'PAYMENT_RECEIPT'
          AND m.account_role = 'unapplied_receipts';
        IF unapplied_actual <> unapplied_expected THEN
          RAISE EXCEPTION 'Payment unapplied advance account mismatch';
        END IF;
      END IF;
    END;

  ELSIF q.source_type = 'CREDIT_DEBIT_NOTE' THEN
    SELECT note_type, amount INTO STRICT note_type_val, total
    FROM public.credit_debit_note
    WHERE company_id = q.company_id AND note_id = q.source_id AND status = 'APPROVED';

    SELECT COALESCE(
      SUM(CASE WHEN note_type_val = 'CREDIT' THEN l.credit - l.debit ELSE l.debit - l.credit END),
      0
    ) INTO actual
    FROM public.journal_entry_line l
    JOIN public.accounting_source_mapping m
      ON m.company_id = l.company_id AND m.account_id = l.account_id
    WHERE l.company_id = NEW.company_id
      AND l.journal_id = NEW.journal_id
      AND m.source_type = 'CREDIT_DEBIT_NOTE'
      AND m.account_role = 'receivables';

    IF total IS NULL OR actual <> total THEN
      RAISE EXCEPTION 'Note receivables control account mismatch';
    END IF;
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_invoice_journal_source() FROM PUBLIC;

-- 2. Upgrade create_invoice_subledger_on_post to atomically handle:
--    - SALES_INVOICE -> accounting_receivable (with due_date)
--    - SUPPLIER_INVOICE -> accounting_payable (with due_date)
--    - PAYMENT_RECEIPT -> receivable_allocation rows for each payment_allocation
--    - CREDIT_DEBIT_NOTE -> accounting_receivable_adjustment row + status='POSTED'
--    - REVERSAL -> receivable_allocation_reversal or offsetting adjustment + source status='REVERSED'
CREATE OR REPLACE FUNCTION public.create_invoice_subledger_on_post()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
DECLARE
  src public.accounting_source_queue%ROWTYPE;
  orig_src public.accounting_source_queue%ROWTYPE;
  total numeric;
  due date;
  alloc record;
  recv_id uuid;
  note_row public.credit_debit_note%ROWTYPE;
  orig_id uuid;
  ra_row record;
  adj_row record;
BEGIN
  IF NEW.status <> 'POSTED' OR OLD.status = 'POSTED' THEN
    RETURN NEW;
  END IF;

  -- Handle reversals of previously posted source journals.
  IF NEW.voucher_type = 'REVERSAL' AND NEW.source_key LIKE 'reversal:%' THEN
    orig_id := substring(NEW.source_key from 10)::uuid;
    SELECT * INTO orig_src
    FROM public.accounting_source_queue
    WHERE company_id = NEW.company_id AND journal_id = orig_id;

    IF FOUND AND orig_src.source_type = 'PAYMENT_RECEIPT' THEN
      FOR ra_row IN
        SELECT allocation_id, amount
        FROM public.receivable_allocation
        WHERE company_id = NEW.company_id AND payment_journal_id = orig_id
      LOOP
        INSERT INTO public.receivable_allocation_reversal(
          company_id, allocation_id, reversal_journal_id, amount
        )
        VALUES (NEW.company_id, ra_row.allocation_id, NEW.journal_id, ra_row.amount)
        ON CONFLICT (company_id, allocation_id) DO NOTHING;
      END LOOP;

      UPDATE public.payment_allocation
      SET reversed_at = now()
      WHERE company_id = NEW.company_id
        AND payment_receipt_id = orig_src.source_id
        AND reversed_at IS NULL;

      UPDATE public.payment_receipt
      SET status = 'REVERSED', reversed_at = now(), reversal_journal_id = NEW.journal_id
      WHERE company_id = NEW.company_id AND payment_receipt_id = orig_src.source_id;

    ELSIF FOUND AND orig_src.source_type = 'CREDIT_DEBIT_NOTE' THEN
      SELECT * INTO adj_row
      FROM public.accounting_receivable_adjustment
      WHERE company_id = NEW.company_id AND journal_id = orig_id;

      IF FOUND THEN
        INSERT INTO public.accounting_receivable_adjustment(
          company_id, receivable_id, note_id, journal_id,
          adjustment_type, signed_amount, reversal_of_adjustment_id
        )
        VALUES (
          NEW.company_id,
          adj_row.receivable_id,
          adj_row.note_id,
          NEW.journal_id,
          adj_row.adjustment_type || '_REVERSAL',
          -adj_row.signed_amount,
          adj_row.adjustment_id
        );
      END IF;

      UPDATE public.credit_debit_note
      SET status = 'REVERSED'
      WHERE company_id = NEW.company_id AND note_id = orig_src.source_id;
    END IF;

    RETURN NEW;
  END IF;

  SELECT * INTO src
  FROM public.accounting_source_queue
  WHERE company_id = NEW.company_id AND journal_id = NEW.journal_id;
  IF NOT FOUND THEN
    RETURN NEW;
  END IF;

  IF src.source_type = 'SALES_INVOICE' THEN
    SELECT grand_total, COALESCE(due_date, issue_date) INTO STRICT total, due
    FROM public.sales_invoice
    WHERE company_id = NEW.company_id AND invoice_id = src.source_id;

    INSERT INTO public.accounting_receivable(
      company_id, invoice_id, journal_id, original_amount, due_date
    )
    VALUES (NEW.company_id, src.source_id, NEW.journal_id, total, due);

  ELSIF src.source_type = 'SUPPLIER_INVOICE' THEN
    SELECT grand_total, COALESCE(due_date, invoice_date) INTO STRICT total, due
    FROM public.supplier_invoice
    WHERE company_id = NEW.company_id
      AND supplier_invoice_id = src.source_id
      AND review_status = 'APPROVED';

    INSERT INTO public.accounting_payable(
      company_id, supplier_invoice_id, journal_id, original_amount, due_date
    )
    VALUES (NEW.company_id, src.source_id, NEW.journal_id, total, due);

  ELSIF src.source_type = 'PAYMENT_RECEIPT' THEN
    FOR alloc IN
      SELECT invoice_id, amount
      FROM public.payment_allocation
      WHERE company_id = NEW.company_id
        AND payment_receipt_id = src.source_id
        AND reversed_at IS NULL
    LOOP
      SELECT receivable_id INTO recv_id
      FROM public.accounting_receivable
      WHERE company_id = NEW.company_id AND invoice_id = alloc.invoice_id;
      IF recv_id IS NULL THEN
        RAISE EXCEPTION 'Cannot allocate payment to unposted invoice receivable';
      END IF;

      INSERT INTO public.receivable_allocation(
        company_id, receivable_id, payment_journal_id, amount
      )
      VALUES (NEW.company_id, recv_id, NEW.journal_id, alloc.amount);
    END LOOP;

    UPDATE public.payment_receipt
    SET status = 'POSTED'
    WHERE company_id = NEW.company_id AND payment_receipt_id = src.source_id;

  ELSIF src.source_type = 'CREDIT_DEBIT_NOTE' THEN
    SELECT * INTO STRICT note_row
    FROM public.credit_debit_note
    WHERE company_id = NEW.company_id AND note_id = src.source_id AND status = 'APPROVED';

    SELECT receivable_id INTO STRICT recv_id
    FROM public.accounting_receivable
    WHERE company_id = NEW.company_id AND invoice_id = note_row.invoice_id;

    INSERT INTO public.accounting_receivable_adjustment(
      company_id, receivable_id, note_id, journal_id, adjustment_type, signed_amount
    )
    VALUES (
      NEW.company_id,
      recv_id,
      note_row.note_id,
      NEW.journal_id,
      CASE WHEN note_row.note_type = 'CREDIT' THEN 'CREDIT_NOTE' ELSE 'DEBIT_NOTE' END,
      CASE WHEN note_row.note_type = 'CREDIT' THEN -note_row.amount ELSE note_row.amount END
    );

    UPDATE public.credit_debit_note
    SET status = 'POSTED', journal_id = NEW.journal_id
    WHERE company_id = NEW.company_id AND note_id = src.source_id;
  END IF;

  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.create_invoice_subledger_on_post() FROM PUBLIC;

-- 3. Unified source journal dispatcher across all four canonical source types.
CREATE OR REPLACE FUNCTION public.accounting_generate_source_journal(cid uuid, kind text, sid uuid)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
BEGIN
  IF public.accounting_has_capability(cid, 'DRAFT') IS DISTINCT FROM true THEN
    RAISE EXCEPTION 'Draft capability required';
  END IF;

  IF kind IN ('SALES_INVOICE', 'SUPPLIER_INVOICE') THEN
    RETURN public.generate_invoice_journal(cid, kind, sid);
  ELSIF kind = 'PAYMENT_RECEIPT' THEN
    RETURN public.generate_payment_journal(cid, sid);
  ELSIF kind = 'CREDIT_DEBIT_NOTE' THEN
    RETURN public.generate_credit_debit_note_journal(cid, sid);
  ELSE
    RAISE EXCEPTION 'Unsupported source type: %', kind;
  END IF;
END $f$;

REVOKE ALL ON FUNCTION public.accounting_generate_source_journal(uuid, text, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.accounting_generate_source_journal(uuid, text, uuid)
  TO loomstack_app;

-- 4. Security-invoker reporting views for canonical effective AR and AP balances.
CREATE OR REPLACE VIEW public.accounting_effective_receivable_balance
WITH (security_invoker = true) AS
SELECT
  r.company_id,
  r.receivable_id,
  r.invoice_id,
  r.journal_id,
  r.due_date,
  r.original_amount,
  COALESCE(alloc.allocated_amount, 0::numeric(20,2)) AS allocated_amount,
  COALESCE(adj.adjustment_amount, 0::numeric(20,2)) AS adjustment_amount,
  r.original_amount
    + COALESCE(adj.adjustment_amount, 0::numeric(20,2))
    - COALESCE(alloc.allocated_amount, 0::numeric(20,2)) AS outstanding_amount
FROM public.accounting_receivable r
JOIN public.journal_entry j
  ON j.company_id = r.company_id AND j.journal_id = r.journal_id
LEFT JOIN (
  SELECT
    ra.company_id,
    ra.receivable_id,
    SUM(ra.amount) - COALESCE(SUM(rar.amount), 0) AS allocated_amount
  FROM public.receivable_allocation ra
  LEFT JOIN public.receivable_allocation_reversal rar
    ON rar.company_id = ra.company_id AND rar.allocation_id = ra.allocation_id
  GROUP BY ra.company_id, ra.receivable_id
) alloc
  ON alloc.company_id = r.company_id AND alloc.receivable_id = r.receivable_id
LEFT JOIN (
  SELECT
    company_id,
    receivable_id,
    SUM(signed_amount) AS adjustment_amount
  FROM public.accounting_receivable_adjustment
  GROUP BY company_id, receivable_id
) adj
  ON adj.company_id = r.company_id AND adj.receivable_id = r.receivable_id
WHERE j.status = 'POSTED';

CREATE OR REPLACE VIEW public.accounting_effective_payable_balance
WITH (security_invoker = true) AS
SELECT
  p.company_id,
  p.payable_id,
  p.supplier_invoice_id,
  p.journal_id,
  p.due_date,
  p.original_amount,
  COALESCE(alloc.allocated_amount, 0::numeric(20,2)) AS allocated_amount,
  p.original_amount - COALESCE(alloc.allocated_amount, 0::numeric(20,2)) AS outstanding_amount
FROM public.accounting_payable p
JOIN public.journal_entry j
  ON j.company_id = p.company_id AND j.journal_id = p.journal_id
LEFT JOIN (
  SELECT company_id, payable_id, SUM(amount) AS allocated_amount
  FROM public.payable_allocation
  GROUP BY company_id, payable_id
) alloc
  ON alloc.company_id = p.company_id AND alloc.payable_id = p.payable_id
WHERE j.status = 'POSTED';

REVOKE ALL ON public.accounting_effective_receivable_balance FROM PUBLIC, loomstack_app;
REVOKE ALL ON public.accounting_effective_payable_balance FROM PUBLIC, loomstack_app;
GRANT SELECT ON public.accounting_effective_receivable_balance TO loomstack_app;
GRANT SELECT ON public.accounting_effective_payable_balance TO loomstack_app;

-- 5. Allow CONFIGURE capability to update source mappings and close accounting periods safely.
DROP POLICY IF EXISTS accounting_source_mapping_update ON public.accounting_source_mapping;
CREATE POLICY accounting_source_mapping_update ON public.accounting_source_mapping
  FOR UPDATE TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'CONFIGURE'))
  WITH CHECK (public.accounting_has_capability(company_id, 'CONFIGURE'));
GRANT UPDATE (account_id) ON public.accounting_source_mapping TO loomstack_app;

DROP POLICY IF EXISTS accounting_period_status_update ON public.accounting_period;
CREATE POLICY accounting_period_status_update ON public.accounting_period
  FOR UPDATE TO loomstack_app
  USING (public.accounting_has_capability(company_id, 'CONFIGURE'))
  WITH CHECK (public.accounting_has_capability(company_id, 'CONFIGURE'));
GRANT UPDATE (status) ON public.accounting_period TO loomstack_app;

CREATE OR REPLACE FUNCTION public.guard_accounting_period_status_transition()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO pg_catalog, public
AS $f$
BEGIN
  IF TG_OP = 'UPDATE' AND OLD.status = 'LOCKED' AND NEW.status <> 'LOCKED' THEN
    RAISE EXCEPTION 'Locked accounting period cannot be reopened';
  END IF;
  RETURN NEW;
END $f$;

REVOKE ALL ON FUNCTION public.guard_accounting_period_status_transition() FROM PUBLIC;

DROP TRIGGER IF EXISTS guard_accounting_period_status_transition ON public.accounting_period;
CREATE TRIGGER guard_accounting_period_status_transition
  BEFORE UPDATE OF status ON public.accounting_period
  FOR EACH ROW EXECUTE FUNCTION public.guard_accounting_period_status_transition();

COMMIT;
