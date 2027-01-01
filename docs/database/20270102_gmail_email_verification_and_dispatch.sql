-- Gmail Email Verification Purpose Binding, Password-Reset OTP Flow,
-- Company Sender Registry, and Idempotent Email Dispatch Log.
--
-- Security guarantees:
--   1. Reuses public.auth_verification_challenge (no duplicate OTP tables).
--   2. Enforces 5-minute default expiry, 60-second resend cooldown, 5 attempts,
--      purpose binding (EMAIL_VERIFY / PHONE_VERIFY / PASSWORD_RESET), and
--      atomic FOR UPDATE replay protection.
--   3. Never stores plaintext OTPs, OAuth tokens, or email bodies.
--   4. Enforces strict company-level RLS & idempotency on email_dispatch_log
--      and company_email_sender.

-- ---------------------------------------------------------------------------
-- 1. Add purpose binding to existing auth_verification_challenge
-- ---------------------------------------------------------------------------
ALTER TABLE public.auth_verification_challenge
  ADD COLUMN IF NOT EXISTS purpose text NOT NULL DEFAULT 'EMAIL_VERIFY';

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.auth_verification_challenge'::regclass
      AND conname = 'auth_verification_challenge_purpose_check'
  ) THEN
    ALTER TABLE public.auth_verification_challenge
      ADD CONSTRAINT auth_verification_challenge_purpose_check
      CHECK (purpose IN ('EMAIL_VERIFY', 'PHONE_VERIFY', 'PASSWORD_RESET'));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_auth_verification_user_ch_purpose
  ON public.auth_verification_challenge (user_id, channel, purpose, issued_at DESC);

-- ---------------------------------------------------------------------------
-- 2. Company-scoped authorized email sender registry (non-secret metadata)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.company_email_sender (
  sender_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL REFERENCES public.company(company_id),
  sender_email text NOT NULL,
  display_name text NOT NULL,
  provider text NOT NULL DEFAULT 'GMAIL_API' CHECK (provider IN ('GMAIL_API')),
  is_active boolean NOT NULL DEFAULT true,
  is_default boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (company_id, sender_email)
);

ALTER TABLE public.company_email_sender ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.company_email_sender FROM PUBLIC, loomstack_app;

DROP POLICY IF EXISTS company_email_sender_internal_select ON public.company_email_sender;
CREATE POLICY company_email_sender_internal_select ON public.company_email_sender
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

