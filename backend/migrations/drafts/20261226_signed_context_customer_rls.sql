-- Applied to loomstack-rls-validation on 2026-12-26 after user approval.
-- Retained here as the exact migration SQL; it is not yet in the authoritative
-- Alembic/schema_migrations chain.
-- Target: project round-sunset-88148264 / br-wandering-bar-bio3699x / neondb.
-- This draft assumes a separately provisioned 32+ byte URL-safe base64 HMAC key.
-- Never put that key in this file, migrations, logs, or Git.

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;

CREATE SCHEMA IF NOT EXISTS loomstack_private;
REVOKE ALL ON SCHEMA loomstack_private FROM PUBLIC;

CREATE TABLE IF NOT EXISTS loomstack_private.context_signing_key (
    key_id TEXT PRIMARY KEY,
    key_material BYTEA NOT NULL CHECK (octet_length(key_material) >= 32),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_loomstack_context_one_active_key
    ON loomstack_private.context_signing_key ((active)) WHERE active;
REVOKE ALL ON loomstack_private.context_signing_key FROM PUBLIC, loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_context_is_valid()
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, loomstack_private
AS $context_verify$
DECLARE
    payload TEXT;
    supplied_hex TEXT;
    supplied_signature BYTEA;
    expected_signature BYTEA;
    signing_key BYTEA;
    claims JSONB;
    issued_at BIGINT;
    expires_at BIGINT;
    now_epoch BIGINT;
    difference INTEGER := 0;
    byte_index INTEGER;
BEGIN
    payload := NULLIF(current_setting('loomstack.context_payload', TRUE), '');
    supplied_hex := NULLIF(current_setting('loomstack.context_signature', TRUE), '');
    IF payload IS NULL OR supplied_hex IS NULL THEN
        RETURN FALSE;
    END IF;

    SELECT key_material INTO signing_key
      FROM loomstack_private.context_signing_key
     WHERE active
     ORDER BY created_at DESC
     LIMIT 1;
    IF signing_key IS NULL THEN
        RETURN FALSE;
    END IF;

    supplied_signature := decode(supplied_hex, 'hex');
    expected_signature := public.hmac(convert_to(payload, 'UTF8'), signing_key, 'sha256');
    IF octet_length(supplied_signature) <> octet_length(expected_signature) THEN
        RETURN FALSE;
    END IF;
    FOR byte_index IN 0..octet_length(expected_signature) - 1 LOOP
        difference := difference | (get_byte(supplied_signature, byte_index)
                                     # get_byte(expected_signature, byte_index));
    END LOOP;
    IF difference <> 0 THEN
        RETURN FALSE;
    END IF;

    claims := payload::JSONB;
    issued_at := (claims ->> 'issued_at')::BIGINT;
    expires_at := (claims ->> 'expires_at')::BIGINT;
    now_epoch := floor(extract(epoch FROM statement_timestamp()))::BIGINT;
    IF claims ->> 'v' <> '1'
       OR claims ->> 'backend_pid' <> pg_backend_pid()::TEXT
       OR issued_at > now_epoch + 5
       OR expires_at <= now_epoch
       OR expires_at <= issued_at
       OR expires_at - issued_at > 120
       OR NULLIF(claims ->> 'nonce', '') IS NULL THEN
        RETURN FALSE;
    END IF;

    RETURN claims ->> 'user_id'
               IS NOT DISTINCT FROM NULLIF(current_setting('loomstack.user_id', TRUE), '')
       AND claims ->> 'tenant_id'
               IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('loomstack.tenant_id', TRUE), ''), '')
       AND claims ->> 'company_id'
               IS NOT DISTINCT FROM NULLIF(current_setting('loomstack.company_id', TRUE), '')
       AND claims ->> 'customer_account_id'
               IS NOT DISTINCT FROM COALESCE(NULLIF(current_setting('loomstack.customer_account_id', TRUE), ''), '')
       AND claims ->> 'principal_type'
               IS NOT DISTINCT FROM NULLIF(current_setting('loomstack.principal_type', TRUE), '');
EXCEPTION WHEN OTHERS THEN
    RETURN FALSE;
END;
$context_verify$;

REVOKE ALL ON FUNCTION public.loomstack_context_is_valid() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_context_is_valid() TO loomstack_app;

