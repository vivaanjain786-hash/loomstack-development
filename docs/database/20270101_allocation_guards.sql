BEGIN;
CREATE FUNCTION public.guard_receivable_allocation() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE cap numeric; used numeric; st text;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Allocation corrections require controlled workflow'; END IF;
 SELECT original_amount INTO cap FROM public.accounting_receivable WHERE company_id=NEW.company_id AND receivable_id=NEW.receivable_id FOR UPDATE;
 SELECT status INTO st FROM public.journal_entry WHERE company_id=NEW.company_id AND journal_id=NEW.payment_journal_id FOR UPDATE;
 IF cap IS NULL OR st IS DISTINCT FROM 'POSTED' THEN RAISE EXCEPTION 'Invalid allocation'; END IF;
 SELECT coalesce(sum(amount),0) INTO used FROM public.receivable_allocation WHERE company_id=NEW.company_id AND receivable_id=NEW.receivable_id;
 IF used+NEW.amount>cap THEN RAISE EXCEPTION 'Outstanding amount exceeded'; END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_receivable_allocation BEFORE INSERT OR UPDATE OR DELETE ON public.receivable_allocation FOR EACH ROW EXECUTE FUNCTION public.guard_receivable_allocation();
CREATE FUNCTION public.guard_payable_allocation() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE cap numeric; used numeric; st text;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Allocation corrections require controlled workflow'; END IF;
 SELECT original_amount INTO cap FROM public.accounting_payable WHERE company_id=NEW.company_id AND payable_id=NEW.payable_id FOR UPDATE;
 SELECT status INTO st FROM public.journal_entry WHERE company_id=NEW.company_id AND journal_id=NEW.payment_journal_id FOR UPDATE;
 IF cap IS NULL OR st IS DISTINCT FROM 'POSTED' THEN RAISE EXCEPTION 'Invalid allocation'; END IF;
 SELECT coalesce(sum(amount),0) INTO used FROM public.payable_allocation WHERE company_id=NEW.company_id AND payable_id=NEW.payable_id;
 IF used+NEW.amount>cap THEN RAISE EXCEPTION 'Outstanding amount exceeded'; END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_payable_allocation BEFORE INSERT OR UPDATE OR DELETE ON public.payable_allocation FOR EACH ROW EXECUTE FUNCTION public.guard_payable_allocation();
COMMIT;
