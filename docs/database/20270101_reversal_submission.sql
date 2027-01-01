BEGIN;
CREATE POLICY journal_reversal_submit ON public.journal_entry FOR UPDATE TO loomstack_app USING (status='DRAFT' AND voucher_type='REVERSAL' AND source_key LIKE 'reversal:%' AND created_by=nullif(current_setting('loomstack.user_id',true),'')::uuid AND public.accounting_has_capability(company_id,'REVERSE')) WITH CHECK (status='SUBMITTED' AND voucher_type='REVERSAL' AND source_key LIKE 'reversal:%' AND created_by=nullif(current_setting('loomstack.user_id',true),'')::uuid AND public.accounting_has_capability(company_id,'REVERSE'));
CREATE FUNCTION public.guard_reversal_submission() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
 IF current_user='loomstack_app' AND OLD.voucher_type='REVERSAL' AND OLD.source_key LIKE 'reversal:%' THEN
 IF OLD.status='DRAFT' AND (NEW.status<>'SUBMITTED' OR (to_jsonb(OLD)-'status') IS DISTINCT FROM (to_jsonb(NEW)-'status')) THEN RAISE EXCEPTION 'Reversal draft may only be submitted unchanged'; END IF;
 END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_reversal_submission BEFORE UPDATE ON public.journal_entry FOR EACH ROW EXECUTE FUNCTION public.guard_reversal_submission();
COMMIT;
