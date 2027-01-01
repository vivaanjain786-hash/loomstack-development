BEGIN;
CREATE FUNCTION public.guard_accounting_period_bounds() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
DECLARE y public.financial_year%ROWTYPE;
BEGIN
 PERFORM 1 FROM public.company WHERE company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO y FROM public.financial_year WHERE company_id=NEW.company_id AND year_id=NEW.year_id;
 IF NOT FOUND OR NEW.starts_on<y.starts_on OR NEW.ends_on>y.ends_on THEN RAISE EXCEPTION 'Period outside financial year'; END IF;
 IF EXISTS(SELECT 1 FROM public.accounting_period p WHERE p.company_id=NEW.company_id AND p.period_id<>NEW.period_id AND p.starts_on<=NEW.ends_on AND p.ends_on>=NEW.starts_on) THEN RAISE EXCEPTION 'Overlapping accounting period'; END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_accounting_period_bounds BEFORE INSERT OR UPDATE ON public.accounting_period FOR EACH ROW EXECUTE FUNCTION public.guard_accounting_period_bounds();
REVOKE ALL ON FUNCTION public.guard_accounting_period_bounds() FROM PUBLIC;
CREATE FUNCTION public.guard_financial_year_bounds() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
BEGIN
 PERFORM 1 FROM public.company WHERE company_id=NEW.company_id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM public.financial_year y WHERE y.company_id=NEW.company_id AND y.year_id<>NEW.year_id AND y.starts_on<=NEW.ends_on AND y.ends_on>=NEW.starts_on) THEN RAISE EXCEPTION 'Overlapping financial year'; END IF;
 IF TG_OP='UPDATE' AND EXISTS(SELECT 1 FROM public.accounting_period p WHERE p.company_id=NEW.company_id AND p.year_id=NEW.year_id AND (p.starts_on<NEW.starts_on OR p.ends_on>NEW.ends_on)) THEN RAISE EXCEPTION 'Existing period outside financial year'; END IF;
 RETURN NEW;
END $f$;
CREATE TRIGGER guard_financial_year_bounds BEFORE INSERT OR UPDATE ON public.financial_year FOR EACH ROW EXECUTE FUNCTION public.guard_financial_year_bounds();
REVOKE ALL ON FUNCTION public.guard_financial_year_bounds() FROM PUBLIC;
COMMIT;
