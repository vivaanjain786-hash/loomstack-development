BEGIN;
CREATE FUNCTION public.guard_journal_header() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE p public.accounting_period%ROWTYPE; n bigint; d numeric; c numeric;
BEGIN
 IF TG_OP <> 'INSERT' AND OLD.status='POSTED' THEN RAISE EXCEPTION 'Posted journal is immutable'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.status='POSTED' THEN
  IF TG_OP='INSERT' THEN RAISE EXCEPTION 'Create draft first'; END IF;
  IF OLD.status<>'APPROVED' THEN RAISE EXCEPTION 'Approval required'; END IF;
  SELECT * INTO p FROM public.accounting_period WHERE company_id=NEW.company_id AND period_id=NEW.period_id FOR UPDATE;
  IF NOT FOUND OR p.status<>'OPEN' OR NEW.accounting_date NOT BETWEEN p.starts_on AND p.ends_on THEN RAISE EXCEPTION 'Period not open'; END IF;
  SELECT count(*),sum(debit),sum(credit) INTO n,d,c FROM public.journal_entry_line WHERE company_id=NEW.company_id AND journal_id=NEW.journal_id;
  IF n<2 OR d IS DISTINCT FROM c THEN RAISE EXCEPTION 'Unbalanced journal'; END IF;
 END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_journal_header BEFORE INSERT OR UPDATE OR DELETE ON public.journal_entry FOR EACH ROW EXECUTE FUNCTION public.guard_journal_header();
CREATE FUNCTION public.guard_journal_line() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE s text; cid uuid; jid uuid;
BEGIN
 IF TG_OP='UPDATE' AND (OLD.company_id,OLD.journal_id) IS DISTINCT FROM (NEW.company_id,NEW.journal_id) THEN RAISE EXCEPTION 'Cannot move journal line'; END IF;
 IF TG_OP='DELETE' THEN cid:=OLD.company_id; jid:=OLD.journal_id; ELSE cid:=NEW.company_id; jid:=NEW.journal_id; END IF;
 SELECT status INTO s FROM public.journal_entry WHERE company_id=cid AND journal_id=jid FOR UPDATE;
 IF s IS DISTINCT FROM 'DRAFT' THEN RAISE EXCEPTION 'Only draft lines editable'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
END $f$;
CREATE TRIGGER guard_journal_line BEFORE INSERT OR UPDATE OR DELETE ON public.journal_entry_line FOR EACH ROW EXECUTE FUNCTION public.guard_journal_line();
COMMIT;
