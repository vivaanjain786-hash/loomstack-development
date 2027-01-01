BEGIN;
CREATE FUNCTION public.request_journal_reversal(target_company uuid, original_id uuid, target_period uuid, reversal_date date, reversal_reason text) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
DECLARE original public.journal_entry%ROWTYPE; new_id uuid; actor uuid;
BEGIN
 IF NOT public.accounting_has_capability(target_company,'REVERSE') THEN RAISE EXCEPTION 'Reversal capability required'; END IF;
 IF nullif(btrim(reversal_reason),'') IS NULL THEN RAISE EXCEPTION 'Reversal reason required'; END IF;
 actor:=nullif(current_setting('loomstack.user_id',true),'')::uuid;
 SELECT * INTO STRICT original FROM public.journal_entry WHERE company_id=target_company AND journal_id=original_id FOR UPDATE;
 IF original.status<>'POSTED' THEN RAISE EXCEPTION 'Original must be posted'; END IF;
 IF EXISTS(SELECT 1 FROM public.journal_reversal_link WHERE company_id=target_company AND original_journal_id=original_id) THEN RAISE EXCEPTION 'Already reversed'; END IF;
 INSERT INTO public.journal_entry(company_id,period_id,accounting_date,voucher_type,source_key,origin,narration,created_by) VALUES(target_company,target_period,reversal_date,'REVERSAL','reversal:'||original_id::text,'NATIVE',reversal_reason,actor) RETURNING journal_id INTO new_id;
 INSERT INTO public.journal_entry_line(company_id,journal_id,line_no,account_id,debit,credit) SELECT company_id,new_id,line_no,account_id,credit,debit FROM public.journal_entry_line WHERE company_id=target_company AND journal_id=original_id;
 RETURN new_id;
END $f$;
REVOKE ALL ON FUNCTION public.request_journal_reversal(uuid,uuid,uuid,date,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.request_journal_reversal(uuid,uuid,uuid,date,text) TO loomstack_app;
COMMIT;
