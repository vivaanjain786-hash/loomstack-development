-- Authentication Authority, Sessions, Action Tokens, Verification Challenges,
-- MFA Factors, Recovery Codes, and Pre-Membership Customer Onboarding Hardening.
--
-- Security guarantees:
--   1. Never disables RLS or FORCE RLS on any table.
--   2. Never grants loomstack_app direct SELECT/UPDATE on public.app_user,
--      password hashes, action token hashes, OTP hashes, session tokens, or MFA secrets.
--   3. All pre-authentication lookups return ONLY the single requested identity.
--   4. All sessions, activation tokens, reset tokens, and OTP challenges are stored
--      solely as SHA-256 hashes with expiry, single-use/revocation, and audit logging.
--   5. Supports signed pre-membership customer_onboarding context for invitation
--      claiming while strictly enforcing verified email & mobile ownership.

-- ---------------------------------------------------------------------------
-- 1. Auth security state table (avoids altering neondb_owner-owned app_user)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.auth_user_security (
  user_id uuid PRIMARY KEY REFERENCES public.app_user(user_id) ON DELETE CASCADE,
  password_changed_at timestamptz,
  must_change_password boolean NOT NULL DEFAULT false,
  failed_login_attempts integer NOT NULL DEFAULT 0 CHECK (failed_login_attempts >= 0),
  locked_until timestamptz,
  mfa_enabled boolean NOT NULL DEFAULT false,
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.auth_user_security ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.auth_user_security FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 2. Server-side expiring, revocable, rotatable sessions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.auth_session (
  session_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public.app_user(user_id) ON DELETE CASCADE,
  token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
  principal_type text NOT NULL CHECK (principal_type IN ('internal', 'customer')),
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz,
  revoked_reason text,
  rotated_from_session_id uuid REFERENCES public.auth_session(session_id),
  user_agent text,
  ip_prefix text,
  mfa_verified_at timestamptz,
  CHECK (expires_at > issued_at)
);

CREATE INDEX IF NOT EXISTS idx_auth_session_user_active
  ON public.auth_session (user_id, principal_type)
  WHERE revoked_at IS NULL;

ALTER TABLE public.auth_session ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.auth_session FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 3. Single-use expiring activation & password reset tokens (hashed only)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.auth_action_token (
  token_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public.app_user(user_id) ON DELETE CASCADE,
  purpose text NOT NULL CHECK (
    purpose IN ('STAFF_ACTIVATION', 'PASSWORD_RESET', 'CUSTOMER_ACTIVATION')
  ),
  token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
  issued_by uuid REFERENCES public.app_user(user_id),
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  consumed_at timestamptz,
  revoked_at timestamptz,
  force_password_change boolean NOT NULL DEFAULT false,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  CHECK (expires_at > issued_at)
);

CREATE INDEX IF NOT EXISTS idx_auth_action_token_user_purpose
  ON public.auth_action_token (user_id, purpose)
  WHERE consumed_at IS NULL AND revoked_at IS NULL;

ALTER TABLE public.auth_action_token ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.auth_action_token FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 4. Expiring OTP verification challenges (email & mobile ownership)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.auth_verification_challenge (
  challenge_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public.app_user(user_id) ON DELETE CASCADE,
  channel text NOT NULL CHECK (channel IN ('EMAIL', 'PHONE')),
  destination text NOT NULL,
  code_sha256 text NOT NULL CHECK (code_sha256 ~ '^[0-9a-f]{64}$'),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts integer NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 10),
  issued_at timestamptz NOT NULL DEFAULT now(),
  resend_after timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  verified_at timestamptz,
  consumed_at timestamptz,
  provider_mode text NOT NULL DEFAULT 'SANDBOX'
    CHECK (provider_mode IN ('LIVE', 'SANDBOX', 'TEST')),
  CHECK (expires_at > issued_at)
);

CREATE INDEX IF NOT EXISTS idx_auth_verification_user_channel
  ON public.auth_verification_challenge (user_id, channel, issued_at DESC);

