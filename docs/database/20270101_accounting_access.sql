BEGIN;
CREATE TABLE public.accounting_access_grant (company_id uuid NOT NULL REFERENCES public.company(company_id), user_id uuid NOT NULL REFERENCES public.app_user(user_id), capability text NOT NULL CHECK(capability IN ('READ','DRAFT','APPROVE','POST','RECONCILE','CONFIGURE','REVERSE')), granted_by uuid NOT NULL REFERENCES public.app_user(user_id), granted_at timestamptz NOT NULL DEFAULT now(), revoked_at timestamptz, PRIMARY KEY(company_id,user_id,capability));
ALTER TABLE public.accounting_access_grant ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.accounting_access_grant FROM PUBLIC,loomstack_app;
COMMIT;
