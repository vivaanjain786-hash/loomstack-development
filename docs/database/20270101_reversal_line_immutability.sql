BEGIN;
CREATE FUNCTION public.guard_reversal_line_edit() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
 IF current_user='loomstack_app' AND EXISTS(SELECT 1 FROM public.journal_entry j WHERE j.company_id=CASE WHEN TG_OP='DELETE' THEN OLD.company_id ELSE NEW.company_id END AND j.journal_id=CASE WHEN TG_OP='DELETE' THEN OLD.journal_id ELSE NEW.journal_id END AND j.voucher_type='REVERSAL' AND j.source_key LIKE 'reversal:%') THEN RAISE EXCEPTION 'Generated reversal lines are immutable'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_reversal_line_edit BEFORE INSERT OR UPDATE OR DELETE ON public.journal_entry_line FOR EACH ROW EXECUTE FUNCTION public.guard_reversal_line_edit();
COMMIT;