ALTER TABLE public.auth_verification_challenge ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.auth_verification_challenge FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 5. TOTP MFA factors and single-use hashed recovery codes
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.auth_mfa_factor (
  factor_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public.app_user(user_id) ON DELETE CASCADE,
  factor_type text NOT NULL DEFAULT 'TOTP' CHECK (factor_type IN ('TOTP')),
  secret_protected text NOT NULL,
  label text,
  created_at timestamptz NOT NULL DEFAULT now(),
  verified_at timestamptz,
  last_used_step bigint,
  revoked_at timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_auth_mfa_factor_active_totp
  ON public.auth_mfa_factor (user_id, factor_type)
  WHERE revoked_at IS NULL;

ALTER TABLE public.auth_mfa_factor ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.auth_mfa_factor FROM PUBLIC, loomstack_app;

CREATE TABLE IF NOT EXISTS public.auth_mfa_recovery_code (
  recovery_code_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public.app_user(user_id) ON DELETE CASCADE,
  code_sha256 text NOT NULL CHECK (code_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  used_at timestamptz,
  UNIQUE (user_id, code_sha256)
);

ALTER TABLE public.auth_mfa_recovery_code ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.auth_mfa_recovery_code FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 6. Internal helper: append-only auth audit event
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_log_event(
  p_actor_user_id uuid,
  p_company_id uuid,
  p_action text,
  p_entity_type text,
  p_entity_id uuid,
  p_outcome text,
  p_reason text DEFAULT NULL,
  p_metadata jsonb DEFAULT '{}'::jsonb
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_event_id uuid;
BEGIN
  INSERT INTO public.audit_event (
    actor_user_id, company_id, action, entity_type, entity_id,
    outcome, reason, before_after
  )
  VALUES (
    p_actor_user_id, p_company_id, p_action, p_entity_type, p_entity_id,
    p_outcome, p_reason, coalesce(p_metadata, '{}'::jsonb)
  )
  RETURNING audit_event_id INTO v_event_id;
  RETURN v_event_id;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_log_event(
  uuid, uuid, text, text, uuid, text, text, jsonb
) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- 7. Single-identity pre-auth lookup (NO enumeration, NO broad table access)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_lookup_identity(p_email text)
RETURNS TABLE (
  user_id uuid,
  email text,
  full_name text,
  phone_e164 text,
  password_hash text,
  status text,
  email_verified_at timestamptz,
  phone_verified_at timestamptz,
  must_change_password boolean,
  failed_login_attempts integer,
  locked_until timestamptz,
  mfa_enabled boolean
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_email text := lower(btrim(coalesce(p_email, '')));
BEGIN
  IF v_email = '' OR position('@' in v_email) <= 1 OR length(v_email) > 254 THEN
    RETURN;
  END IF;

  RETURN QUERY
  SELECT
    u.user_id,
    u.email::text,
    u.full_name::text,
    u.phone_e164::text,
    u.password_hash,
    u.status::text,
    u.email_verified_at,
    u.phone_verified_at,
    coalesce(s.must_change_password, false),
    coalesce(s.failed_login_attempts, 0),
    s.locked_until,
    coalesce(s.mfa_enabled, false)
  FROM public.app_user u
  LEFT JOIN public.auth_user_security s ON s.user_id = u.user_id
  WHERE lower(u.email::text) = v_email
  LIMIT 1;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_lookup_identity(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_lookup_identity(text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 8. Record login result with lockout tracking & audit event
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_record_login_result(
  p_user_id uuid,
  p_succeeded boolean,
  p_ip_prefix text DEFAULT NULL,
  p_principal_type text DEFAULT 'internal'
)
RETURNS TABLE (
  failed_login_attempts integer,
  locked_until timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_attempts integer := 0;
  v_locked timestamptz := NULL;
BEGIN
  IF p_user_id IS NULL THEN
    RETURN;
  END IF;

  IF p_succeeded THEN
    INSERT INTO public.auth_user_security (user_id, failed_login_attempts, locked_until, updated_at)
    VALUES (p_user_id, 0, NULL, now())
    ON CONFLICT (user_id) DO UPDATE
      SET failed_login_attempts = 0,
          locked_until = NULL,
          updated_at = now();

    UPDATE public.app_user
    SET last_login_at = now(), updated_at = now()
    WHERE user_id = p_user_id;

    PERFORM public.loomstack_auth_log_event(
      p_user_id, NULL, 'AUTH_LOGIN_SUCCESS', 'app_user', p_user_id, 'SUCCESS', NULL,
      jsonb_build_object('principal_type', p_principal_type, 'ip_prefix', p_ip_prefix)
    );
    RETURN QUERY SELECT 0, NULL::timestamptz;
  ELSE
    INSERT INTO public.auth_user_security (user_id, failed_login_attempts, updated_at)
    VALUES (p_user_id, 1, now())
    ON CONFLICT (user_id) DO UPDATE
      SET failed_login_attempts = public.auth_user_security.failed_login_attempts + 1,
          locked_until = CASE
            WHEN public.auth_user_security.failed_login_attempts + 1 >= 5
              THEN now() + interval '15 minutes'
            ELSE public.auth_user_security.locked_until
          END,
          updated_at = now()
    RETURNING
      public.auth_user_security.failed_login_attempts,
      public.auth_user_security.locked_until
    INTO v_attempts, v_locked;

    PERFORM public.loomstack_auth_log_event(
      p_user_id, NULL, 'AUTH_LOGIN_FAILURE', 'app_user', p_user_id, 'DENIED',
      CASE WHEN v_locked IS NOT NULL THEN 'ACCOUNT_TEMP_LOCKED' ELSE 'INVALID_PASSWORD' END,
      jsonb_build_object('principal_type', p_principal_type, 'ip_prefix', p_ip_prefix, 'attempts', v_attempts)
    );
    RETURN QUERY SELECT v_attempts, v_locked;
  END IF;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_record_login_result(uuid, boolean, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_record_login_result(uuid, boolean, text, text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 9. Active user state without password_hash (for tenant_context & /auth/me)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_get_user_state(p_user_id uuid)
RETURNS TABLE (
  user_id uuid,
  email text,
  full_name text,
  phone_e164 text,
  status text,
  email_verified_at timestamptz,
  phone_verified_at timestamptz,
  must_change_password boolean,
  mfa_enabled boolean
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT
    u.user_id,
    u.email::text,
    u.full_name::text,
    u.phone_e164::text,
    u.status::text,
    u.email_verified_at,
    u.phone_verified_at,
    coalesce(s.must_change_password, false),
    coalesce(s.mfa_enabled, false)
  FROM public.app_user u
  LEFT JOIN public.auth_user_security s ON s.user_id = u.user_id
  WHERE u.user_id = p_user_id
  LIMIT 1;
$f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_get_user_state(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_get_user_state(uuid) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 10. Authorized internal companies & customer memberships for authenticated user
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_list_internal_companies(p_user_id uuid)
RETURNS TABLE (
  company_id uuid,
  company_code text,
  display_name text,
  tenant_id uuid,
  role_codes text[]
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT
    c.company_id,
    c.company_code::text,
    c.display_name::text,
    c.tenant_id,
    coalesce(
      (
        SELECT array_agg(DISTINCT r.role_code::text ORDER BY r.role_code::text)
        FROM public.user_role ur
        JOIN public.role r ON r.role_id = ur.role_id
        WHERE ur.user_id = u.user_id
          AND (ur.company_id IS NULL OR ur.company_id = c.company_id)
          AND ur.revoked_at IS NULL
      ),
      ARRAY[]::text[]
    ) AS role_codes
  FROM public.app_user u
  JOIN public.user_company_access uca
    ON uca.user_id = u.user_id
   AND uca.access_status = 'ACTIVE'
   AND uca.revoked_at IS NULL
  JOIN public.company c
    ON c.company_id = uca.company_id
   AND c.status = 'ACTIVE'
  JOIN public.tenant_user_access tua
    ON tua.tenant_id = c.tenant_id
   AND tua.user_id = u.user_id
   AND tua.access_status = 'ACTIVE'
  WHERE u.user_id = p_user_id
    AND u.status = 'ACTIVE'
  ORDER BY c.display_name;
$f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_list_internal_companies(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_list_internal_companies(uuid) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_list_customer_accounts(p_user_id uuid)
RETURNS TABLE (
  membership_id uuid,
  customer_account_id uuid,
  company_id uuid,
  company_code text,
  display_name text,
  portal_status text,
  account_status text,
  onboarding_status text,
  mfa_required boolean,
  mfa_verified_at timestamptz
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT
    m.membership_id,
    m.customer_account_id,
    a.company_id,
    c.company_code::text,
    c.display_name::text,
    a.portal_status::text,
    a.account_status::text,
    m.onboarding_status::text,
    m.mfa_required,
    m.mfa_verified_at
  FROM public.app_user u
  JOIN public.customer_portal_membership m
    ON m.user_id = u.user_id
   AND m.status = 'ACTIVE'
   AND m.revoked_at IS NULL
  JOIN public.customer_company_account a
    ON a.customer_account_id = m.customer_account_id
   AND a.portal_status = 'ACTIVE'
   AND a.account_status = 'ACTIVE'
  JOIN public.company c
    ON c.company_id = a.company_id
   AND c.status = 'ACTIVE'
  WHERE u.user_id = p_user_id
    AND u.status = 'ACTIVE'
  ORDER BY c.display_name, a.customer_account_id;
$f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_list_customer_accounts(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_list_customer_accounts(uuid) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 11. Server-side session lifecycle (create, validate, rotate, revoke)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_create_session(
  p_user_id uuid,
  p_token_sha256 text,
  p_principal_type text,
  p_ttl_seconds integer DEFAULT 28800,
  p_user_agent text DEFAULT NULL,
  p_ip_prefix text DEFAULT NULL,
  p_mfa_verified_at timestamptz DEFAULT NULL,
  p_rotated_from uuid DEFAULT NULL
)
RETURNS TABLE (
  session_id uuid,
  expires_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_sid uuid;
  v_exp timestamptz;
BEGIN
  IF p_principal_type NOT IN ('internal', 'customer') THEN
    RAISE EXCEPTION 'Invalid principal type';
  END IF;
  IF p_ttl_seconds < 300 OR p_ttl_seconds > 604800 THEN
    RAISE EXCEPTION 'Session TTL out of allowed bounds';
  END IF;

  PERFORM 1 FROM public.app_user WHERE user_id = p_user_id AND status = 'ACTIVE';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'User account is not active';
  END IF;

  v_exp := now() + make_interval(secs => p_ttl_seconds);
  INSERT INTO public.auth_session (
    user_id, token_sha256, principal_type, expires_at,
    rotated_from_session_id, user_agent, ip_prefix, mfa_verified_at
  )
  VALUES (
    p_user_id, lower(btrim(p_token_sha256)), p_principal_type, v_exp,
    p_rotated_from, left(p_user_agent, 250), left(p_ip_prefix, 64), p_mfa_verified_at
  )
  RETURNING public.auth_session.session_id INTO v_sid;

  RETURN QUERY SELECT v_sid, v_exp;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_create_session(
  uuid, text, text, integer, text, text, timestamptz, uuid
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_create_session(
  uuid, text, text, integer, text, text, timestamptz, uuid
) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_validate_session(
  p_token_sha256 text,
  p_principal_type text
)
RETURNS TABLE (
  session_id uuid,
  user_id uuid,
  principal_type text,
  expires_at timestamptz,
  mfa_verified_at timestamptz,
  must_change_password boolean
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_row record;
BEGIN
  SELECT
    s.session_id, s.user_id, s.principal_type, s.expires_at,
    s.mfa_verified_at, coalesce(sec.must_change_password, false) AS must_change_password
  INTO v_row
  FROM public.auth_session s
  JOIN public.app_user u ON u.user_id = s.user_id
  LEFT JOIN public.auth_user_security sec ON sec.user_id = s.user_id
  WHERE s.token_sha256 = lower(btrim(coalesce(p_token_sha256, '')))
    AND s.principal_type = p_principal_type
    AND s.revoked_at IS NULL
    AND s.expires_at > now()
    AND u.status = 'ACTIVE'
  LIMIT 1;

  IF NOT FOUND THEN
    RETURN;
  END IF;

  UPDATE public.auth_session
  SET last_seen_at = now()
  WHERE public.auth_session.session_id = v_row.session_id;

  RETURN QUERY SELECT
    v_row.session_id, v_row.user_id, v_row.principal_type,
    v_row.expires_at, v_row.mfa_verified_at, v_row.must_change_password;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_validate_session(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_validate_session(text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_revoke_session(
  p_token_sha256 text,
  p_reason text DEFAULT 'LOGOUT'
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_user_id uuid;
  v_sid uuid;
BEGIN
  UPDATE public.auth_session
  SET revoked_at = now(), revoked_reason = left(coalesce(p_reason, 'LOGOUT'), 64)
  WHERE token_sha256 = lower(btrim(coalesce(p_token_sha256, '')))
    AND revoked_at IS NULL
  RETURNING user_id, session_id INTO v_user_id, v_sid;

  IF NOT FOUND THEN
    RETURN false;
  END IF;

  PERFORM public.loomstack_auth_log_event(
    v_user_id, NULL, 'AUTH_SESSION_REVOKED', 'auth_session', v_sid, 'SUCCESS', p_reason
  );
  RETURN true;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_revoke_session(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_revoke_session(text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_revoke_user_sessions(
  p_user_id uuid,
  p_reason text DEFAULT 'PASSWORD_RESET',
  p_except_session_id uuid DEFAULT NULL
)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_count integer := 0;
BEGIN
  UPDATE public.auth_session
  SET revoked_at = now(), revoked_reason = left(coalesce(p_reason, 'REVOKED'), 64)
  WHERE user_id = p_user_id
    AND revoked_at IS NULL
    AND (p_except_session_id IS NULL OR session_id <> p_except_session_id);
  GET DIAGNOSTICS v_count = ROW_COUNT;

  IF v_count > 0 THEN
    PERFORM public.loomstack_auth_log_event(
      p_user_id, NULL, 'AUTH_ALL_SESSIONS_REVOKED', 'app_user', p_user_id, 'SUCCESS',
      p_reason, jsonb_build_object('revoked_count', v_count)
    );
  END IF;
  RETURN v_count;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_revoke_user_sessions(uuid, text, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_revoke_user_sessions(uuid, text, uuid) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 12. Owner check helper, action tokens (activation / password reset), password set
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_is_owner(
  p_user_id uuid,
  p_company_id uuid DEFAULT NULL
)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT EXISTS (
    SELECT 1
    FROM public.user_role ur
    JOIN public.role r ON r.role_id = ur.role_id
    JOIN public.app_user u ON u.user_id = ur.user_id
    WHERE ur.user_id = p_user_id
      AND u.status = 'ACTIVE'
      AND ur.revoked_at IS NULL
      AND r.role_code = 'SUPER_ADMIN'
      AND (p_company_id IS NULL OR ur.company_id IS NULL OR ur.company_id = p_company_id)
  );
$f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_is_owner(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_is_owner(uuid, uuid) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_issue_action_token(
  p_user_id uuid,
  p_purpose text,
  p_token_sha256 text,
  p_expires_seconds integer,
  p_issued_by uuid DEFAULT NULL,
  p_force_password_change boolean DEFAULT false,
  p_metadata jsonb DEFAULT '{}'::jsonb
)
RETURNS TABLE (
  token_id uuid,
  expires_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_tid uuid;
  v_exp timestamptz;
BEGIN
  IF p_purpose NOT IN ('STAFF_ACTIVATION', 'PASSWORD_RESET', 'CUSTOMER_ACTIVATION') THEN
    RAISE EXCEPTION 'Invalid action token purpose';
  END IF;
  IF p_expires_seconds < 300 OR p_expires_seconds > 604800 THEN
    RAISE EXCEPTION 'Token TTL out of allowed bounds';
  END IF;

  PERFORM 1 FROM public.app_user
  WHERE user_id = p_user_id AND status IN ('ACTIVE', 'INVITED');
  IF NOT FOUND THEN
    RAISE EXCEPTION 'User account is not eligible for this token';
  END IF;

  -- Revoke previous active tokens for the same user & purpose.
  UPDATE public.auth_action_token
  SET revoked_at = now()
  WHERE user_id = p_user_id
    AND purpose = p_purpose
    AND consumed_at IS NULL
    AND revoked_at IS NULL;

  v_exp := now() + make_interval(secs => p_expires_seconds);
  INSERT INTO public.auth_action_token (
    user_id, purpose, token_sha256, issued_by, expires_at,
    force_password_change, metadata
  )
  VALUES (
    p_user_id, p_purpose, lower(btrim(p_token_sha256)), p_issued_by, v_exp,
    p_force_password_change, coalesce(p_metadata, '{}'::jsonb)
  )
  RETURNING public.auth_action_token.token_id INTO v_tid;

  PERFORM public.loomstack_auth_log_event(
    coalesce(p_issued_by, p_user_id), NULL,
    'AUTH_TOKEN_ISSUED', 'auth_action_token', v_tid, 'SUCCESS', p_purpose,
    jsonb_build_object('target_user_id', p_user_id, 'expires_at', v_exp)
  );
  RETURN QUERY SELECT v_tid, v_exp;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_issue_action_token(
  uuid, text, text, integer, uuid, boolean, jsonb
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_issue_action_token(
  uuid, text, text, integer, uuid, boolean, jsonb
) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_consume_action_token(
  p_token_sha256 text,
  p_purpose text,
  p_new_password_hash text
)
RETURNS TABLE (
  user_id uuid,
  email text,
  must_change_password boolean
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_tok public.auth_action_token%ROWTYPE;
  v_email text;
  v_status text;
BEGIN
  IF coalesce(btrim(p_new_password_hash), '') = '' THEN
    RAISE EXCEPTION 'Password hash is required';
  END IF;

  SELECT * INTO v_tok
  FROM public.auth_action_token t
  WHERE t.token_sha256 = lower(btrim(coalesce(p_token_sha256, '')))
    AND t.purpose = p_purpose
  FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'Invalid token';
  END IF;
  IF v_tok.consumed_at IS NOT NULL OR v_tok.revoked_at IS NOT NULL THEN
    RAISE EXCEPTION 'Token already used or revoked';
  END IF;
  IF v_tok.expires_at <= now() THEN
    RAISE EXCEPTION 'Token expired';
  END IF;

  SELECT u.email::text, u.status::text INTO v_email, v_status
  FROM public.app_user u
  WHERE u.user_id = v_tok.user_id
  FOR UPDATE;

  IF v_status NOT IN ('ACTIVE', 'INVITED') THEN
    RAISE EXCEPTION 'User account is disabled or suspended';
  END IF;

  UPDATE public.app_user
  SET password_hash = p_new_password_hash,
      status = CASE WHEN status = 'INVITED' THEN 'ACTIVE' ELSE status END,
      updated_at = now()
  WHERE public.app_user.user_id = v_tok.user_id;

  INSERT INTO public.auth_user_security (
    user_id, password_changed_at, must_change_password,
    failed_login_attempts, locked_until, updated_at
  )
  VALUES (
    v_tok.user_id, now(), v_tok.force_password_change, 0, NULL, now()
  )
  ON CONFLICT (user_id) DO UPDATE
    SET password_changed_at = now(),
        must_change_password = v_tok.force_password_change,
        failed_login_attempts = 0,
        locked_until = NULL,
        updated_at = now();

  UPDATE public.auth_action_token
  SET consumed_at = now()
  WHERE token_id = v_tok.token_id;

  PERFORM public.loomstack_auth_revoke_user_sessions(
    v_tok.user_id,
    CASE WHEN p_purpose = 'PASSWORD_RESET' THEN 'PASSWORD_RESET' ELSE 'ACCOUNT_ACTIVATION' END,
    NULL
  );

  PERFORM public.loomstack_auth_log_event(
    v_tok.user_id, NULL, 'AUTH_TOKEN_CONSUMED', 'auth_action_token', v_tok.token_id,
    'SUCCESS', p_purpose
  );

  RETURN QUERY SELECT v_tok.user_id, v_email, v_tok.force_password_change;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_consume_action_token(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_consume_action_token(text, text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_set_password(
  p_user_id uuid,
  p_new_password_hash text,
  p_clear_must_change boolean DEFAULT true,
  p_revoke_sessions boolean DEFAULT true,
  p_except_session_id uuid DEFAULT NULL,
  p_actor_user_id uuid DEFAULT NULL
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
BEGIN
  IF coalesce(btrim(p_new_password_hash), '') = '' THEN
    RAISE EXCEPTION 'Password hash is required';
  END IF;

  UPDATE public.app_user
  SET password_hash = p_new_password_hash,
      updated_at = now()
  WHERE user_id = p_user_id
    AND status = 'ACTIVE';
  IF NOT FOUND THEN
    RETURN false;
  END IF;

  INSERT INTO public.auth_user_security (
    user_id, password_changed_at, must_change_password,
    failed_login_attempts, locked_until, updated_at
  )
  VALUES (p_user_id, now(), NOT p_clear_must_change, 0, NULL, now())
  ON CONFLICT (user_id) DO UPDATE
    SET password_changed_at = now(),
        must_change_password = CASE WHEN p_clear_must_change THEN false ELSE true END,
        failed_login_attempts = 0,
        locked_until = NULL,
        updated_at = now();

  IF p_revoke_sessions THEN
    PERFORM public.loomstack_auth_revoke_user_sessions(
      p_user_id, 'PASSWORD_CHANGED', p_except_session_id
    );
  END IF;

  PERFORM public.loomstack_auth_log_event(
    coalesce(p_actor_user_id, p_user_id), NULL, 'AUTH_PASSWORD_CHANGED', 'app_user', p_user_id, 'SUCCESS'
  );
  RETURN true;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_set_password(
  uuid, text, boolean, boolean, uuid, uuid
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_set_password(
  uuid, text, boolean, boolean, uuid, uuid
) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 13. Customer self-registration & self phone update (pre-membership)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_register_customer(
  p_full_name text,
  p_email text,
  p_phone text,
  p_password_hash text
)
RETURNS TABLE (
  user_id uuid,
  email text,
  full_name text,
  phone_e164 text,
  status text
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_email text := lower(btrim(coalesce(p_email, '')));
  v_phone text := nullif(btrim(coalesce(p_phone, '')), '');
  v_name text := btrim(coalesce(p_full_name, ''));
  v_uid uuid;
BEGIN
  IF v_name = '' OR v_email = '' OR position('@' in v_email) <= 1 THEN
    RAISE EXCEPTION 'Valid full name and email are required';
  END IF;
  IF coalesce(btrim(p_password_hash), '') = '' THEN
    RAISE EXCEPTION 'Password hash is required';
  END IF;
  IF EXISTS (SELECT 1 FROM public.app_user u WHERE lower(u.email::text) = v_email) THEN
    RAISE EXCEPTION 'An account with this email already exists'
      USING ERRCODE = '23505';
  END IF;

  INSERT INTO public.app_user (
    full_name, email, phone_e164, password_hash, status
  )
  VALUES (
    v_name, v_email, v_phone, p_password_hash, 'ACTIVE'
  )
  RETURNING public.app_user.user_id INTO v_uid;

  INSERT INTO public.auth_user_security (user_id, password_changed_at, updated_at)
  VALUES (v_uid, now(), now());

  PERFORM public.loomstack_auth_log_event(
    v_uid, NULL, 'AUTH_CUSTOMER_REGISTERED', 'app_user', v_uid, 'SUCCESS'
  );

  RETURN QUERY SELECT v_uid, v_email, v_name, v_phone, 'ACTIVE'::text;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_register_customer(text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_register_customer(text, text, text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_update_own_phone(
  p_user_id uuid,
  p_phone text
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_clean text := btrim(coalesce(p_phone, ''));
  v_old text;
BEGIN
  IF v_clean = '' THEN
    RAISE EXCEPTION 'Valid mobile number is required';
  END IF;
  SELECT phone_e164::text INTO v_old FROM public.app_user WHERE user_id = p_user_id AND status = 'ACTIVE';
  IF NOT FOUND THEN
    RETURN false;
  END IF;
  IF v_old IS DISTINCT FROM v_clean THEN
    UPDATE public.app_user
    SET phone_e164 = v_clean,
        phone_verified_at = NULL,
        updated_at = now()
    WHERE user_id = p_user_id;
  END IF;
  RETURN true;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_update_own_phone(uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_update_own_phone(uuid, text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 14. Verification OTP challenges (email & mobile ownership, replay-safe)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_create_verification_challenge(
  p_user_id uuid,
  p_channel text,
  p_destination text,
  p_code_sha256 text,
  p_ttl_seconds integer DEFAULT 600,
  p_resend_cooldown_seconds integer DEFAULT 60,
  p_max_attempts integer DEFAULT 5,
  p_provider_mode text DEFAULT 'SANDBOX'
)
RETURNS TABLE (
  challenge_id uuid,
  expires_at timestamptz,
  resend_after timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_recent_resend timestamptz;
  v_cid uuid;
  v_exp timestamptz;
  v_resend timestamptz;
BEGIN
  IF p_channel NOT IN ('EMAIL', 'PHONE') THEN
    RAISE EXCEPTION 'Invalid verification channel';
  END IF;
  IF p_provider_mode NOT IN ('LIVE', 'SANDBOX', 'TEST') THEN
    RAISE EXCEPTION 'Invalid provider mode';
  END IF;

  SELECT c.resend_after INTO v_recent_resend
  FROM public.auth_verification_challenge c
  WHERE c.user_id = p_user_id
    AND c.channel = p_channel
    AND c.consumed_at IS NULL
    AND c.resend_after > now()
  ORDER BY c.issued_at DESC
  LIMIT 1;

  IF v_recent_resend IS NOT NULL THEN
    RAISE EXCEPTION 'Verification cooldown active; please wait before requesting a new code.'
      USING ERRCODE = 'P0001';
  END IF;

  -- Invalidate prior unconsumed challenges for this user & channel.
  UPDATE public.auth_verification_challenge
  SET consumed_at = now()
  WHERE user_id = p_user_id
    AND channel = p_channel
    AND consumed_at IS NULL;

  v_exp := now() + make_interval(secs => p_ttl_seconds);
  v_resend := now() + make_interval(secs => p_resend_cooldown_seconds);
  INSERT INTO public.auth_verification_challenge (
    user_id, channel, destination, code_sha256, max_attempts,
    resend_after, expires_at, provider_mode
  )
  VALUES (
    p_user_id, p_channel, btrim(p_destination), lower(btrim(p_code_sha256)),
    p_max_attempts, v_resend, v_exp, p_provider_mode
  )
  RETURNING public.auth_verification_challenge.challenge_id INTO v_cid;

  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_VERIFICATION_ISSUED', 'auth_verification_challenge', v_cid,
    'SUCCESS', p_channel, jsonb_build_object('provider_mode', p_provider_mode)
  );

  RETURN QUERY SELECT v_cid, v_exp, v_resend;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_create_verification_challenge(
  uuid, text, text, text, integer, integer, integer, text
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_create_verification_challenge(
  uuid, text, text, text, integer, integer, integer, text
) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_verify_challenge(
  p_challenge_id uuid,
  p_user_id uuid,
  p_code_sha256 text
)
RETURNS TABLE (
  verified boolean,
  channel text,
  destination text,
  attempts_remaining integer,
  reason text
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_ch public.auth_verification_challenge%ROWTYPE;
BEGIN
  SELECT * INTO v_ch
  FROM public.auth_verification_challenge c
  WHERE c.challenge_id = p_challenge_id
    AND c.user_id = p_user_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN QUERY SELECT false, NULL::text, NULL::text, 0, 'NOT_FOUND';
    RETURN;
  END IF;
  IF v_ch.consumed_at IS NOT NULL OR v_ch.verified_at IS NOT NULL THEN
    RETURN QUERY SELECT false, v_ch.channel, v_ch.destination, 0, 'ALREADY_USED';
    RETURN;
  END IF;
  IF v_ch.expires_at <= now() THEN
    UPDATE public.auth_verification_challenge SET consumed_at = now() WHERE challenge_id = v_ch.challenge_id;
    RETURN QUERY SELECT false, v_ch.channel, v_ch.destination, 0, 'EXPIRED';
    RETURN;
  END IF;
  IF v_ch.attempts >= v_ch.max_attempts THEN
    UPDATE public.auth_verification_challenge SET consumed_at = now() WHERE challenge_id = v_ch.challenge_id;
    RETURN QUERY SELECT false, v_ch.channel, v_ch.destination, 0, 'TOO_MANY_ATTEMPTS';
    RETURN;
  END IF;

  IF v_ch.code_sha256 <> lower(btrim(coalesce(p_code_sha256, ''))) THEN
    UPDATE public.auth_verification_challenge
    SET attempts = attempts + 1,
        consumed_at = CASE WHEN attempts + 1 >= max_attempts THEN now() ELSE NULL END
    WHERE challenge_id = v_ch.challenge_id;

    PERFORM public.loomstack_auth_log_event(
      p_user_id, NULL, 'AUTH_VERIFICATION_FAILED', 'auth_verification_challenge', v_ch.challenge_id,
      'DENIED', v_ch.channel
    );
    RETURN QUERY SELECT false, v_ch.channel, v_ch.destination,
      GREATEST(v_ch.max_attempts - (v_ch.attempts + 1), 0), 'INVALID_CODE';
    RETURN;
  END IF;

  UPDATE public.auth_verification_challenge
  SET verified_at = now(), consumed_at = now()
  WHERE challenge_id = v_ch.challenge_id;

  IF v_ch.channel = 'EMAIL' THEN
    UPDATE public.app_user
    SET email_verified_at = now(), updated_at = now()
    WHERE user_id = p_user_id AND lower(email::text) = lower(btrim(v_ch.destination));
  ELSE
    UPDATE public.app_user
    SET phone_verified_at = now(), phone_e164 = v_ch.destination, updated_at = now()
    WHERE user_id = p_user_id;
  END IF;

  -- Advance any linked customer portal memberships waiting on verification.
  UPDATE public.customer_portal_membership m
  SET onboarding_status = CASE
    WHEN m.mfa_required AND m.mfa_verified_at IS NULL THEN 'PENDING_MFA'
    ELSE 'COMPLETE'
  END,
      onboarding_completed_at = CASE
        WHEN NOT (m.mfa_required AND m.mfa_verified_at IS NULL) THEN now()
        ELSE NULL
      END
  FROM public.app_user u
  WHERE m.user_id = p_user_id
    AND u.user_id = p_user_id
    AND u.email_verified_at IS NOT NULL
    AND u.phone_verified_at IS NOT NULL
    AND m.onboarding_status IN ('PENDING_CONTACT_VERIFICATION', 'PENDING_VERIFICATION');

  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_VERIFICATION_SUCCESS', 'auth_verification_challenge', v_ch.challenge_id,
    'SUCCESS', v_ch.channel
  );

  RETURN QUERY SELECT true, v_ch.channel, v_ch.destination,
    GREATEST(v_ch.max_attempts - v_ch.attempts, 0), 'VERIFIED';
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_verify_challenge(uuid, uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_verify_challenge(uuid, uuid, text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 15. TOTP MFA enrollment, confirmation, verification, and recovery codes
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_enroll_mfa(
  p_user_id uuid,
  p_secret_protected text,
  p_label text DEFAULT 'LoomStack Authenticator'
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_fid uuid;
BEGIN
  UPDATE public.auth_mfa_factor
  SET revoked_at = now()
  WHERE user_id = p_user_id AND factor_type = 'TOTP' AND revoked_at IS NULL;

  INSERT INTO public.auth_mfa_factor (user_id, factor_type, secret_protected, label)
  VALUES (p_user_id, 'TOTP', p_secret_protected, left(coalesce(p_label, 'LoomStack Authenticator'), 120))
  RETURNING factor_id INTO v_fid;

  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_MFA_ENROLL_STARTED', 'auth_mfa_factor', v_fid, 'SUCCESS'
  );
  RETURN v_fid;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_enroll_mfa(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_enroll_mfa(uuid, text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_get_mfa_factor(p_user_id uuid)
RETURNS TABLE (
  factor_id uuid,
  factor_type text,
  secret_protected text,
  verified_at timestamptz,
  last_used_step bigint
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT f.factor_id, f.factor_type, f.secret_protected, f.verified_at, f.last_used_step
  FROM public.auth_mfa_factor f
  WHERE f.user_id = p_user_id AND f.factor_type = 'TOTP' AND f.revoked_at IS NULL
  LIMIT 1;
$f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_get_mfa_factor(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_get_mfa_factor(uuid) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_mark_mfa_verified(
  p_user_id uuid,
  p_factor_id uuid,
  p_time_step bigint,
  p_customer_account_id uuid DEFAULT NULL
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_last bigint;
BEGIN
  SELECT last_used_step INTO v_last
  FROM public.auth_mfa_factor
  WHERE factor_id = p_factor_id AND user_id = p_user_id AND revoked_at IS NULL
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN false;
  END IF;
  -- Replay protection: reject reuse of same or older TOTP step.
  IF v_last IS NOT NULL AND p_time_step <= v_last THEN
    RETURN false;
  END IF;

  UPDATE public.auth_mfa_factor
  SET verified_at = coalesce(verified_at, now()),
      last_used_step = p_time_step
  WHERE factor_id = p_factor_id;

  INSERT INTO public.auth_user_security (user_id, mfa_enabled, updated_at)
  VALUES (p_user_id, true, now())
  ON CONFLICT (user_id) DO UPDATE
    SET mfa_enabled = true, updated_at = now();

  IF p_customer_account_id IS NOT NULL THEN
    UPDATE public.customer_portal_membership m
    SET mfa_verified_at = now(),
        onboarding_status = 'COMPLETE',
        onboarding_completed_at = now()
    FROM public.app_user u
    WHERE m.user_id = p_user_id
      AND m.customer_account_id = p_customer_account_id
      AND m.status = 'ACTIVE'
      AND m.revoked_at IS NULL
      AND u.user_id = p_user_id
      AND u.email_verified_at IS NOT NULL
      AND u.phone_verified_at IS NOT NULL;
  END IF;

  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_MFA_VERIFIED', 'auth_mfa_factor', p_factor_id, 'SUCCESS'
  );
  RETURN true;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_mark_mfa_verified(uuid, uuid, bigint, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_mark_mfa_verified(uuid, uuid, bigint, uuid) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_replace_recovery_codes(
  p_user_id uuid,
  p_code_hashes text[]
)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_h text;
  v_cnt integer := 0;
BEGIN
  DELETE FROM public.auth_mfa_recovery_code WHERE user_id = p_user_id;
  FOREACH v_h IN ARRAY p_code_hashes LOOP
    INSERT INTO public.auth_mfa_recovery_code (user_id, code_sha256)
    VALUES (p_user_id, lower(btrim(v_h)))
    ON CONFLICT DO NOTHING;
    v_cnt := v_cnt + 1;
  END LOOP;
  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_MFA_RECOVERY_CODES_ROTATED', 'app_user', p_user_id, 'SUCCESS',
    NULL, jsonb_build_object('count', v_cnt)
  );
  RETURN v_cnt;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_replace_recovery_codes(uuid, text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_replace_recovery_codes(uuid, text[]) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_consume_recovery_code(
  p_user_id uuid,
  p_code_sha256 text
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_id uuid;
BEGIN
  UPDATE public.auth_mfa_recovery_code
  SET used_at = now()
  WHERE user_id = p_user_id
    AND code_sha256 = lower(btrim(coalesce(p_code_sha256, '')))
    AND used_at IS NULL
  RETURNING recovery_code_id INTO v_id;

  IF NOT FOUND THEN
    RETURN false;
  END IF;
  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_MFA_RECOVERY_CODE_USED', 'auth_mfa_recovery_code', v_id, 'SUCCESS'
  );
  RETURN true;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_consume_recovery_code(uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_consume_recovery_code(uuid, text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 16. Customer onboarding read & contact update (without direct app_user grant)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_get_customer_onboarding_row(
  p_user_id uuid,
  p_customer_account_id uuid
)
RETURNS TABLE (
  membership_id uuid,
  customer_account_id uuid,
  onboarding_status text,
  onboarding_completed_at timestamptz,
  mfa_required boolean,
  mfa_verified_at timestamptz,
  login_email text,
  email_verified_at timestamptz,
  phone_verified_at timestamptz,
  primary_email text,
  primary_phone text
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT
    m.membership_id,
    m.customer_account_id,
    m.onboarding_status::text,
    m.onboarding_completed_at,
    m.mfa_required,
    m.mfa_verified_at,
    u.email::text AS login_email,
    u.email_verified_at,
    u.phone_verified_at,
    contact.email::text AS primary_email,
    contact.phone::text AS primary_phone
  FROM public.customer_portal_membership m
  JOIN public.app_user u ON u.user_id = m.user_id
  LEFT JOIN LATERAL (
    SELECT c.email, c.phone
    FROM public.customer_contact c
    WHERE c.customer_account_id = m.customer_account_id
      AND c.is_primary = TRUE
    ORDER BY c.contact_id
    LIMIT 1
  ) contact ON TRUE
  WHERE m.user_id = p_user_id
    AND m.customer_account_id = p_customer_account_id
    AND m.status = 'ACTIVE'
    AND m.revoked_at IS NULL
  LIMIT 1;
$f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_get_customer_onboarding_row(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_get_customer_onboarding_row(uuid, uuid) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_auth_update_customer_onboarding_status(
  p_user_id uuid,
  p_customer_account_id uuid,
  p_onboarding_status text
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
BEGIN
  IF p_onboarding_status NOT IN (
    'PENDING_CONTACT_VERIFICATION', 'PENDING_VERIFICATION', 'PENDING_MFA', 'COMPLETE'
  ) THEN
    RAISE EXCEPTION 'Invalid onboarding status';
  END IF;
  IF public.loomstack_context_is_valid() IS DISTINCT FROM true
     OR current_setting('loomstack.principal_type', true) IS DISTINCT FROM 'customer' THEN
    RAISE EXCEPTION 'Valid signed customer context required';
  END IF;
  IF p_user_id IS DISTINCT FROM nullif(current_setting('loomstack.user_id', true), '')::uuid THEN
    RAISE EXCEPTION 'Cannot update onboarding state for another user';
  END IF;

  UPDATE public.customer_portal_membership
  SET onboarding_status = p_onboarding_status,
      onboarding_completed_at = CASE WHEN p_onboarding_status = 'COMPLETE' THEN now() ELSE NULL END
  WHERE user_id = p_user_id
    AND customer_account_id = p_customer_account_id
    AND status = 'ACTIVE'
    AND revoked_at IS NULL;
  RETURN FOUND;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_update_customer_onboarding_status(uuid, uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_update_customer_onboarding_status(uuid, uuid, text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 17. Replace claim_customer_portal_invitation to allow pre-membership
--     signed customer_onboarding context AND enforce verified contact ownership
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
  user_email text;
  user_phone text;
  user_email_ver timestamptz;
  user_phone_ver timestamptz;
  next_status text;
  clean_email text;
  clean_phone text;
  phone_digits text;
  ctx_ok boolean := false;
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

  IF current_setting('loomstack.principal_type', true) = 'customer_onboarding' THEN
    ctx_ok := public.loomstack_onboarding_context_is_valid() IS TRUE;
  ELSIF current_setting('loomstack.principal_type', true) = 'customer' THEN
    ctx_ok := public.loomstack_context_is_valid() IS TRUE;
  END IF;

  IF NOT ctx_ok THEN
    RAISE EXCEPTION 'Valid signed customer context required to claim invitation';
  END IF;
  IF p_user_id IS NULL THEN
    RAISE EXCEPTION 'Authenticated user is required to claim invitation';
  END IF;
  IF p_user_id IS DISTINCT FROM nullif(current_setting('loomstack.user_id', true), '')::uuid THEN
    RAISE EXCEPTION 'Cannot claim invitation on behalf of another user';
  END IF;

  SELECT lower(u.email::text), u.phone_e164::text, u.email_verified_at, u.phone_verified_at
  INTO STRICT user_email, user_phone, user_email_ver, user_phone_ver
  FROM public.app_user u
  WHERE u.user_id = p_user_id AND u.status = 'ACTIVE';

  -- Enforce verified contact ownership before binding account.
  IF user_email_ver IS NULL OR user_phone_ver IS NULL THEN
    RAISE EXCEPTION 'Both email and mobile number must be verified before claiming an invitation';
  END IF;
  IF user_email <> clean_email THEN
    RAISE EXCEPTION 'Claim email must match your verified account email';
  END IF;
  IF user_phone IS NULL OR regexp_replace(user_phone, '[^0-9]', '', 'g') <> phone_digits THEN
    RAISE EXCEPTION 'Claim mobile number must match your verified account mobile number';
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

  PERFORM 1
  FROM public.customer_company_account cca
  WHERE cca.company_id = inv.company_id
    AND cca.customer_account_id = inv.customer_account_id
    AND cca.customer_identity_id = inv.customer_identity_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Invitation account linkage mismatch';
  END IF;

  next_status := 'PENDING_MFA';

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

  PERFORM public.loomstack_auth_log_event(
    p_user_id, inv.company_id, 'PORTAL_INVITATION_CLAIMED',
    'customer_portal_invitation', inv.invitation_id, 'SUCCESS', NULL,
    jsonb_build_object(
      'customer_account_id', inv.customer_account_id,
      'membership_id', mem_id
    )
  );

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

-- ---------------------------------------------------------------------------
-- 18. Staff invitation listing (NEVER exposes token_sha256)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_list_company_invitations(p_company_id uuid)
RETURNS TABLE (
  invitation_id uuid,
  company_id uuid,
  customer_account_id uuid,
  customer_identity_id uuid,
  customer_name text,
  account_status text,
  portal_status text,
  status text,
  issued_at timestamptz,
  expires_at timestamptz,
  claimed_at timestamptz,
  revoked_at timestamptz,
  notes text,
  onboarding_status text,
  mfa_verified_at timestamptz,
  onboarding_completed_at timestamptz
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
  SELECT
    i.invitation_id,
    i.company_id,
    i.customer_account_id,
    i.customer_identity_id,
    ci.display_name::text AS customer_name,
    cca.account_status::text,
    cca.portal_status::text,
    CASE
      WHEN i.status = 'PENDING' AND i.expires_at <= now() THEN 'EXPIRED'
      ELSE i.status::text
    END AS status,
    i.issued_at,
    i.expires_at,
    i.claimed_at,
    i.revoked_at,
    i.notes,
    m.onboarding_status::text,
    m.mfa_verified_at,
    m.onboarding_completed_at
  FROM public.customer_portal_invitation i
  JOIN public.customer_company_account cca
    ON cca.company_id = i.company_id
   AND cca.customer_account_id = i.customer_account_id
  JOIN public.customer_identity ci
    ON ci.customer_identity_id = i.customer_identity_id
  LEFT JOIN public.customer_portal_membership m
    ON m.claimed_via_invitation_id = i.invitation_id
  WHERE i.company_id = p_company_id
    AND public.loomstack_internal_company_ok(p_company_id)
  ORDER BY i.issued_at DESC;
$f$;

REVOKE ALL ON FUNCTION public.loomstack_list_company_invitations(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_list_company_invitations(uuid) TO loomstack_app;
