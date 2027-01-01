BEGIN;
CREATE FUNCTION public.generate_invoice_journal(cid uuid, kind text, sid uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
DECLARE jid uuid; dt date; total numeric; net numeric; tax numeric; pid uuid; rec record; aid uuid; n integer:=0; actor uuid;
BEGIN
 IF public.accounting_has_capability(cid,'DRAFT') IS DISTINCT FROM true THEN RAISE EXCEPTION 'Draft capability required'; END IF;
 actor:=current_setting('loomstack.user_id',true)::uuid;
 SELECT journal_id INTO jid FROM public.accounting_source_queue WHERE company_id=cid AND source_type=kind AND source_id=sid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Source not queued'; END IF;
 IF jid IS NOT NULL THEN RETURN jid; END IF;
 IF kind='SALES_INVOICE' THEN
 SELECT issue_date,grand_total,taxable_total,tax_total INTO STRICT dt,total,net,tax FROM public.sales_invoice WHERE company_id=cid AND invoice_id=sid AND status='ISSUED';
 ELSIF kind='SUPPLIER_INVOICE' THEN
 SELECT invoice_date,grand_total,taxable_total,tax_total INTO STRICT dt,total,net,tax FROM public.supplier_invoice WHERE company_id=cid AND supplier_invoice_id=sid AND review_status='APPROVED' AND currency_code='INR';
 ELSE RAISE EXCEPTION 'Unsupported invoice type'; END IF;
 IF total IS NULL OR net IS NULL OR tax IS NULL OR total<=0 OR net<0 OR tax<0 OR total<>net+tax THEN RAISE EXCEPTION 'Invoice requires explicit rounding or tax review'; END IF;
 SELECT period_id INTO STRICT pid FROM public.accounting_period WHERE company_id=cid AND dt BETWEEN starts_on AND ends_on AND status='OPEN';
 INSERT INTO public.journal_entry(company_id,period_id,accounting_date,voucher_type,source_key,origin,created_by) VALUES(cid,pid,dt,kind,lower(kind)||':'||sid,'NATIVE',actor) RETURNING journal_id INTO jid;
 FOR rec IN SELECT * FROM (VALUES
 (CASE WHEN kind='SALES_INVOICE' THEN 'receivables' ELSE 'payables' END,CASE WHEN kind='SALES_INVOICE' THEN total ELSE 0 END,CASE WHEN kind='SALES_INVOICE' THEN 0 ELSE total END),
 (CASE WHEN kind='SALES_INVOICE' THEN 'revenue' ELSE 'purchase' END,CASE WHEN kind='SALES_INVOICE' THEN 0 ELSE net END,CASE WHEN kind='SALES_INVOICE' THEN net ELSE 0 END),
 (CASE WHEN kind='SALES_INVOICE' THEN 'output_tax' ELSE 'input_tax' END,CASE WHEN kind='SALES_INVOICE' THEN 0 ELSE tax END,CASE WHEN kind='SALES_INVOICE' THEN tax ELSE 0 END)
 ) AS v(role,d,c) WHERE d+c>0 LOOP
 SELECT m.account_id INTO STRICT aid FROM public.accounting_source_mapping m JOIN public.ledger_account a USING(company_id,account_id) WHERE m.company_id=cid AND m.source_type=kind AND m.account_role=rec.role AND a.active;
 n:=n+1;
 INSERT INTO public.journal_entry_line(company_id,journal_id,line_no,account_id,debit,credit) VALUES(cid,jid,n,aid,rec.d,rec.c);
 END LOOP;
 UPDATE public.accounting_source_queue SET journal_id=jid WHERE company_id=cid AND source_type=kind AND source_id=sid;
 RETURN jid;
END $f$;
REVOKE ALL ON FUNCTION public.generate_invoice_journal(uuid,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.generate_invoice_journal(uuid,text,uuid) TO loomstack_app;
COMMIT;
