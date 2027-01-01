BEGIN;
CREATE FUNCTION public.queue_payment_accounting() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
BEGIN
 IF NEW.status='RECORDED' THEN
 INSERT INTO public.accounting_source_queue(company_id,source_type,source_id) VALUES(NEW.company_id,'PAYMENT_RECEIPT',NEW.payment_receipt_id) ON CONFLICT DO NOTHING;
 END IF;
 RETURN NEW;
END $f$;
CREATE FUNCTION public.queue_note_accounting() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
BEGIN
 IF NEW.status='APPROVED' THEN
 INSERT INTO public.accounting_source_queue(company_id,source_type,source_id) VALUES(NEW.company_id,'CREDIT_DEBIT_NOTE',NEW.note_id) ON CONFLICT DO NOTHING;
 END IF;
 RETURN NEW;
END $f$;
REVOKE ALL ON FUNCTION public.queue_payment_accounting() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.queue_note_accounting() FROM PUBLIC;
CREATE TRIGGER queue_payment_accounting AFTER INSERT OR UPDATE OF status ON public.payment_receipt FOR EACH ROW EXECUTE FUNCTION public.queue_payment_accounting();
CREATE TRIGGER queue_note_accounting AFTER INSERT OR UPDATE OF status ON public.credit_debit_note FOR EACH ROW EXECUTE FUNCTION public.queue_note_accounting();
COMMIT;
