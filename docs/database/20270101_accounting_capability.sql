BEGIN;
CREATE FUNCTION public.accounting_has_capability(target_company uuid, required_capability text) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $f$
 SELECT coalesce(public.loomstack_context_is_valid() AND current_setting('loomstack.principal_type',true)='internal' AND target_company=nullif(current_setting('loomstack.company_id',true),'')::uuid AND EXISTS (SELECT 1 FROM public.accounting_access_grant g JOIN public.user_company_access u ON u.company_id=g.company_id AND u.user_id=g.user_id JOIN public.company c ON c.company_id=g.company_id JOIN public.tenant_user_access t ON t.tenant_id=c.tenant_id AND t.user_id=g.user_id WHERE g.company_id=target_company AND g.user_id=nullif(current_setting('loomstack.user_id',true),'')::uuid AND g.capability=required_capability AND g.revoked_at IS NULL AND u.access_status='ACTIVE' AND t.access_status='ACTIVE'),false)
$f$;
REVOKE ALL ON FUNCTION public.accounting_has_capability(uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.accounting_has_capability(uuid,text) TO loomstack_app;
COMMIT;
