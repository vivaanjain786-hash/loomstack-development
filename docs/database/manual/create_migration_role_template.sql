-- MANUAL TEMPLATE (DO NOT ADD TO migration_manifest.json)
-- Provision dedicated restricted migration role `loomstack_migrator` on Neon validation.
-- Execute ONCE as `neondb_owner` ONLY after explicit authorization.
--
-- Key security invariants:
--   * LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION
--   * NO membership in neondb_owner, neon_superuser, or cloud_admin
--   * NO access to loomstack_private schema or context_signing_key
--   * Existing SECURITY DEFINER functions stay owned by neondb_owner
--   * public.schema_migrations is append-only (SELECT, INSERT only — no UPDATE/DELETE/TRUNCATE)
--   * Direct non-pooled Neon connection required for migrations and advisory locks

CREATE ROLE loomstack_migrator LOGIN PASSWORD '<CSPRNG_PASSWORD>'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;

GRANT USAGE, CREATE ON SCHEMA public TO loomstack_migrator;
GRANT SELECT, INSERT ON public.schema_migrations TO loomstack_migrator;
CREATE POLICY migrator_select ON public.schema_migrations
  FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_insert ON public.schema_migrations
  FOR INSERT TO loomstack_migrator WITH CHECK (true);
GRANT EXECUTE ON FUNCTION public.loomstack_context_is_valid() TO loomstack_migrator;
GRANT EXECUTE ON FUNCTION public.accounting_has_capability(uuid, text) TO loomstack_migrator;

-- Reference privileges for foreign keys
GRANT REFERENCES, SELECT ON public.company, public.app_user,
  public.user_company_access, public.tenant_user_access,
  public.customer_company_account TO loomstack_migrator;

-- Scoped ownership for tables altered/indexed/governed by pending migrations
-- (3 FORCE RLS tables remain forced even for the table owner)
-- PostgreSQL 16+/18 requires temporary SET OPTION on the target role to run OWNER TO.
GRANT loomstack_migrator TO neondb_owner WITH SET TRUE;
ALTER TABLE public.sales_invoice OWNER TO loomstack_migrator;
ALTER TABLE public.supplier_invoice OWNER TO loomstack_migrator;
ALTER TABLE public.payment_receipt OWNER TO loomstack_migrator;
ALTER TABLE public.payment_allocation OWNER TO loomstack_migrator;
ALTER TABLE public.credit_debit_note OWNER TO loomstack_migrator;
ALTER TABLE public.customer_contact OWNER TO loomstack_migrator;
ALTER TABLE public.customer_identity OWNER TO loomstack_migrator;
ALTER TABLE public.customer_portal_membership OWNER TO loomstack_migrator;
ALTER TABLE public.accounting_period OWNER TO loomstack_migrator;
ALTER TABLE public.accounting_source_queue OWNER TO loomstack_migrator;
ALTER TABLE public.journal_entry OWNER TO loomstack_migrator;
ALTER TABLE public.tally_source_archive OWNER TO loomstack_migrator;
ALTER TABLE public.tally_migration_batch OWNER TO loomstack_migrator;
ALTER TABLE public.tally_staging_record OWNER TO loomstack_migrator;
ALTER TABLE public.tally_migration_exception OWNER TO loomstack_migrator;
ALTER TABLE public.tally_posted_reference OWNER TO loomstack_migrator;
ALTER TABLE public.tally_reconciliation_check OWNER TO loomstack_migrator;
REVOKE SET OPTION FOR loomstack_migrator FROM neondb_owner;

-- Scoped RLS read/write policies so SECURITY DEFINER functions owned by
-- NOBYPASSRLS loomstack_migrator execute properly without BYPASSRLS.
CREATE POLICY migrator_select ON public.app_user FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.company FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.user_company_access FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.tenant_user_access FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.customer_company_account FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.customer_identity FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_all ON public.customer_contact FOR ALL TO loomstack_migrator USING (true) WITH CHECK (true);
CREATE POLICY migrator_all ON public.customer_portal_membership FOR ALL TO loomstack_migrator USING (true) WITH CHECK (true);
CREATE POLICY migrator_select ON public.accounting_source_queue FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.sales_invoice FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.supplier_invoice FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.payment_receipt FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.payment_allocation FOR SELECT TO loomstack_migrator USING (true);
CREATE POLICY migrator_select ON public.credit_debit_note FOR SELECT TO loomstack_migrator USING (true);

-- Prevent accidental PUBLIC grants on newly created objects
ALTER DEFAULT PRIVILEGES FOR ROLE loomstack_migrator IN SCHEMA public
  REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE loomstack_migrator IN SCHEMA public
  REVOKE ALL ON FUNCTIONS FROM PUBLIC;

-- Note: automated provisioning script is backend/scripts/provision_validation_migrator.py
