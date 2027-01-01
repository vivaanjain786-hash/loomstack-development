BEGIN;
CREATE FUNCTION public.generate_payment_journal(cid uuid,sid uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
DECLARE jid uuid; dt date; total numeric; allocated numeric; pid uuid; aid uuid; rec record; n integer:=0;
BEGIN
 IF public.accounting_has_capability(cid,'DRAFT') IS DISTINCT FROM true THEN RAISE EXCEPTION 'Draft capability required'; END IF;
 SELECT journal_id INTO jid FROM public.accounting_source_queue WHERE company_id=cid AND source_type='PAYMENT_RECEIPT' AND source_id=sid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Receipt not queued'; END IF;
 IF jid IS NOT NULL THEN RETURN jid; END IF;
 SELECT receipt_date,amount INTO STRICT dt,total FROM public.payment_receipt WHERE company_id=cid AND payment_receipt_id=sid AND status='RECORDED';
 SELECT COALESCE(SUM(amount),0) INTO allocated FROM public.payment_allocation WHERE company_id=cid AND payment_receipt_id=sid AND reversed_at IS NULL;
 IF total<=0 OR allocated<0 OR allocated>total THEN RAISE EXCEPTION 'Invalid receipt allocation'; END IF;
 SELECT period_id INTO STRICT pid FROM public.accounting_period WHERE company_id=cid AND dt BETWEEN starts_on AND ends_on AND status='OPEN';
 INSERT INTO public.journal_entry(company_id,period_id,accounting_date,voucher_type,source_key,origin,created_by) VALUES(cid,pid,dt,'PAYMENT_RECEIPT','payment_receipt:'||sid,'NATIVE',current_setting('loomstack.user_id',true)::uuid) RETURNING journal_id INTO jid;
 FOR rec IN SELECT * FROM (VALUES ('bank',total,0::numeric),('receivables',0::numeric,allocated),('unapplied_receipts',0::numeric,total-allocated)) v(role,d,c) WHERE d+c>0 LOOP
 SELECT m.account_id INTO STRICT aid FROM public.accounting_source_mapping m JOIN public.ledger_account a USING(company_id,account_id) WHERE m.company_id=cid AND m.source_type='PAYMENT_RECEIPT' AND m.account_role=rec.role AND a.active;
 n:=n+1;
 INSERT INTO public.journal_entry_line(company_id,journal_id,line_no,account_id,debit,credit) VALUES(cid,jid,n,aid,rec.d,rec.c);
 END LOOP;
 UPDATE public.accounting_source_queue SET journal_id=jid WHERE company_id=cid AND source_type='PAYMENT_RECEIPT' AND source_id=sid;
 RETURN jid;
END $f$;
REVOKE ALL ON FUNCTION public.generate_payment_journal(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.generate_payment_journal(uuid,uuid) TO loomstack_app;
COMMIT;
