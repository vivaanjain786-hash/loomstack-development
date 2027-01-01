BEGIN;
ALTER TABLE public.journal_entry ADD COLUMN created_by uuid REFERENCES public.app_user(user_id), ADD COLUMN approved_by uuid REFERENCES public.app_user(user_id), ADD COLUMN posted_by uuid REFERENCES public.app_user(user_id);
CREATE FUNCTION public.guard_journal_maker_checker() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE actor uuid;
BEGIN
 IF current_user<>'loomstack_app' THEN RETURN NEW; END IF;
 actor:=nullif(current_setting('loomstack.user_id',true),'')::uuid;
 IF actor IS NULL OR NOT public.loomstack_context_is_valid() THEN RAISE EXCEPTION 'Authenticated actor required'; END IF;
 IF TG_OP='INSERT' THEN NEW.created_by:=actor; NEW.approved_by:=NULL; NEW.posted_by:=NULL; RETURN NEW; END IF;
 IF OLD.status='SUBMITTED' AND NEW.status='APPROVED' THEN
 IF OLD.created_by IS NULL OR OLD.created_by=actor THEN RAISE EXCEPTION 'Independent approver required'; END IF;
 NEW.approved_by:=actor;
 ELSIF OLD.status='APPROVED' AND NEW.status='POSTED' THEN
 IF OLD.approved_by IS NULL OR OLD.created_by IS NULL OR OLD.created_by=actor THEN RAISE EXCEPTION 'Independent posting actor required'; END IF;
 NEW.posted_by:=actor;
 END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER zz_journal_maker_checker BEFORE INSERT OR UPDATE ON public.journal_entry FOR EACH ROW EXECUTE FUNCTION public.guard_journal_maker_checker();
COMMIT;