-- Add a signature check to every existing application policy that reads a
-- LoomStack custom GUC. The original predicate is preserved and strengthened.
DO $gate_existing_policies$
DECLARE
    policy_row RECORD;
    using_clause TEXT;
    check_clause TEXT;
    gated_count INTEGER := 0;
BEGIN
    FOR policy_row IN
        SELECT p.polname,
               p.polrelid::REGCLASS AS relation_name,
               pg_get_expr(p.polqual, p.polrelid) AS using_expression,
               pg_get_expr(p.polwithcheck, p.polrelid) AS check_expression
          FROM pg_policy p
         WHERE (SELECT oid FROM pg_roles WHERE rolname = 'loomstack_app') = ANY(p.polroles)
           AND (COALESCE(pg_get_expr(p.polqual, p.polrelid), '')
                || COALESCE(pg_get_expr(p.polwithcheck, p.polrelid), '')) LIKE '%loomstack.%'
    LOOP
        using_clause := CASE
            WHEN policy_row.using_expression IS NULL THEN ''
            ELSE format(' USING ((%s) AND public.loomstack_context_is_valid())',
                        policy_row.using_expression)
        END;
        check_clause := CASE
            WHEN policy_row.check_expression IS NULL THEN ''
            ELSE format(' WITH CHECK ((%s) AND public.loomstack_context_is_valid())',
                        policy_row.check_expression)
        END;
        EXECUTE format('ALTER POLICY %I ON %s%s%s',
                       policy_row.polname, policy_row.relation_name,
                       using_clause, check_clause);
        gated_count := gated_count + 1;
    END LOOP;
    IF gated_count = 0 THEN
        RAISE EXCEPTION 'No LoomStack application RLS policies were signature-gated';
    END IF;
END;
$gate_existing_policies$;

-- Customer portal membership must be visible only to the signed customer
-- principal for the selected account. It is a parent authorization record for
-- the customer-account read policy below.
ALTER TABLE public.customer_portal_membership ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.customer_portal_membership FORCE ROW LEVEL SECURITY;
CREATE POLICY customer_portal_membership_signed_self_read
    ON public.customer_portal_membership
    FOR SELECT TO loomstack_app
    USING (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'customer'
        AND user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
        AND customer_account_id = NULLIF(current_setting('loomstack.customer_account_id', TRUE), '')::UUID
        AND status = 'ACTIVE'
        AND revoked_at IS NULL
    );

ALTER TABLE public.customer_company_account ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.customer_company_account FORCE ROW LEVEL SECURITY;

CREATE POLICY customer_company_account_internal_read
    ON public.customer_company_account
    FOR SELECT TO loomstack_app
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
    );

CREATE POLICY customer_company_account_customer_read
    ON public.customer_company_account
    FOR SELECT TO loomstack_app
    USING (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'customer'
        AND company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::UUID
        AND customer_account_id = NULLIF(current_setting('loomstack.customer_account_id', TRUE), '')::UUID
        AND EXISTS (
            SELECT 1 FROM public.customer_portal_membership membership
             WHERE membership.customer_account_id = customer_company_account.customer_account_id
               AND membership.user_id = NULLIF(current_setting('loomstack.user_id', TRUE), '')::UUID
               AND membership.status = 'ACTIVE'
               AND membership.revoked_at IS NULL
        )
    );

CREATE POLICY customer_company_account_internal_insert
    ON public.customer_company_account
    FOR INSERT TO loomstack_app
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
    );

CREATE POLICY customer_company_account_internal_update
    ON public.customer_company_account
    FOR UPDATE TO loomstack_app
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
    );

-- customer_identity is company-shared master data. Read is allowed only when
-- the signed internal principal can see a linked account in its selected company.
ALTER TABLE public.customer_identity ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.customer_identity FORCE ROW LEVEL SECURITY;
CREATE POLICY customer_identity_internal_read
    ON public.customer_identity
    FOR SELECT TO loomstack_app
    USING (
        public.loomstack_context_is_valid()
        AND NULLIF(current_setting('loomstack.principal_type', TRUE), '') = 'internal'
        AND EXISTS (
            SELECT 1 FROM public.customer_company_account account
             WHERE account.customer_identity_id = customer_identity.customer_identity_id
               AND account.company_id = NULLIF(current_setting('loomstack.company_id', TRUE), '')::UUID
        )
    );
CREATE POLICY customer_identity_internal_insert
    ON public.customer_identity
    FOR INSERT TO loomstack_app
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
    );

COMMIT;
