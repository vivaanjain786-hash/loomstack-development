BEGIN;
CREATE FUNCTION public.queue_issued_sales_invoice() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
BEGIN
 IF NEW.status='ISSUED' THEN
 INSERT INTO public.accounting_source_queue(company_id,source_type,source_id)
 VALUES(NEW.company_id,'SALES_INVOICE',NEW.invoice_id)
 ON CONFLICT(company_id,source_type,source_id) DO NOTHING;
 END IF;
 RETURN NEW;
END $f$;
REVOKE ALL ON FUNCTION public.queue_issued_sales_invoice() FROM PUBLIC;
CREATE TRIGGER queue_issued_sales_invoice AFTER INSERT OR UPDATE OF status ON public.sales_invoice FOR EACH ROW EXECUTE FUNCTION public.queue_issued_sales_invoice();
COMMIT;
