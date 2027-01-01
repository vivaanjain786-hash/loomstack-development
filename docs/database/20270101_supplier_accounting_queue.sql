BEGIN;
CREATE FUNCTION public.queue_approved_supplier_invoice() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
BEGIN
 IF NEW.review_status='APPROVED' THEN
  INSERT INTO public.accounting_source_queue(company_id,source_type,source_id)
  VALUES(NEW.company_id,'SUPPLIER_INVOICE',NEW.supplier_invoice_id)
  ON CONFLICT(company_id,source_type,source_id) DO NOTHING;
 END IF;
 RETURN NEW;
END $f$;
REVOKE ALL ON FUNCTION public.queue_approved_supplier_invoice() FROM PUBLIC;
CREATE TRIGGER queue_approved_supplier_invoice AFTER INSERT OR UPDATE OF review_status ON public.supplier_invoice FOR EACH ROW EXECUTE FUNCTION public.queue_approved_supplier_invoice();
COMMIT;
