-- Self-Service Verified Customer Portal Profile & Enquiries (No Mandatory Invitation)
--
-- Security guarantees:
--   1. After BOTH email and WhatsApp OTP verification, customers automatically get
--      an isolated public.customer_portal_profile (account_tier = 'SELF_SERVICE').
--   2. NEVER automatically links a user to existing customer_identity,
--      customer_company_account, or financial records based on name/email/phone/PAN/GSTIN.
--   3. Administrators link verified users to existing business accounts explicitly via
--      loomstack_admin_link_customer_profile(), enforcing company/tenant scope & audit logging.
--   4. Self-service enquiries live in public.customer_portal_enquiry, isolated strictly
--      by user_id via SECURITY DEFINER functions (zero direct table grants to loomstack_app).
--   5. Legacy customer_portal_invitation APIs remain untouched for backward compatibility.

-- ---------------------------------------------------------------------------
-- 1. Isolated self-service verified customer portal profile
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.customer_portal_profile (
  profile_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL UNIQUE REFERENCES public.app_user(user_id),
  full_name text NOT NULL,
  email text NOT NULL,
  phone_e164 text NOT NULL,
  account_tier text NOT NULL DEFAULT 'SELF_SERVICE'
    CHECK (account_tier IN ('SELF_SERVICE', 'LINKED')),
  onboarding_status text NOT NULL DEFAULT 'COMPLETE'
    CHECK (onboarding_status IN ('COMPLETE', 'SUSPENDED')),
  email_verified_at timestamptz NOT NULL,
  phone_verified_at timestamptz NOT NULL,
  linked_company_id uuid REFERENCES public.company(company_id),
  linked_customer_account_id uuid REFERENCES public.customer_company_account(customer_account_id),
  linked_by_user_id uuid REFERENCES public.app_user(user_id),
  linked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_customer_portal_profile_linked_acct
  ON public.customer_portal_profile (linked_customer_account_id)
  WHERE linked_customer_account_id IS NOT NULL;

ALTER TABLE public.customer_portal_profile ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.customer_portal_profile FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 2. Self-service customer enquiries (no company account/invitation required)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.customer_portal_enquiry (
  enquiry_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public.app_user(user_id),
  company_slug text,
  design_id text NOT NULL,
  design_number text,
  mill_name text,
  quantity numeric(14, 2) NOT NULL CHECK (quantity > 0),
  unit text NOT NULL CHECK (unit IN ('METRE', 'TAKA', 'ROLL')),
  notes text,
  status text NOT NULL DEFAULT 'SUBMITTED'
    CHECK (status IN ('SUBMITTED', 'UNDER_REVIEW', 'QUOTED', 'CLOSED')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_customer_portal_enquiry_user_time
  ON public.customer_portal_enquiry (user_id, created_at DESC);

ALTER TABLE public.customer_portal_enquiry ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.customer_portal_enquiry FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 3. Update dual-verification finalize to auto-create self-service profile
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_pending_reg_finalize(p_token_hash text)
RETURNS TABLE (
  user_id uuid,
  email text,
  full_name text,
  phone_e164 text,
  status text,
  email_verified_at timestamptz,
  phone_verified_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_reg public.pending_customer_registration%ROWTYPE;
  v_uid uuid;
BEGIN
  SELECT * INTO v_reg
  FROM public.pending_customer_registration r
  WHERE r.registration_token_hash = lower(btrim(p_token_hash))
  FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'Pending registration not found' USING ERRCODE = 'P0002';
  END IF;
  IF v_reg.status = 'COMPLETED' THEN
    RAISE EXCEPTION 'Registration has already been completed' USING ERRCODE = '23505';
  END IF;
  IF v_reg.status <> 'PENDING' OR v_reg.expires_at <= now() THEN
    IF v_reg.status = 'PENDING' THEN
      UPDATE public.pending_customer_registration
      SET status = 'EXPIRED', updated_at = now()
      WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;
    END IF;
    RAISE EXCEPTION 'Pending registration expired or inactive' USING ERRCODE = 'P0001';
  END IF;
  IF v_reg.email_verified_at IS NULL OR v_reg.phone_verified_at IS NULL THEN
    RAISE EXCEPTION 'Both email and WhatsApp mobile number must be verified before account creation'
      USING ERRCODE = 'P0001';
  END IF;
  IF EXISTS (SELECT 1 FROM public.app_user u WHERE lower(u.email) = v_reg.email) THEN
    RAISE EXCEPTION 'An account with this email already exists' USING ERRCODE = '23505';
  END IF;

  INSERT INTO public.app_user (
    email, full_name, phone_e164, password_hash, status,
    email_verified_at, phone_verified_at, created_at, updated_at
  )
  VALUES (
    v_reg.email, v_reg.full_name, v_reg.phone_e164, v_reg.password_hash, 'ACTIVE',
    v_reg.email_verified_at, v_reg.phone_verified_at, now(), now()
  )
  RETURNING public.app_user.user_id INTO v_uid;

  -- Automatically establish isolated self-service customer portal identity.
  -- NEVER links to existing financial records based on name/email/phone.
  INSERT INTO public.customer_portal_profile (
    user_id, full_name, email, phone_e164, account_tier, onboarding_status,
    email_verified_at, phone_verified_at
  )
  VALUES (
    v_uid, v_reg.full_name, v_reg.email, v_reg.phone_e164, 'SELF_SERVICE', 'COMPLETE',
    v_reg.email_verified_at, v_reg.phone_verified_at
  );

  UPDATE public.pending_customer_registration
  SET status = 'COMPLETED',
      completed_user_id = v_uid,
      completed_at = now(),
      updated_at = now()
  WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;

  PERFORM public.loomstack_auth_log_event(
    v_uid, NULL, 'AUTH_CUSTOMER_DUAL_VERIFIED_REGISTERED', 'app_user', v_uid,
    'SUCCESS', 'Both email and WhatsApp verified; self-service portal profile established',
    jsonb_build_object('registration_id', v_reg.registration_id, 'account_tier', 'SELF_SERVICE')
  );

  RETURN QUERY SELECT v_uid, v_reg.email, v_reg.full_name, v_reg.phone_e164,
    'ACTIVE'::text, v_reg.email_verified_at, v_reg.phone_verified_at;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_finalize(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_finalize(text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 4. Get or lazily initialize self-service profile for verified users
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_get_or_init_portal_profile(p_user_id uuid)
RETURNS TABLE (
  profile_id uuid,
  user_id uuid,
  full_name text,
  email text,
  phone_e164 text,
  account_tier text,
  onboarding_status text,
  email_verified_at timestamptz,
  phone_verified_at timestamptz,
  linked_company_id uuid,
  linked_customer_account_id uuid,
  linked_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_user public.app_user%ROWTYPE;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.customer_portal_profile p WHERE p.user_id = p_user_id) THEN
    SELECT * INTO v_user FROM public.app_user u WHERE u.user_id = p_user_id;
    IF FOUND
       AND v_user.email_verified_at IS NOT NULL
       AND v_user.phone_verified_at IS NOT NULL
       AND v_user.phone_e164 IS NOT NULL THEN
      INSERT INTO public.customer_portal_profile (
        user_id, full_name, email, phone_e164, account_tier, onboarding_status,
        email_verified_at, phone_verified_at
      )
      VALUES (
        v_user.user_id, v_user.full_name, lower(btrim(v_user.email)), v_user.phone_e164,
        'SELF_SERVICE', 'COMPLETE', v_user.email_verified_at, v_user.phone_verified_at
      )
      ON CONFLICT (user_id) DO NOTHING;
    END IF;
  END IF;

  RETURN QUERY
  SELECT p.profile_id, p.user_id, p.full_name, p.email, p.phone_e164,
         p.account_tier, p.onboarding_status, p.email_verified_at, p.phone_verified_at,
         p.linked_company_id, p.linked_customer_account_id, p.linked_at
  FROM public.customer_portal_profile p
  WHERE p.user_id = p_user_id;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_get_or_init_portal_profile(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_get_or_init_portal_profile(uuid) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 5. Staff-only explicit linking of verified user -> existing customer account
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_admin_link_customer_profile(
  p_admin_user_id uuid,
  p_company_id uuid,
  p_target_user_id uuid,
  p_customer_account_id uuid
)
RETURNS TABLE (
  membership_id uuid,
  profile_id uuid,
  account_tier text,
  linked_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_user public.app_user%ROWTYPE;
  v_acct_company uuid;
  v_acct_identity uuid;
  v_mid uuid;
  v_pid uuid;
  v_now timestamptz := now();
BEGIN
  SELECT * INTO v_user FROM public.app_user u WHERE u.user_id = p_target_user_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Target user not found' USING ERRCODE = 'P0002';
  END IF;
  IF v_user.status <> 'ACTIVE' THEN
    RAISE EXCEPTION 'Target user is not active' USING ERRCODE = 'P0001';
  END IF;
  IF v_user.email_verified_at IS NULL OR v_user.phone_verified_at IS NULL THEN
    RAISE EXCEPTION 'Target user must have verified email and WhatsApp before linking'
      USING ERRCODE = 'P0001';
  END IF;

  SELECT cca.company_id, cca.customer_identity_id
    INTO v_acct_company, v_acct_identity
  FROM public.customer_company_account cca
  WHERE cca.customer_account_id = p_customer_account_id;

  IF v_acct_company IS NULL OR v_acct_company <> p_company_id THEN
    RAISE EXCEPTION 'Customer account does not belong to the active company'
      USING ERRCODE = '42501';
  END IF;

  INSERT INTO public.customer_portal_membership (
    user_id, company_id, customer_account_id, customer_identity_id,
    status, onboarding_status, mfa_required
  )
  VALUES (
    p_target_user_id, p_company_id, p_customer_account_id, v_acct_identity,
    'ACTIVE', 'COMPLETE', false
  )
  ON CONFLICT (user_id, customer_account_id) DO UPDATE
    SET status = 'ACTIVE',
        onboarding_status = 'COMPLETE'
  RETURNING public.customer_portal_membership.membership_id INTO v_mid;

  INSERT INTO public.customer_portal_profile (
    user_id, full_name, email, phone_e164, account_tier, onboarding_status,
    email_verified_at, phone_verified_at, linked_company_id,
    linked_customer_account_id, linked_by_user_id, linked_at, updated_at
  )
  VALUES (
    v_user.user_id, v_user.full_name, lower(btrim(v_user.email)), v_user.phone_e164,
    'LINKED', 'COMPLETE', v_user.email_verified_at, v_user.phone_verified_at,
    p_company_id, p_customer_account_id, p_admin_user_id, v_now, v_now
  )
  ON CONFLICT (user_id) DO UPDATE
    SET account_tier = 'LINKED',
        linked_company_id = p_company_id,
        linked_customer_account_id = p_customer_account_id,
        linked_by_user_id = p_admin_user_id,
        linked_at = v_now,
        updated_at = v_now
  RETURNING public.customer_portal_profile.profile_id INTO v_pid;

  PERFORM public.loomstack_auth_log_event(
    p_admin_user_id, p_company_id, 'AUTH_ADMIN_LINKED_CUSTOMER_ACCOUNT',
    'customer_portal_profile', v_pid, 'SUCCESS',
    'Administrator explicitly linked verified user to company customer account',
    jsonb_build_object(
      'target_user_id', p_target_user_id,
      'customer_account_id', p_customer_account_id,
      'membership_id', v_mid
    )
  );

  RETURN QUERY SELECT v_mid, v_pid, 'LINKED'::text, v_now;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_admin_link_customer_profile(uuid, uuid, uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_admin_link_customer_profile(uuid, uuid, uuid, uuid) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 6. Self-service customer enquiries (strict user_id isolation)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_portal_submit_self_enquiry(
  p_user_id uuid,
  p_company_slug text,
  p_design_id text,
  p_design_number text,
  p_mill_name text,
  p_quantity numeric,
  p_unit text,
  p_notes text DEFAULT NULL
)
RETURNS TABLE (
  enquiry_id uuid,
  status text,
  created_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_eid uuid;
  v_status text;
  v_ts timestamptz;
BEGIN
  IF p_quantity IS NULL OR p_quantity <= 0 THEN
    RAISE EXCEPTION 'Quantity must be greater than zero' USING ERRCODE = '22023';
  END IF;
  IF upper(btrim(p_unit)) NOT IN ('METRE', 'TAKA', 'ROLL') THEN
    RAISE EXCEPTION 'Unit must be METRE, TAKA, or ROLL' USING ERRCODE = '22023';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM public.app_user u
    WHERE u.user_id = p_user_id
      AND u.status = 'ACTIVE'
      AND u.email_verified_at IS NOT NULL
      AND u.phone_verified_at IS NOT NULL
  ) THEN
    RAISE EXCEPTION 'Verified customer account required to submit enquiries'
      USING ERRCODE = '42501';
  END IF;

  INSERT INTO public.customer_portal_enquiry (
    user_id, company_slug, design_id, design_number, mill_name, quantity, unit, notes
  )
  VALUES (
    p_user_id, NULLIF(btrim(p_company_slug), ''), btrim(p_design_id),
    NULLIF(btrim(p_design_number), ''), NULLIF(btrim(p_mill_name), ''),
    p_quantity, upper(btrim(p_unit)), NULLIF(btrim(p_notes), '')
  )
  RETURNING public.customer_portal_enquiry.enquiry_id,
            public.customer_portal_enquiry.status,
            public.customer_portal_enquiry.created_at
  INTO v_eid, v_status, v_ts;

  RETURN QUERY SELECT v_eid, v_status, v_ts;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_portal_submit_self_enquiry(uuid, text, text, text, text, numeric, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_portal_submit_self_enquiry(uuid, text, text, text, text, numeric, text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_portal_list_self_enquiries(p_user_id uuid)
RETURNS TABLE (
  enquiry_id uuid,
  company_slug text,
  design_id text,
  design_number text,
  mill_name text,
  quantity numeric,
  unit text,
  notes text,
  status text,
  created_at timestamptz
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT e.enquiry_id, e.company_slug, e.design_id, e.design_number,
         e.mill_name, e.quantity, e.unit, e.notes, e.status, e.created_at
  FROM public.customer_portal_enquiry e
  WHERE e.user_id = p_user_id
  ORDER BY e.created_at DESC
  LIMIT 100;
$f$;

REVOKE ALL ON FUNCTION public.loomstack_portal_list_self_enquiries(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_portal_list_self_enquiries(uuid) TO loomstack_app;
