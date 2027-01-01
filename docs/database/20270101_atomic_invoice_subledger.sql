BEGIN;
CREATE FUNCTION public.create_invoice_subledger_on_post() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
DECLARE src public.accounting_source_queue%ROWTYPE; total numeric; 
BEGIN
 IF NEW.status <> 'POSTED' OR OLD.status = 'POSTED' THEN RETURN NEW; END IF;
 SELECT * INTO src FROM public.accounting_source_queue WHERE company_id=NEW.company_id AND journal_id=NEW.journal_id;
 IF NOT FOUND THEN RETURN NEW; END IF;
 IF src.source_type='SALES_INVOICE' THEN
 SELECT grand_total INTO STRICT total FROM public.sales_invoice WHERE company_id=NEW.company_id AND invoice_id=src.source_id;
 INSERT INTO public.accounting_receivable(company_id,invoice_id,journal_id,original_amount) VALUES(NEW.company_id,src.source_id,NEW.journal_id,total);
 ELSIF src.source_type='SUPPLIER_INVOICE' THEN
 SELECT grand_total INTO STRICT total FROM public.supplier_invoice WHERE company_id=NEW.company_id AND supplier_invoice_id=src.source_id AND review_status='APPROVED';
 INSERT INTO public.accounting_payable(company_id,supplier_invoice_id,journal_id,original_amount) VALUES(NEW.company_id,src.source_id,NEW.journal_id,total);
 END IF;
 RETURN NEW;
END $f$;
REVOKE ALL ON FUNCTION public.create_invoice_subledger_on_post() FROM PUBLIC;
ALTER TABLE public.accounting_source_queue ADD CONSTRAINT accounting_source_queue_unique_journal UNIQUE(company_id,journal_id);
CREATE TRIGGER create_invoice_subledger_on_post AFTER UPDATE OF status ON public.journal_entry FOR EACH ROW EXECUTE FUNCTION public.create_invoice_subledger_on_post();
COMMIT;
