BEGIN;
CREATE POLICY journal_draft_insert ON public.journal_entry FOR INSERT TO loomstack_app WITH CHECK (status='DRAFT' AND public.accounting_has_capability(company_id,'DRAFT'));
CREATE POLICY journal_draft_edit ON public.journal_entry FOR UPDATE TO loomstack_app USING (status='DRAFT' AND public.accounting_has_capability(company_id,'DRAFT')) WITH CHECK (status IN ('DRAFT','SUBMITTED') AND public.accounting_has_capability(company_id,'DRAFT'));
CREATE POLICY journal_line_draft_insert ON public.journal_entry_line FOR INSERT TO loomstack_app WITH CHECK (public.accounting_has_capability(company_id,'DRAFT'));
CREATE POLICY journal_line_draft_update ON public.journal_entry_line FOR UPDATE TO loomstack_app USING (public.accounting_has_capability(company_id,'DRAFT')) WITH CHECK (public.accounting_has_capability(company_id,'DRAFT'));
CREATE POLICY journal_line_draft_delete ON public.journal_entry_line FOR DELETE TO loomstack_app USING (public.accounting_has_capability(company_id,'DRAFT'));
GRANT INSERT ON public.journal_entry TO loomstack_app;
GRANT UPDATE(status,narration,accounting_date,period_id) ON public.journal_entry TO loomstack_app;
GRANT INSERT,UPDATE,DELETE ON public.journal_entry_line TO loomstack_app;
CREATE POLICY journal_approve ON public.journal_entry FOR UPDATE TO loomstack_app USING (status='SUBMITTED' AND public.accounting_has_capability(company_id,'APPROVE')) WITH CHECK (status='APPROVED' AND public.accounting_has_capability(company_id,'APPROVE'));
CREATE POLICY journal_post ON public.journal_entry FOR UPDATE TO loomstack_app USING (status='APPROVED' AND public.accounting_has_capability(company_id,'POST')) WITH CHECK (status='POSTED' AND public.accounting_has_capability(company_id,'POST'));
CREATE FUNCTION public.guard_runtime_journal_transition() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
 IF current_user='loomstack_app' THEN
 IF OLD.status='SUBMITTED' AND (NEW.status<>'APPROVED' OR NOT public.accounting_has_capability(OLD.company_id,'APPROVE')) THEN RAISE EXCEPTION 'Approval capability required'; END IF;
 IF OLD.status='APPROVED' AND (NEW.status<>'POSTED' OR NOT public.accounting_has_capability(OLD.company_id,'POST')) THEN RAISE EXCEPTION 'Posting capability required'; END IF;
 IF OLD.status='DRAFT' AND NEW.status NOT IN ('DRAFT','SUBMITTED') THEN RAISE EXCEPTION 'Submit draft first'; END IF;
 IF OLD.status<>'DRAFT' AND (to_jsonb(OLD)-'status') IS DISTINCT FROM (to_jsonb(NEW)-'status') THEN RAISE EXCEPTION 'Submitted journal content immutable'; END IF;
 END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_runtime_journal_transition BEFORE UPDATE ON public.journal_entry FOR EACH ROW EXECUTE FUNCTION public.guard_runtime_journal_transition();
COMMIT;
