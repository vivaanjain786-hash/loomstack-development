BEGIN;

-- Customer Master Missing-Contact Support & Portal Onboarding Hardening
--
-- Pre-existing verified schema on Neon validation:
--   - public.customer_contact.email is already NULLABLE
--   - public.customer_contact.phone is already NULLABLE
--   - public.customer_identity already enforces CHECK (pan IS NOT NULL OR gstin IS NOT NULL)
--   - public.customer_company_account already enforces UNIQUE (company_id, customer_account_id)
--     and UNIQUE (company_id, customer_identity_id)
--   - public.customer_portal_membership already enforces UNIQUE (user_id, customer_account_id)
--
-- This migration preserves nullable contact columns (never dummy defaults),
-- adds anti-placeholder CHECK constraints, adds staff-authorized single-use
-- hashed invitations, adds onboarding & MFA gate columns, and installs a
-- SECURITY DEFINER invitation claim function that links to the existing
-- customer identity and company account without creating duplicate masters.

-- ---------------------------------------------------------------------------
-- 1. Anti-placeholder CHECK constraints on nullable customer_contact fields
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.customer_contact'::regclass
      AND conname = 'customer_contact_email_not_dummy_check'
  ) THEN
    ALTER TABLE public.customer_contact
      ADD CONSTRAINT customer_contact_email_not_dummy_check
      CHECK (
        email IS NULL
        OR (
          btrim(email) <> ''
          AND position('@' in email) > 1
          AND lower(btrim(email)) NOT IN (
            'none', 'na', 'n/a', 'null', '-', '--', 'nil', 'unknown', 'dummy',
            'test@test.com', 'dummy@example.com', 'unknown@example.com',
            'placeholder@example.com', 'noreply@example.com', 'noemail@example.com',
            'na@na.com', 'a@b.com'
          )
        )
      ) NOT VALID;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.customer_contact'::regclass
      AND conname = 'customer_contact_phone_not_dummy_check'
  ) THEN
    ALTER TABLE public.customer_contact
      ADD CONSTRAINT customer_contact_phone_not_dummy_check
      CHECK (
        phone IS NULL
        OR (
          btrim(phone) <> ''
          AND length(regexp_replace(phone, '[^0-9]', '', 'g')) BETWEEN 10 AND 15
          AND right(regexp_replace(phone, '[^0-9]', '', 'g'), 10) NOT IN (
            '0000000000', '1111111111', '2222222222', '3333333333',
            '4444444444', '5555555555', '6666666666', '7777777777',
            '8888888888', '9999999999', '1234567890', '0123456789',
            '9876543210'
          )
        )
      ) NOT VALID;
  END IF;
END $$;

-- Guard against duplicate customer identities by normalized PAN / GSTIN when clean.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_indexes
    WHERE schemaname = 'public' AND indexname = 'uq_customer_identity_gstin_norm'
  ) AND NOT EXISTS (
    SELECT upper(btrim(gstin))
    FROM public.customer_identity
    WHERE gstin IS NOT NULL
    GROUP BY upper(btrim(gstin))
    HAVING COUNT(*) > 1
  ) THEN
    CREATE UNIQUE INDEX uq_customer_identity_gstin_norm
      ON public.customer_identity (upper(btrim(gstin)))
      WHERE gstin IS NOT NULL;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_indexes
    WHERE schemaname = 'public' AND indexname = 'uq_customer_identity_pan_norm'
  ) AND NOT EXISTS (
    SELECT upper(btrim(pan))
    FROM public.customer_identity
    WHERE pan IS NOT NULL
    GROUP BY upper(btrim(pan))
    HAVING COUNT(*) > 1
  ) THEN
    CREATE UNIQUE INDEX uq_customer_identity_pan_norm
      ON public.customer_identity (upper(btrim(pan)))
      WHERE pan IS NOT NULL;
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 2. Staff-authorized single-use portal invitation / account-claim table
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.customer_portal_invitation (
  invitation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL,
  customer_account_id uuid NOT NULL,
  customer_identity_id uuid NOT NULL,
  token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
  status text NOT NULL DEFAULT 'PENDING'
    CHECK (status IN ('PENDING', 'CLAIMED', 'REVOKED', 'EXPIRED')),
  issued_by uuid NOT NULL REFERENCES public.app_user(user_id),
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  claimed_by_user_id uuid REFERENCES public.app_user(user_id),
  claimed_at timestamptz,
  revoked_by uuid REFERENCES public.app_user(user_id),
  revoked_at timestamptz,
  notes text,
  FOREIGN KEY (company_id, customer_account_id)
    REFERENCES public.customer_company_account(company_id, customer_account_id),
  FOREIGN KEY (customer_identity_id)
    REFERENCES public.customer_identity(customer_identity_id),
  CHECK (expires_at > issued_at)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_portal_invitation_active
  ON public.customer_portal_invitation (company_id, customer_account_id)
  WHERE status = 'PENDING';

ALTER TABLE public.customer_portal_invitation ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.customer_portal_invitation FROM PUBLIC, loomstack_app;

DROP POLICY IF EXISTS customer_portal_invitation_internal_select
  ON public.customer_portal_invitation;
CREATE POLICY customer_portal_invitation_internal_select
  ON public.customer_portal_invitation
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

DROP POLICY IF EXISTS customer_portal_invitation_internal_insert
  ON public.customer_portal_invitation;
CREATE POLICY customer_portal_invitation_internal_insert
  ON public.customer_portal_invitation
  FOR INSERT TO loomstack_app
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND status = 'PENDING'
    AND issued_by = nullif(current_setting('loomstack.user_id', true), '')::uuid
  );

