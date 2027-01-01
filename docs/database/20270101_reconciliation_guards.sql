BEGIN;
CREATE FUNCTION public.guard_bank_match() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE a numeric; j numeric; bank_ledger uuid; journal_ledger uuid; st text; used numeric;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Match corrections require controlled workflow'; END IF;
 SELECT l.amount,b.ledger_account_id INTO a,bank_ledger FROM public.bank_statement_line l JOIN public.bank_statement_import i USING(company_id,import_id) JOIN public.cash_bank_account b USING(company_id,bank_account_id) WHERE l.company_id=NEW.company_id AND l.statement_line_id=NEW.statement_line_id FOR UPDATE OF l;
 SELECT l.debit-l.credit,l.account_id,e.status INTO j,journal_ledger,st FROM public.journal_entry_line l JOIN public.journal_entry e USING(company_id,journal_id) WHERE l.company_id=NEW.company_id AND l.journal_id=NEW.journal_id AND l.line_no=NEW.journal_line_no FOR UPDATE OF l;
 IF a IS NULL OR j IS NULL OR st<>'POSTED' OR bank_ledger<>journal_ledger OR sign(a)<>sign(j) THEN RAISE EXCEPTION 'Invalid bank match'; END IF;
 SELECT coalesce(sum(matched_amount),0) INTO used FROM public.bank_reconciliation_match WHERE company_id=NEW.company_id AND statement_line_id=NEW.statement_line_id;
 IF used+NEW.matched_amount>abs(a) THEN RAISE EXCEPTION 'Statement overmatched'; END IF;
 SELECT coalesce(sum(matched_amount),0) INTO used FROM public.bank_reconciliation_match WHERE company_id=NEW.company_id AND journal_id=NEW.journal_id AND journal_line_no=NEW.journal_line_no;
 IF used+NEW.matched_amount>abs(j) THEN RAISE EXCEPTION 'Journal overmatched'; END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_bank_match BEFORE INSERT OR UPDATE OR DELETE ON public.bank_reconciliation_match FOR EACH ROW EXECUTE FUNCTION public.guard_bank_match();
CREATE FUNCTION public.guard_reversal_link() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Reversal link immutable'; END IF;
 IF (SELECT count(*) FROM public.journal_entry WHERE company_id=NEW.company_id AND journal_id IN (NEW.original_journal_id,NEW.reversal_journal_id) AND status='POSTED')<>2 THEN RAISE EXCEPTION 'Both journals must be posted'; END IF;
 IF EXISTS(SELECT account_id FROM public.journal_entry_line WHERE company_id=NEW.company_id AND journal_id IN (NEW.original_journal_id,NEW.reversal_journal_id) GROUP BY account_id HAVING sum(debit-credit)<>0) THEN RAISE EXCEPTION 'Reversal must offset original by account'; END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_reversal_link BEFORE INSERT OR UPDATE OR DELETE ON public.journal_reversal_link FOR EACH ROW EXECUTE FUNCTION public.guard_reversal_link();
COMMIT;
