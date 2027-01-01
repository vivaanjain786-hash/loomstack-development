BEGIN;
CREATE TABLE public.accounting_source_queue (
 company_id uuid NOT NULL REFERENCES public.company(company_id),
 source_type text NOT NULL CHECK(source_type IN ('SALES_INVOICE','SUPPLIER_INVOICE','PAYMENT_RECEIPT','CREDIT_DEBIT_NOTE')),
 source_id uuid NOT NULL,
 queued_at timestamptz NOT NULL DEFAULT now(),
 journal_id uuid,
 PRIMARY KEY(company_id,source_type,source_id),
 FOREIGN KEY(company_id,journal_id) REFERENCES public.journal_entry(company_id,journal_id)
);
ALTER TABLE public.accounting_source_queue ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.accounting_source_queue FROM PUBLIC,loomstack_app;
CREATE POLICY accounting_source_queue_read ON public.accounting_source_queue FOR SELECT TO loomstack_app USING(public.accounting_has_capability(company_id,'READ'));
GRANT SELECT ON public.accounting_source_queue TO loomstack_app;
CREATE TABLE public.accounting_source_mapping (
 company_id uuid NOT NULL,
 source_type text NOT NULL CHECK(source_type IN ('SALES_INVOICE','SUPPLIER_INVOICE','PAYMENT_RECEIPT','CREDIT_DEBIT_NOTE')),
 account_role text NOT NULL,
 account_id uuid NOT NULL,
 PRIMARY KEY(company_id,source_type,account_role),
 FOREIGN KEY(company_id,account_id) REFERENCES public.ledger_account(company_id,account_id)
);
ALTER TABLE public.accounting_source_mapping ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.accounting_source_mapping FROM PUBLIC,loomstack_app;
CREATE POLICY accounting_source_mapping_read ON public.accounting_source_mapping FOR SELECT TO loomstack_app USING(public.accounting_has_capability(company_id,'READ'));
CREATE POLICY accounting_source_mapping_insert ON public.accounting_source_mapping FOR INSERT TO loomstack_app WITH CHECK(public.accounting_has_capability(company_id,'CONFIGURE'));
GRANT SELECT,INSERT ON public.accounting_source_mapping TO loomstack_app;
COMMIT;