DROP POLICY IF EXISTS customer_portal_invitation_internal_update
  ON public.customer_portal_invitation;
CREATE POLICY customer_portal_invitation_internal_update
  ON public.customer_portal_invitation
  FOR UPDATE TO loomstack_app
  USING (
    public.loomstack_internal_company_ok(company_id)
    AND status = 'PENDING'
  )
  WITH CHECK (
    public.loomstack_internal_company_ok(company_id)
    AND status IN ('REVOKED', 'EXPIRED')
  );

GRANT SELECT, INSERT ON public.customer_portal_invitation TO loomstack_app;
GRANT UPDATE (status, revoked_by, revoked_at)
  ON public.customer_portal_invitation TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 3. Onboarding and MFA gate columns on customer_portal_membership
-- ---------------------------------------------------------------------------
ALTER TABLE public.customer_portal_membership
  ADD COLUMN IF NOT EXISTS onboarding_status text NOT NULL DEFAULT 'PENDING_CONTACT_VERIFICATION',
  ADD COLUMN IF NOT EXISTS onboarding_completed_at timestamptz,
  ADD COLUMN IF NOT EXISTS mfa_required boolean NOT NULL DEFAULT true,
  ADD COLUMN IF NOT EXISTS mfa_verified_at timestamptz,
  ADD COLUMN IF NOT EXISTS claimed_via_invitation_id uuid
    REFERENCES public.customer_portal_invitation(invitation_id);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.customer_portal_membership'::regclass
      AND conname = 'customer_portal_membership_onboarding_status_check'
  ) THEN
    ALTER TABLE public.customer_portal_membership
      ADD CONSTRAINT customer_portal_membership_onboarding_status_check
      CHECK (
        onboarding_status IN (
          'PENDING_CONTACT_VERIFICATION',
          'PENDING_VERIFICATION',
          'PENDING_MFA',
          'COMPLETE'
        )
      );
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 4. Atomic SECURITY DEFINER invitation claim function
--    Links authenticated user to EXISTING customer_identity + customer_company_account.
--    Never creates duplicate customer masters; rejects missing/dummy contacts;
--    never permits claiming via business name, PAN, or GSTIN alone.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.claim_customer_portal_invitation(
  p_token_sha256 text,
  p_user_id uuid,
  p_contact_email text,
  p_contact_phone text
)
RETURNS TABLE (
  invitation_id uuid,
  company_id uuid,
  customer_account_id uuid,
  customer_identity_id uuid,
  membership_id uuid,
  onboarding_status text
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  inv public.customer_portal_invitation%ROWTYPE;
  mem_id uuid;
  user_email_ver timestamptz;
  user_phone_ver timestamptz;
  next_status text;
  clean_email text;
  clean_phone text;
  phone_digits text;
BEGIN
  clean_email := lower(btrim(coalesce(p_contact_email, '')));
  clean_phone := btrim(coalesce(p_contact_phone, ''));
  phone_digits := regexp_replace(clean_phone, '[^0-9]', '', 'g');

  IF clean_email = '' OR position('@' in clean_email) <= 1 THEN
    RAISE EXCEPTION 'Valid email address is required for portal onboarding';
  END IF;
  IF clean_phone = '' OR length(phone_digits) NOT BETWEEN 10 AND 15 THEN
    RAISE EXCEPTION 'Valid primary mobile number is required for portal onboarding';
  END IF;
  IF public.loomstack_context_is_valid() IS DISTINCT FROM true
     OR current_setting('loomstack.principal_type', true) IS DISTINCT FROM 'customer' THEN
    RAISE EXCEPTION 'Valid signed customer context required to claim invitation';
  END IF;
  IF p_user_id IS NULL THEN
    RAISE EXCEPTION 'Authenticated user is required to claim invitation';
  END IF;
  IF p_user_id IS DISTINCT FROM nullif(current_setting('loomstack.user_id', true), '')::uuid THEN
    RAISE EXCEPTION 'Cannot claim invitation on behalf of another user';
  END IF;

  SELECT * INTO inv
  FROM public.customer_portal_invitation i
  WHERE i.token_sha256 = lower(btrim(coalesce(p_token_sha256, '')))
  FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'Invalid invitation claim token';
  END IF;
  IF inv.status <> 'PENDING' THEN
    RAISE EXCEPTION 'Invitation is no longer active (%)', inv.status;
  END IF;
  IF inv.expires_at <= now() THEN
    UPDATE public.customer_portal_invitation
    SET status = 'EXPIRED'
    WHERE customer_portal_invitation.invitation_id = inv.invitation_id;
    RAISE EXCEPTION 'Invitation claim token has expired';
  END IF;

  -- Confirm account still belongs to the invitation's company and identity.
  PERFORM 1
  FROM public.customer_company_account cca
  WHERE cca.company_id = inv.company_id
    AND cca.customer_account_id = inv.customer_account_id
    AND cca.customer_identity_id = inv.customer_identity_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Invitation account linkage mismatch';
  END IF;

  SELECT u.email_verified_at, u.phone_verified_at
  INTO STRICT user_email_ver, user_phone_ver
  FROM public.app_user u
  WHERE u.user_id = p_user_id AND u.status = 'ACTIVE';

  IF user_email_ver IS NOT NULL AND user_phone_ver IS NOT NULL THEN
    next_status := 'PENDING_MFA';
  ELSE
    next_status := 'PENDING_VERIFICATION';
  END IF;

  -- Record primary contact on the EXISTING customer_company_account (never dummy values).
  IF EXISTS (
    SELECT 1 FROM public.customer_contact cc
    WHERE cc.customer_account_id = inv.customer_account_id
      AND cc.is_primary = true
  ) THEN
    UPDATE public.customer_contact cc
    SET email = clean_email,
        phone = clean_phone,
        consent_status = CASE WHEN cc.consent_status = 'UNKNOWN' THEN 'PENDING' ELSE cc.consent_status END
    WHERE cc.customer_account_id = inv.customer_account_id
      AND cc.is_primary = true;
  ELSE
    INSERT INTO public.customer_contact(
      customer_account_id, contact_type, contact_name, phone, email, is_primary, consent_status
    )
    VALUES (
      inv.customer_account_id, 'PORTAL_PRIMARY',
      (SELECT ci.display_name FROM public.customer_identity ci
        WHERE ci.customer_identity_id = inv.customer_identity_id),
      clean_phone, clean_email, true, 'PENDING'
    );
  END IF;

  -- Link user to the EXISTING customer_company_account idempotently.
  INSERT INTO public.customer_portal_membership(
    user_id, customer_account_id, status, onboarding_status, mfa_required,
    claimed_via_invitation_id
  )
  VALUES (
    p_user_id, inv.customer_account_id, 'ACTIVE', next_status, true, inv.invitation_id
  )
  ON CONFLICT (user_id, customer_account_id) DO UPDATE
    SET status = 'ACTIVE',
        revoked_at = NULL,
        onboarding_status = EXCLUDED.onboarding_status,
        claimed_via_invitation_id = EXCLUDED.claimed_via_invitation_id
  RETURNING customer_portal_membership.membership_id INTO mem_id;

  UPDATE public.customer_portal_invitation
  SET status = 'CLAIMED',
      claimed_by_user_id = p_user_id,
      claimed_at = now()
  WHERE customer_portal_invitation.invitation_id = inv.invitation_id;

  RETURN QUERY SELECT
    inv.invitation_id,
    inv.company_id,
    inv.customer_account_id,
    inv.customer_identity_id,
    mem_id,
    next_status;
END $f$;

REVOKE ALL ON FUNCTION public.claim_customer_portal_invitation(text, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.claim_customer_portal_invitation(text, uuid, text, text) TO loomstack_app;

COMMIT;
