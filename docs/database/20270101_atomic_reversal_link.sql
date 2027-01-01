BEGIN;
CREATE FUNCTION public.link_posted_reversal() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
DECLARE original_id uuid;
BEGIN
 IF NEW.status='POSTED' AND OLD.status IS DISTINCT FROM NEW.status AND NEW.source_key LIKE 'reversal:%' THEN
 IF NEW.voucher_type <> 'REVERSAL' OR NEW.posted_by IS NULL OR NOT public.accounting_has_capability(NEW.company_id,'REVERSE') THEN RAISE EXCEPTION 'Authorized reversal posting required'; END IF;
 original_id:=substring(NEW.source_key from 10)::uuid;
 INSERT INTO public.journal_reversal_link(company_id,original_journal_id,reversal_journal_id,reason,authorized_by) VALUES(NEW.company_id,original_id,NEW.journal_id,NEW.narration,NEW.posted_by);
 END IF;
 RETURN NEW;
END $f$;
REVOKE ALL ON FUNCTION public.link_posted_reversal() FROM PUBLIC;
CREATE TRIGGER link_posted_reversal AFTER UPDATE OF status ON public.journal_entry FOR EACH ROW EXECUTE FUNCTION public.link_posted_reversal();
REVOKE INSERT ON public.journal_reversal_link FROM loomstack_app;
COMMIT;
