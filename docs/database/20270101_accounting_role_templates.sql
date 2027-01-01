BEGIN;
CREATE TABLE public.accounting_role_capability (role_code text NOT NULL CHECK(role_code IN ('ACCOUNTANT','OWNER','ADMINISTRATOR')), capability text NOT NULL CHECK(capability IN ('READ','DRAFT','APPROVE','POST','RECONCILE','CONFIGURE','REVERSE')), PRIMARY KEY(role_code,capability));
ALTER TABLE public.accounting_role_capability ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.accounting_role_capability FROM PUBLIC,loomstack_app;
INSERT INTO public.accounting_role_capability(role_code,capability) VALUES ('ACCOUNTANT','READ'),('ACCOUNTANT','DRAFT'),('ACCOUNTANT','RECONCILE'),('OWNER','READ'),('OWNER','APPROVE'),('OWNER','POST'),('OWNER','REVERSE'),('ADMINISTRATOR','READ'),('ADMINISTRATOR','CONFIGURE');
COMMIT;
