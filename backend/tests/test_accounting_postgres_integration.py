"""Restricted-role accounting integration; all journal data rolled back."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from test_postgres_security_integration import (
    postgres_engine, _set_signed_context, RUN_POSTGRES_INTEGRATION,
)

pytestmark = pytest.mark.skipif(not RUN_POSTGRES_INTEGRATION, reason="Live validation opt-in required")
COMPANY = "cd66eecb-29e3-41a2-85f9-830b6d10a877"
TENANT = "701c678e-0e15-4261-aa97-aeea10b83df2"
MAKER = "ccc9e3a5-f981-4424-a90f-d6fb67f45b8c"
CHECKER = "f7f3ef82-5617-4517-9aeb-d08a0b1caa7f"


def actor(c, uid):
    _set_signed_context(c, user_id=uid, tenant_id=TENANT, company_id=COMPANY,
                        customer_account_id="", principal_type="internal")


@pytest.mark.parametrize("uid,cap,expected", [
    (MAKER, "DRAFT", True), (MAKER, "REVERSE", True),
    (CHECKER, "APPROVE", True), (CHECKER, "POST", True),
    (CHECKER, "REVERSE", False), (CHECKER, "DRAFT", False),
])
def test_capability(postgres_engine, uid, cap, expected):
    with postgres_engine.connect() as c, c.begin():
        actor(c, uid)
        assert c.execute(text("SELECT public.accounting_has_capability(:cid,:cap)"),
                         {"cid": COMPANY, "cap": cap}).scalar_one() is expected


def test_unsigned_accounting_denied(postgres_engine):
    with postgres_engine.connect() as c, c.begin():
        assert not c.execute(text("SELECT public.accounting_has_capability(:cid,'READ')"),
                             {"cid": COMPANY}).scalar_one()
        assert c.execute(text("SELECT count(*) FROM public.journal_entry")).scalar_one() == 0


def test_reversal_lifecycle(postgres_engine):
    with postgres_engine.connect() as c:
        tx = c.begin()
        try:
            actor(c, MAKER)
            def q(sql, **params):
                return c.execute(text(sql), {"cid": COMPANY, **params})
            token = q("SELECT gen_random_uuid()::text").scalar_one()
            year = q("INSERT INTO public.financial_year(company_id,starts_on,ends_on) VALUES(:cid,'2098-01-01','2098-12-31') RETURNING year_id").scalar_one()
            period = q("INSERT INTO public.accounting_period(company_id,year_id,starts_on,ends_on) VALUES(:cid,:yr,'2098-01-01','2098-12-31') RETURNING period_id", yr=year).scalar_one()
            group = q("INSERT INTO public.account_group(company_id,code,name,classification) VALUES(:cid,:code,'Test','ASSET') RETURNING group_id", code=token).scalar_one()
            accounts = [q("INSERT INTO public.ledger_account(company_id,group_id,code,name,normal_side) VALUES(:cid,:grp,:code,'Test','DEBIT') RETURNING account_id", grp=group, code=token+str(i)).scalar_one() for i in range(2)]
            journal = q("INSERT INTO public.journal_entry(company_id,period_id,accounting_date,voucher_type,source_key,origin) VALUES(:cid,:period,'2098-01-01','TEST',:key,'NATIVE') RETURNING journal_id", period=period, key=token).scalar_one()
            for i, account in enumerate(accounts):
                q("INSERT INTO public.journal_entry_line(company_id,journal_id,line_no,account_id,debit,credit) VALUES(:cid,:jid,:n,:acc,:d,:cr)", jid=journal,n=i+1,acc=account,d=100 if i==0 else 0,cr=100 if i==1 else 0)
            def status(jid, state):
                assert q("UPDATE public.journal_entry SET status=:state WHERE company_id=:cid AND journal_id=:jid", jid=jid,state=state).rowcount == 1
            status(journal,"SUBMITTED")
            with pytest.raises(DBAPIError, match="Independent approver required"):
                with c.begin_nested():
                    status(journal,"APPROVED")
            actor(c,CHECKER)
            status(journal,"APPROVED")
            status(journal,"POSTED")
            actor(c,MAKER)
            rev = q("SELECT public.request_journal_reversal(:cid,:jid,:period,DATE '2098-01-02','Synthetic reversal')",jid=journal,period=period).scalar_one()
            status(rev,"SUBMITTED")
            with pytest.raises(DBAPIError, match="Independent approver required"):
                with c.begin_nested():
                    status(rev,"APPROVED")
            actor(c,CHECKER)
            status(rev,"APPROVED")
            status(rev,"POSTED")
            assert q("SELECT reversal_journal_id FROM public.journal_reversal_link WHERE company_id=:cid AND original_journal_id=:jid",jid=journal).scalar_one() == rev
            actor(c,MAKER)
            with pytest.raises(DBAPIError, match="Already reversed"):
                with c.begin_nested():
                    q("SELECT public.request_journal_reversal(:cid,:jid,:period,DATE '2098-01-02','Duplicate')",jid=journal,period=period)
        finally:
            tx.rollback()
