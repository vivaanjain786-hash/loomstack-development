-- Applied to loomstack-rls-validation on 2026-12-26 under the final reconciliation request.
-- Target: round-sunset-88148264 / br-wandering-bar-bio3699x / neondb.
-- Supplements 20261226_signed_context_customer_rls.sql with tenant membership
-- checks for internal insert/update policy paths.

BEGIN;

ALTER POLICY customer_company_account_internal_insert
    ON public.customer_company_account
    WITH CHECK (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::UUID
        AND EXISTS (
            SELECT 1 FROM public.user_company_access access
             WHERE access.company_id = customer_company_account.company_id
               AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND access.access_status = 'ACTIVE'
               AND access.revoked_at IS NULL
        )
        AND EXISTS (
            SELECT 1 FROM public.company company
            JOIN public.tenant_user_access tenant_access
              ON tenant_access.tenant_id = company.tenant_id
             WHERE company.company_id = customer_company_account.company_id
               AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND tenant_access.access_status = 'ACTIVE'
        )
    );

ALTER POLICY customer_company_account_internal_update
    ON public.customer_company_account
    USING (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::UUID
        AND EXISTS (
            SELECT 1 FROM public.user_company_access access
             WHERE access.company_id = customer_company_account.company_id
               AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND access.access_status = 'ACTIVE'
               AND access.revoked_at IS NULL
        )
        AND EXISTS (
            SELECT 1 FROM public.company company
            JOIN public.tenant_user_access tenant_access
              ON tenant_access.tenant_id = company.tenant_id
             WHERE company.company_id = customer_company_account.company_id
               AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND tenant_access.access_status = 'ACTIVE'
        )
    )
    WITH CHECK (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::UUID
        AND EXISTS (
            SELECT 1 FROM public.user_company_access access
             WHERE access.company_id = customer_company_account.company_id
               AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND access.access_status = 'ACTIVE'
               AND access.revoked_at IS NULL
        )
        AND EXISTS (
            SELECT 1 FROM public.company company
            JOIN public.tenant_user_access tenant_access
              ON tenant_access.tenant_id = company.tenant_id
             WHERE company.company_id = customer_company_account.company_id
               AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND tenant_access.access_status = 'ACTIVE'
        )
    );

ALTER POLICY customer_identity_internal_insert
    ON public.customer_identity
    WITH CHECK (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND EXISTS (
            SELECT 1 FROM public.user_company_access access
             WHERE access.company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::UUID
               AND access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND access.access_status = 'ACTIVE'
               AND access.revoked_at IS NULL
        )
        AND EXISTS (
            SELECT 1 FROM public.company company
            JOIN public.tenant_user_access tenant_access
              ON tenant_access.tenant_id = company.tenant_id
             WHERE company.company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::UUID
               AND tenant_access.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND tenant_access.access_status = 'ACTIVE'
        )
    );

COMMIT;