GRANT SELECT ON public.company_email_sender TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 3. Idempotent company-scoped email dispatch audit log (zero secrets/bodies)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.email_dispatch_log (
  dispatch_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL REFERENCES public.company(company_id),
  template_key text NOT NULL,
  recipient_email text NOT NULL,
  sender_email text NOT NULL,
  entity_type text,
  entity_id uuid,
  idempotency_key text NOT NULL,
  provider_mode text NOT NULL CHECK (provider_mode IN ('LIVE', 'SANDBOX', 'TEST')),
  status text NOT NULL CHECK (status IN ('SENT', 'FAILED', 'NOT_CONFIGURED', 'SANDBOX_QUEUED')),
  provider_message_id text,
  error_code text,
  created_by uuid REFERENCES public.app_user(user_id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (company_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_email_dispatch_company_created
  ON public.email_dispatch_log (company_id, created_at DESC);

ALTER TABLE public.email_dispatch_log ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.email_dispatch_log FROM PUBLIC, loomstack_app;

DROP POLICY IF EXISTS email_dispatch_log_internal_select ON public.email_dispatch_log;
CREATE POLICY email_dispatch_log_internal_select ON public.email_dispatch_log
  FOR SELECT TO loomstack_app
  USING (public.loomstack_internal_company_ok(company_id));

DROP POLICY IF EXISTS email_dispatch_log_internal_insert ON public.email_dispatch_log;
CREATE POLICY email_dispatch_log_internal_insert ON public.email_dispatch_log
  FOR INSERT TO loomstack_app
  WITH CHECK (public.loomstack_internal_company_ok(company_id));

GRANT SELECT, INSERT ON public.email_dispatch_log TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 4. Purpose-bound OTP challenge creation & verification (5-min expiry default)
-- ---------------------------------------------------------------------------
DROP FUNCTION IF EXISTS public.loomstack_auth_create_verification_challenge(
  uuid, text, text, text, integer, integer, integer, text
);
CREATE OR REPLACE FUNCTION public.loomstack_auth_create_verification_challenge(
  p_user_id uuid,
  p_channel text,
  p_destination text,
  p_code_sha256 text,
  p_ttl_seconds integer DEFAULT 300,
  p_resend_cooldown_seconds integer DEFAULT 60,
  p_max_attempts integer DEFAULT 5,
  p_provider_mode text DEFAULT 'SANDBOX',
  p_purpose text DEFAULT 'EMAIL_VERIFY'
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
  v_ttl integer := LEAST(GREATEST(coalesce(p_ttl_seconds, 300), 60), 1800);
  v_cooldown integer := LEAST(GREATEST(coalesce(p_resend_cooldown_seconds, 60), 15), 600);
  v_attempts integer := LEAST(GREATEST(coalesce(p_max_attempts, 5), 1), 10);
BEGIN
  IF p_channel NOT IN ('EMAIL', 'PHONE') THEN
    RAISE EXCEPTION 'Invalid verification channel';
  END IF;
  IF p_provider_mode NOT IN ('LIVE', 'SANDBOX', 'TEST') THEN
    RAISE EXCEPTION 'Invalid provider mode';
  END IF;
  IF p_purpose NOT IN ('EMAIL_VERIFY', 'PHONE_VERIFY', 'PASSWORD_RESET') THEN
    RAISE EXCEPTION 'Invalid verification purpose';
  END IF;

  SELECT c.resend_after INTO v_recent_resend
  FROM public.auth_verification_challenge c
  WHERE c.user_id = p_user_id
    AND c.channel = p_channel
    AND c.purpose = p_purpose
    AND c.consumed_at IS NULL
    AND c.resend_after > now()
  ORDER BY c.issued_at DESC
  LIMIT 1
  FOR UPDATE;

  IF v_recent_resend IS NOT NULL THEN
    RAISE EXCEPTION 'Verification cooldown active; please wait before requesting a new code.'
      USING ERRCODE = 'P0001';
  END IF;

  -- Invalidate prior unconsumed challenges for this user, channel, and purpose.
  UPDATE public.auth_verification_challenge
  SET consumed_at = now()
  WHERE user_id = p_user_id
    AND channel = p_channel
    AND purpose = p_purpose
    AND consumed_at IS NULL;

  v_exp := now() + make_interval(secs => v_ttl);
  v_resend := now() + make_interval(secs => v_cooldown);
  INSERT INTO public.auth_verification_challenge (
    user_id, channel, destination, purpose, code_sha256, max_attempts,
    resend_after, expires_at, provider_mode
  )
  VALUES (
    p_user_id, p_channel, lower(btrim(p_destination)), p_purpose,
    lower(btrim(p_code_sha256)), v_attempts, v_resend, v_exp, p_provider_mode
  )
  RETURNING public.auth_verification_challenge.challenge_id INTO v_cid;

  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_VERIFICATION_ISSUED', 'auth_verification_challenge', v_cid,
    'SUCCESS', p_purpose,
    jsonb_build_object('channel', p_channel, 'provider_mode', p_provider_mode)
  );

  RETURN QUERY SELECT v_cid, v_exp, v_resend;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_create_verification_challenge(
  uuid, text, text, text, integer, integer, integer, text, text
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_create_verification_challenge(
  uuid, text, text, text, integer, integer, integer, text, text
) TO loomstack_app;

DROP FUNCTION IF EXISTS public.loomstack_auth_verify_challenge(uuid, uuid, text);
CREATE OR REPLACE FUNCTION public.loomstack_auth_verify_challenge(
  p_challenge_id uuid,
  p_user_id uuid,
  p_code_sha256 text,
  p_purpose text DEFAULT 'EMAIL_VERIFY'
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
    AND c.purpose = p_purpose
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
    UPDATE public.auth_verification_challenge
    SET consumed_at = now()
    WHERE challenge_id = v_ch.challenge_id;
    RETURN QUERY SELECT false, v_ch.channel, v_ch.destination, 0, 'EXPIRED';
    RETURN;
  END IF;
  IF v_ch.attempts >= v_ch.max_attempts THEN
    UPDATE public.auth_verification_challenge
    SET consumed_at = now()
    WHERE challenge_id = v_ch.challenge_id;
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
      'DENIED', p_purpose
    );
    RETURN QUERY SELECT false, v_ch.channel, v_ch.destination,
      GREATEST(v_ch.max_attempts - (v_ch.attempts + 1), 0), 'INVALID_CODE';
    RETURN;
  END IF;

  UPDATE public.auth_verification_challenge
  SET verified_at = now(), consumed_at = now()
  WHERE challenge_id = v_ch.challenge_id;

  IF p_purpose = 'EMAIL_VERIFY' AND v_ch.channel = 'EMAIL' THEN
    UPDATE public.app_user
    SET email_verified_at = now(), updated_at = now()
    WHERE user_id = p_user_id AND lower(email::text) = lower(btrim(v_ch.destination));
  ELSIF p_purpose = 'PHONE_VERIFY' AND v_ch.channel = 'PHONE' THEN
    UPDATE public.app_user
    SET phone_verified_at = now(), phone_e164 = v_ch.destination, updated_at = now()
    WHERE user_id = p_user_id;
  END IF;

  IF p_purpose IN ('EMAIL_VERIFY', 'PHONE_VERIFY') THEN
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
  END IF;

  PERFORM public.loomstack_auth_log_event(
    p_user_id, NULL, 'AUTH_VERIFICATION_SUCCESS', 'auth_verification_challenge', v_ch.challenge_id,
    'SUCCESS', p_purpose
  );

  RETURN QUERY SELECT true, v_ch.channel, v_ch.destination,
    GREATEST(v_ch.max_attempts - v_ch.attempts, 0), 'VERIFIED';
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_verify_challenge(uuid, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_verify_challenge(uuid, uuid, text, text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 5. Atomic password reset via 6-digit email OTP (row-locked, revokes sessions)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_auth_reset_password_with_otp(
  p_email text,
  p_code_sha256 text,
  p_new_password_hash text
)
RETURNS TABLE (
  succeeded boolean,
  user_id uuid,
  attempts_remaining integer,
  reason text
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_uid uuid;
  v_ch public.auth_verification_challenge%ROWTYPE;
BEGIN
  IF coalesce(btrim(p_new_password_hash), '') = '' THEN
    RAISE EXCEPTION 'Password hash is required';
  END IF;

  SELECT u.user_id INTO v_uid
  FROM public.app_user u
  WHERE lower(u.email::text) = lower(btrim(coalesce(p_email, '')))
    AND u.status = 'ACTIVE'
  LIMIT 1;

  IF v_uid IS NULL THEN
    RETURN QUERY SELECT false, NULL::uuid, 0, 'INVALID_CODE';
    RETURN;
  END IF;

  SELECT * INTO v_ch
  FROM public.auth_verification_challenge c
  WHERE c.user_id = v_uid
    AND c.channel = 'EMAIL'
    AND c.purpose = 'PASSWORD_RESET'
    AND c.consumed_at IS NULL
    AND c.verified_at IS NULL
  ORDER BY c.issued_at DESC
  LIMIT 1
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN QUERY SELECT false, v_uid, 0, 'INVALID_CODE';
    RETURN;
  END IF;
  IF v_ch.expires_at <= now() THEN
    UPDATE public.auth_verification_challenge
    SET consumed_at = now()
    WHERE challenge_id = v_ch.challenge_id;
    RETURN QUERY SELECT false, v_uid, 0, 'EXPIRED';
    RETURN;
  END IF;
  IF v_ch.attempts >= v_ch.max_attempts THEN
    UPDATE public.auth_verification_challenge
    SET consumed_at = now()
    WHERE challenge_id = v_ch.challenge_id;
    RETURN QUERY SELECT false, v_uid, 0, 'TOO_MANY_ATTEMPTS';
    RETURN;
  END IF;

  IF v_ch.code_sha256 <> lower(btrim(coalesce(p_code_sha256, ''))) THEN
    UPDATE public.auth_verification_challenge
    SET attempts = attempts + 1,
        consumed_at = CASE WHEN attempts + 1 >= max_attempts THEN now() ELSE NULL END
    WHERE challenge_id = v_ch.challenge_id;

    PERFORM public.loomstack_auth_log_event(
      v_uid, NULL, 'AUTH_PASSWORD_RESET_OTP_FAILED',
      'auth_verification_challenge', v_ch.challenge_id, 'DENIED', 'INVALID_CODE'
    );
    RETURN QUERY SELECT false, v_uid,
      GREATEST(v_ch.max_attempts - (v_ch.attempts + 1), 0), 'INVALID_CODE';
    RETURN;
  END IF;

  UPDATE public.auth_verification_challenge
  SET verified_at = now(), consumed_at = now()
  WHERE challenge_id = v_ch.challenge_id;

  UPDATE public.app_user
  SET password_hash = p_new_password_hash, updated_at = now()
  WHERE public.app_user.user_id = v_uid;

  INSERT INTO public.auth_user_security (
    user_id, password_changed_at, must_change_password,
    failed_login_attempts, locked_until, updated_at
  )
  VALUES (v_uid, now(), false, 0, NULL, now())
  ON CONFLICT (user_id) DO UPDATE
    SET password_changed_at = now(),
        must_change_password = false,
        failed_login_attempts = 0,
        locked_until = NULL,
        updated_at = now();

  PERFORM public.loomstack_auth_revoke_user_sessions(v_uid, 'PASSWORD_RESET_OTP', NULL);
  PERFORM public.loomstack_auth_log_event(
    v_uid, NULL, 'AUTH_PASSWORD_RESET_OTP_SUCCESS',
    'auth_verification_challenge', v_ch.challenge_id, 'SUCCESS'
  );

  RETURN QUERY SELECT true, v_uid, GREATEST(v_ch.max_attempts - v_ch.attempts, 0), 'RESET';
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_auth_reset_password_with_otp(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_auth_reset_password_with_otp(text, text, text) TO loomstack_app;
