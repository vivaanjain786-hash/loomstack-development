BEGIN;
CREATE POLICY accounting_config_update ON public.ledger_account FOR UPDATE TO loomstack_app USING (public.accounting_has_capability(company_id,'CONFIGURE')) WITH CHECK (public.accounting_has_capability(company_id,'CONFIGURE'));
GRANT UPDATE(name,active) ON public.ledger_account TO loomstack_app;
CREATE POLICY accounting_group_update ON public.account_group FOR UPDATE TO loomstack_app USING (public.accounting_has_capability(company_id,'CONFIGURE')) WITH CHECK (public.accounting_has_capability(company_id,'CONFIGURE'));
GRANT UPDATE(name) ON public.account_group TO loomstack_app;
CREATE POLICY accounting_bank_update ON public.cash_bank_account FOR UPDATE TO loomstack_app USING (public.accounting_has_capability(company_id,'CONFIGURE')) WITH CHECK (public.accounting_has_capability(company_id,'CONFIGURE'));
GRANT UPDATE(name) ON public.cash_bank_account TO loomstack_app;
COMMIT;
