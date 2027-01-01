-- Validated on loomstack-rls-validation; not promoted to production.
BEGIN;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.schema_migrations FROM loomstack_app;
REVOKE UPDATE, DELETE, TRUNCATE ON public.audit_event FROM loomstack_app;
COMMIT;
