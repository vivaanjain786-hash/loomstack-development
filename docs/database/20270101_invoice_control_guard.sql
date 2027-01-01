BEGIN;
ALTER TABLE public.sales_invoice ADD COLUMN IF NOT EXISTS due_date date;
CREATE FUNCTION public.guard_invoice_journal_source() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
DECLARE q record; total numeric; actual numeric; role_name text;
BEGIN
 IF NEW.status<>'POSTED' OR OLD.status='POSTED' THEN RETURN NEW; END IF;
 SELECT * INTO q FROM public.accounting_source_queue WHERE company_id=NEW.company_id AND journal_id=NEW.journal_id;
 IF NOT FOUND THEN RETURN NEW; END IF;
 IF q.source_type='SALES_INVOICE' THEN
 SELECT grand_total INTO STRICT total FROM public.sales_invoice WHERE company_id=q.company_id AND invoice_id=q.source_id AND status='ISSUED';
 role_name:='receivables';
 ELSIF q.source_type='SUPPLIER_INVOICE' THEN
 SELECT grand_total INTO STRICT total FROM public.supplier_invoice WHERE company_id=q.company_id AND supplier_invoice_id=q.source_id AND review_status='APPROVED';
 role_name:='payables';
 ELSE RETURN NEW; END IF;
 SELECT COALESCE(SUM(CASE WHEN role_name='receivables' THEN l.debit-l.credit ELSE l.credit-l.debit END),0) INTO actual
 FROM public.journal_entry_line l JOIN public.accounting_source_mapping m ON m.company_id=l.company_id AND m.account_id=l.account_id
 WHERE l.company_id=NEW.company_id AND l.journal_id=NEW.journal_id AND m.source_type=q.source_type AND m.account_role=role_name;
 IF total IS NULL OR actual<>total THEN RAISE EXCEPTION 'Invoice control account amount mismatch'; END IF;
 RETURN NEW;
END $f$;
REVOKE ALL ON FUNCTION public.guard_invoice_journal_source() FROM PUBLIC;
CREATE TRIGGER guard_invoice_journal_source BEFORE UPDATE OF status ON public.journal_entry FOR EACH ROW EXECUTE FUNCTION public.guard_invoice_journal_source();
COMMIT;
