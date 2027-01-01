DO $test$
DECLARE cid uuid; gid uuid; a uuid; b uuid; fy uuid; per uuid; j uuid;
BEGIN
 SELECT company_id INTO STRICT cid FROM public.company LIMIT 1;
 BEGIN
 INSERT INTO public.account_group(company_id,code,name,classification) VALUES(cid,'TEST-'||gen_random_uuid(),'Test','ASSET') RETURNING group_id INTO gid;
 INSERT INTO public.ledger_account(company_id,group_id,code,name,normal_side) VALUES(cid,gid,'TEST-'||gen_random_uuid(),'Debit','DEBIT') RETURNING account_id INTO a;
 INSERT INTO public.ledger_account(company_id,group_id,code,name,normal_side) VALUES(cid,gid,'TEST-'||gen_random_uuid(),'Credit','CREDIT') RETURNING account_id INTO b;
 INSERT INTO public.financial_year(company_id,starts_on,ends_on) VALUES(cid,'2099-01-01','2099-12-31') RETURNING year_id INTO fy;
 INSERT INTO public.accounting_period(company_id,year_id,starts_on,ends_on) VALUES(cid,fy,'2099-01-01','2099-12-31') RETURNING period_id INTO per;
 INSERT INTO public.journal_entry(company_id,period_id,accounting_date,voucher_type,source_key,origin) VALUES(cid,per,'2099-01-01','TEST',gen_random_uuid()::text,'NATIVE') RETURNING journal_id INTO j;
 INSERT INTO public.journal_entry_line(company_id,journal_id,line_no,account_id,debit) VALUES(cid,j,1,a,100);
 UPDATE public.journal_entry SET status='APPROVED' WHERE company_id=cid AND journal_id=j;
 BEGIN
 UPDATE public.journal_entry SET status='POSTED' WHERE company_id=cid AND journal_id=j;
 RAISE EXCEPTION 'TEST FAILED: unbalanced posting accepted';
 EXCEPTION WHEN raise_exception THEN IF SQLERRM <> 'Unbalanced journal' THEN RAISE; END IF;
 END;
 UPDATE public.journal_entry SET status='DRAFT' WHERE company_id=cid AND journal_id=j;
 INSERT INTO public.journal_entry_line(company_id,journal_id,line_no,account_id,credit) VALUES(cid,j,2,b,100);
 UPDATE public.journal_entry SET status='APPROVED' WHERE company_id=cid AND journal_id=j;
 UPDATE public.journal_entry SET status='POSTED' WHERE company_id=cid AND journal_id=j;
 BEGIN
 UPDATE public.journal_entry SET narration='changed' WHERE company_id=cid AND journal_id=j;
 RAISE EXCEPTION 'TEST FAILED: posted header mutable';
 EXCEPTION WHEN raise_exception THEN IF SQLERRM <> 'Posted journal is immutable' THEN RAISE; END IF;
 END;
 BEGIN
 UPDATE public.journal_entry_line SET debit=200 WHERE company_id=cid AND journal_id=j AND line_no=1;
 RAISE EXCEPTION 'TEST FAILED: posted line mutable';
 EXCEPTION WHEN raise_exception THEN IF SQLERRM <> 'Only draft lines editable' THEN RAISE; END IF;
 END;
 RAISE EXCEPTION USING ERRCODE='ZX001',MESSAGE='Rollback synthetic fixtures';
 EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL;
 END;
END $test$;