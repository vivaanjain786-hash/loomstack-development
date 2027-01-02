-- Mandatory Dual-Verification Temporary Customer Registrations & Idempotent WhatsApp Webhooks
--
-- Security guarantees:
--   1. New customer self-registrations are stored ONLY in public.pending_customer_registration
--      until BOTH email AND WhatsApp OTPs are independently verified.
--   2. Zero permanent public.app_user, customer_identity, customer_company_account,
--      customer_portal_membership, role, permission, or session rows exist before
--      dual verification succeeds atomically in loomstack_pending_reg_finalize().
--   3. Passwords are stored ONLY as salted hashes (never plaintext). OTPs are stored ONLY
--      as keyed HMAC-SHA256 digests bound to registration_id, channel, destination, and purpose.
--   4. Both pending tables and whatsapp_webhook_event have RLS enabled with ZERO direct
--      table grants to PUBLIC or loomstack_app. Runtime access is strictly through
--      SECURITY DEFINER functions owned by loomstack_migrator.
--   5. Changing email or phone atomically invalidates that channel's verification state
--      and consumes all prior unconsumed OTPs for that channel.
--   6. Webhook events are deduplicated atomically via UNIQUE (dedupe_key) and never
--      mark a customer's phone verified.

-- ---------------------------------------------------------------------------
-- 1. Temporary pending customer registration (24-hour expiry, isolated)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.pending_customer_registration (
  registration_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  registration_token_hash text NOT NULL UNIQUE,
  full_name text NOT NULL,
  email text NOT NULL,
  phone_e164 text NOT NULL,
  password_hash text NOT NULL,
  email_verified_at timestamptz,
  phone_verified_at timestamptz,
  completed_user_id uuid REFERENCES public.app_user(user_id),
  completed_at timestamptz,
  status text NOT NULL DEFAULT 'PENDING'
    CHECK (status IN ('PENDING', 'COMPLETED', 'EXPIRED', 'SUPERSEDED')),
  expires_at timestamptz NOT NULL DEFAULT (now() + interval '24 hours'),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT pending_reg_email_lower CHECK (email = lower(btrim(email))),
  CONSTRAINT pending_reg_phone_e164 CHECK (phone_e164 ~ '^\+[1-9][0-9]{9,14}$')
);

CREATE INDEX IF NOT EXISTS idx_pending_reg_email_status
  ON public.pending_customer_registration (lower(email), status, expires_at);

CREATE INDEX IF NOT EXISTS idx_pending_reg_phone_status
  ON public.pending_customer_registration (phone_e164, status, expires_at);

CREATE INDEX IF NOT EXISTS idx_pending_reg_expires_at
  ON public.pending_customer_registration (expires_at)
  WHERE status = 'PENDING';

CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_reg_active_email
  ON public.pending_customer_registration (lower(email))
  WHERE status = 'PENDING';

ALTER TABLE public.pending_customer_registration ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.pending_customer_registration FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 2. Pending registration OTP challenges (5-min expiry, 60s cooldown, 5 tries)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.pending_registration_otp (
  challenge_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  registration_id uuid NOT NULL
    REFERENCES public.pending_customer_registration(registration_id) ON DELETE CASCADE,
  channel text NOT NULL CHECK (channel IN ('EMAIL', 'PHONE')),
  destination text NOT NULL,
  code_sha256 text NOT NULL,
  attempts integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 5,
  resend_after timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  consumed_at timestamptz,
  verified_at timestamptz,
  provider_mode text NOT NULL CHECK (provider_mode IN ('LIVE', 'SANDBOX', 'TEST')),
  delivery_status text NOT NULL DEFAULT 'PENDING'
    CHECK (delivery_status IN ('PENDING', 'SENT', 'DELIVERED', 'READ', 'FAILED', 'SANDBOX_QUEUED', 'TEST_CAPTURED')),
  provider_message_id text,
  issued_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_pending_otp_reg_ch
  ON public.pending_registration_otp (registration_id, channel, issued_at DESC);

CREATE INDEX IF NOT EXISTS idx_pending_otp_provider_msg
  ON public.pending_registration_otp (provider_message_id)
  WHERE provider_message_id IS NOT NULL;

ALTER TABLE public.pending_registration_otp ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.pending_registration_otp FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 3. Idempotent WhatsApp webhook event store (no direct runtime grants)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.whatsapp_webhook_event (
  event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  dedupe_key text NOT NULL UNIQUE,
  event_type text NOT NULL CHECK (event_type IN ('STATUS', 'MESSAGE', 'TEMPLATE_STATUS', 'OTHER')),
  waba_id text,
  phone_number_id text,
  provider_message_id text,
  recipient_or_sender text,
  status text,
  payload jsonb NOT NULL,
  processed_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_wa_webhook_msg_id
  ON public.whatsapp_webhook_event (provider_message_id)
  WHERE provider_message_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_wa_webhook_type_time
  ON public.whatsapp_webhook_event (event_type, processed_at DESC);

ALTER TABLE public.whatsapp_webhook_event ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.whatsapp_webhook_event FROM PUBLIC, loomstack_app;

-- ---------------------------------------------------------------------------
-- 4. SECURITY DEFINER functions for pending registration lifecycle
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.loomstack_cleanup_expired_pending_registrations(
  p_delete_after_hours integer DEFAULT 24
)
RETURNS TABLE (
  expired_count integer,
  deleted_count integer
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_expired integer := 0;
  v_deleted integer := 0;
  v_hours integer := LEAST(GREATEST(coalesce(p_delete_after_hours, 24), 1), 720);
BEGIN
  UPDATE public.pending_customer_registration
  SET status = 'EXPIRED', updated_at = now()
  WHERE status = 'PENDING'
    AND expires_at <= now();
  GET DIAGNOSTICS v_expired = ROW_COUNT;

  DELETE FROM public.pending_customer_registration
  WHERE status IN ('EXPIRED', 'SUPERSEDED')
    AND updated_at < (now() - make_interval(hours => v_hours));
  GET DIAGNOSTICS v_deleted = ROW_COUNT;

  RETURN QUERY SELECT v_expired, v_deleted;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_cleanup_expired_pending_registrations(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_cleanup_expired_pending_registrations(integer) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_pending_reg_create(
  p_full_name text,
  p_email text,
  p_phone_e164 text,
  p_password_hash text,
  p_token_hash text,
  p_ttl_seconds integer DEFAULT 86400
)
RETURNS TABLE (
  registration_id uuid,
  email text,
  phone_e164 text,
  full_name text,
  expires_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_email text := lower(btrim(p_email));
  v_phone text := btrim(p_phone_e164);
  v_name text := btrim(p_full_name);
  v_token text := lower(btrim(p_token_hash));
  v_ttl integer := LEAST(GREATEST(coalesce(p_ttl_seconds, 86400), 300), 86400);
  v_reg_id uuid;
  v_exp timestamptz;
BEGIN
  IF char_length(v_name) < 2 THEN
    RAISE EXCEPTION 'Full name is required' USING ERRCODE = '22023';
  END IF;
  IF v_email = '' OR position('@' in v_email) = 0 THEN
    RAISE EXCEPTION 'Valid email is required' USING ERRCODE = '22023';
  END IF;
  IF v_phone !~ '^\+[1-9][0-9]{9,14}$' THEN
    RAISE EXCEPTION 'Valid E.164 phone is required' USING ERRCODE = '22023';
  END IF;
  IF p_password_hash IS NULL OR char_length(p_password_hash) < 20 THEN
    RAISE EXCEPTION 'Password hash is required' USING ERRCODE = '22023';
  END IF;
  IF char_length(v_token) <> 64 THEN
    RAISE EXCEPTION 'Valid registration token hash is required' USING ERRCODE = '22023';
  END IF;

  -- Reject if a permanent user already exists for this email.
  IF EXISTS (SELECT 1 FROM public.app_user u WHERE lower(u.email) = v_email) THEN
    RAISE EXCEPTION 'An account with this email already exists' USING ERRCODE = '23505';
  END IF;

  -- Expire stale pending registrations for this email first (allows clean re-registration).
  UPDATE public.pending_customer_registration
  SET status = 'EXPIRED', updated_at = now()
  WHERE lower(public.pending_customer_registration.email) = v_email
    AND status = 'PENDING'
    AND public.pending_customer_registration.expires_at <= now();

  -- Supersede any previous active pending registration for the same email so user isn't stuck
  -- if they closed the app before finishing (old token immediately becomes unusable).
  UPDATE public.pending_customer_registration
  SET status = 'SUPERSEDED', updated_at = now()
  WHERE lower(public.pending_customer_registration.email) = v_email
    AND status = 'PENDING';

  UPDATE public.pending_registration_otp o
  SET consumed_at = now()
  FROM public.pending_customer_registration r
  WHERE o.registration_id = r.registration_id
    AND lower(r.email) = v_email
    AND r.status IN ('SUPERSEDED', 'EXPIRED')
    AND o.consumed_at IS NULL;

  v_exp := now() + make_interval(secs => v_ttl);
  INSERT INTO public.pending_customer_registration (
    registration_token_hash, full_name, email, phone_e164, password_hash, expires_at
  )
  VALUES (v_token, v_name, v_email, v_phone, p_password_hash, v_exp)
  RETURNING public.pending_customer_registration.registration_id INTO v_reg_id;

  RETURN QUERY SELECT v_reg_id, v_email, v_phone, v_name, v_exp;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_create(text, text, text, text, text, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_create(text, text, text, text, text, integer) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_pending_reg_get_by_token(p_token_hash text)
RETURNS TABLE (
  registration_id uuid,
  full_name text,
  email text,
  phone_e164 text,
  email_verified_at timestamptz,
  phone_verified_at timestamptz,
  status text,
  completed_user_id uuid,
  expires_at timestamptz,
  created_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_token text := lower(btrim(p_token_hash));
BEGIN
  UPDATE public.pending_customer_registration r
  SET status = 'EXPIRED', updated_at = now()
  WHERE r.registration_token_hash = v_token
    AND r.status = 'PENDING'
    AND r.expires_at <= now();

  RETURN QUERY
  SELECT r.registration_id, r.full_name, r.email, r.phone_e164,
         r.email_verified_at, r.phone_verified_at, r.status,
         r.completed_user_id, r.expires_at, r.created_at
  FROM public.pending_customer_registration r
  WHERE r.registration_token_hash = v_token;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_get_by_token(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_get_by_token(text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_pending_reg_create_otp(
  p_token_hash text,
  p_channel text,
  p_destination text,
  p_code_sha256 text,
  p_ttl_seconds integer DEFAULT 300,
  p_resend_cooldown_seconds integer DEFAULT 60,
  p_max_attempts integer DEFAULT 5,
  p_provider_mode text DEFAULT 'SANDBOX'
)
RETURNS TABLE (
  challenge_id uuid,
  registration_id uuid,
  destination text,
  expires_at timestamptz,
  resend_after timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_reg public.pending_customer_registration%ROWTYPE;
  v_recent timestamptz;
  v_cid uuid;
  v_dest text;
  v_exp timestamptz;
  v_resend timestamptz;
  v_ttl integer := LEAST(GREATEST(coalesce(p_ttl_seconds, 300), 60), 900);
  v_cooldown integer := LEAST(GREATEST(coalesce(p_resend_cooldown_seconds, 60), 15), 600);
  v_attempts integer := LEAST(GREATEST(coalesce(p_max_attempts, 5), 1), 10);
BEGIN
  IF p_channel NOT IN ('EMAIL', 'PHONE') THEN
    RAISE EXCEPTION 'Invalid verification channel' USING ERRCODE = '22023';
  END IF;
  IF p_provider_mode NOT IN ('LIVE', 'SANDBOX', 'TEST') THEN
    RAISE EXCEPTION 'Invalid provider mode' USING ERRCODE = '22023';
  END IF;

  SELECT * INTO v_reg
  FROM public.pending_customer_registration r
  WHERE r.registration_token_hash = lower(btrim(p_token_hash))
  FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'Pending registration not found' USING ERRCODE = 'P0002';
  END IF;
  IF v_reg.status <> 'PENDING' OR v_reg.expires_at <= now() THEN
    IF v_reg.status = 'PENDING' THEN
      UPDATE public.pending_customer_registration
      SET status = 'EXPIRED', updated_at = now()
      WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;
    END IF;
    RAISE EXCEPTION 'Pending registration expired or inactive' USING ERRCODE = 'P0001';
  END IF;

  v_dest := CASE
    WHEN p_channel = 'EMAIL' THEN lower(btrim(coalesce(p_destination, v_reg.email)))
    ELSE btrim(coalesce(p_destination, v_reg.phone_e164))
  END;

  IF (p_channel = 'EMAIL' AND v_dest <> v_reg.email)
     OR (p_channel = 'PHONE' AND v_dest <> v_reg.phone_e164) THEN
    RAISE EXCEPTION 'OTP destination does not match pending registration' USING ERRCODE = '22023';
  END IF;

  SELECT o.resend_after INTO v_recent
  FROM public.pending_registration_otp o
  WHERE o.registration_id = v_reg.registration_id
    AND o.channel = p_channel
    AND o.consumed_at IS NULL
    AND o.resend_after > now()
  ORDER BY o.issued_at DESC
  LIMIT 1
  FOR UPDATE;

  IF v_recent IS NOT NULL THEN
    RAISE EXCEPTION 'Verification cooldown active; please wait before requesting a new code.'
      USING ERRCODE = 'P0001';
  END IF;

  -- Invalidate prior unconsumed OTPs for this registration and channel.
  UPDATE public.pending_registration_otp
  SET consumed_at = now()
  WHERE public.pending_registration_otp.registration_id = v_reg.registration_id
    AND channel = p_channel
    AND consumed_at IS NULL;

  v_exp := now() + make_interval(secs => v_ttl);
  v_resend := now() + make_interval(secs => v_cooldown);

  INSERT INTO public.pending_registration_otp (
    registration_id, channel, destination, code_sha256, max_attempts,
    resend_after, expires_at, provider_mode
  )
  VALUES (
    v_reg.registration_id, p_channel, v_dest, lower(btrim(p_code_sha256)),
    v_attempts, v_resend, v_exp, p_provider_mode
  )
  RETURNING public.pending_registration_otp.challenge_id INTO v_cid;

  RETURN QUERY SELECT v_cid, v_reg.registration_id, v_dest, v_exp, v_resend;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_create_otp(text, text, text, text, integer, integer, integer, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_create_otp(text, text, text, text, integer, integer, integer, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_pending_reg_record_delivery(
  p_challenge_id uuid,
  p_delivery_status text,
  p_provider_message_id text DEFAULT NULL
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
BEGIN
  IF p_delivery_status NOT IN ('PENDING', 'SENT', 'DELIVERED', 'READ', 'FAILED', 'SANDBOX_QUEUED', 'TEST_CAPTURED') THEN
    RAISE EXCEPTION 'Invalid delivery status' USING ERRCODE = '22023';
  END IF;
  UPDATE public.pending_registration_otp
  SET delivery_status = p_delivery_status,
      provider_message_id = COALESCE(NULLIF(btrim(p_provider_message_id), ''), provider_message_id)
  WHERE challenge_id = p_challenge_id;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_record_delivery(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_record_delivery(uuid, text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_pending_reg_verify_otp(
  p_token_hash text,
  p_challenge_id uuid,
  p_channel text,
  p_code_sha256 text
)
RETURNS TABLE (
  verified boolean,
  reason text,
  attempts_remaining integer,
  email_verified boolean,
  phone_verified boolean,
  both_verified boolean
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_reg public.pending_customer_registration%ROWTYPE;
  v_otp public.pending_registration_otp%ROWTYPE;
  v_ev boolean;
  v_pv boolean;
BEGIN
  SELECT * INTO v_reg
  FROM public.pending_customer_registration r
  WHERE r.registration_token_hash = lower(btrim(p_token_hash))
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN QUERY SELECT false, 'REGISTRATION_NOT_FOUND', 0, false, false, false;
    RETURN;
  END IF;

  IF v_reg.status <> 'PENDING' OR v_reg.expires_at <= now() THEN
    IF v_reg.status = 'PENDING' THEN
      UPDATE public.pending_customer_registration
      SET status = 'EXPIRED', updated_at = now()
      WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;
    END IF;
    RETURN QUERY SELECT false, 'REGISTRATION_EXPIRED', 0,
      (v_reg.email_verified_at IS NOT NULL), (v_reg.phone_verified_at IS NOT NULL), false;
    RETURN;
  END IF;

  SELECT * INTO v_otp
  FROM public.pending_registration_otp o
  WHERE o.challenge_id = p_challenge_id
    AND o.registration_id = v_reg.registration_id
    AND o.channel = p_channel
  FOR UPDATE;

  v_ev := (v_reg.email_verified_at IS NOT NULL);
  v_pv := (v_reg.phone_verified_at IS NOT NULL);

  IF NOT FOUND THEN
    RETURN QUERY SELECT false, 'NOT_FOUND', 0, v_ev, v_pv, (v_ev AND v_pv);
    RETURN;
  END IF;
  IF v_otp.consumed_at IS NOT NULL THEN
    RETURN QUERY SELECT false, 'ALREADY_USED', 0, v_ev, v_pv, (v_ev AND v_pv);
    RETURN;
  END IF;
  IF v_otp.expires_at <= now() THEN
    UPDATE public.pending_registration_otp
    SET consumed_at = now()
    WHERE public.pending_registration_otp.challenge_id = v_otp.challenge_id;
    RETURN QUERY SELECT false, 'EXPIRED', 0, v_ev, v_pv, (v_ev AND v_pv);
    RETURN;
  END IF;
  IF v_otp.attempts >= v_otp.max_attempts THEN
    UPDATE public.pending_registration_otp
    SET consumed_at = now()
    WHERE public.pending_registration_otp.challenge_id = v_otp.challenge_id;
    RETURN QUERY SELECT false, 'TOO_MANY_ATTEMPTS', 0, v_ev, v_pv, (v_ev AND v_pv);
    RETURN;
  END IF;

  -- Reject if user changed contact after this OTP was issued.
  IF (p_channel = 'EMAIL' AND v_otp.destination <> v_reg.email)
     OR (p_channel = 'PHONE' AND v_otp.destination <> v_reg.phone_e164) THEN
    UPDATE public.pending_registration_otp
    SET consumed_at = now()
    WHERE public.pending_registration_otp.challenge_id = v_otp.challenge_id;
    RETURN QUERY SELECT false, 'CONTACT_CHANGED', 0, v_ev, v_pv, (v_ev AND v_pv);
    RETURN;
  END IF;

  IF v_otp.code_sha256 <> lower(btrim(p_code_sha256)) THEN
    UPDATE public.pending_registration_otp
    SET attempts = attempts + 1,
        consumed_at = CASE WHEN attempts + 1 >= max_attempts THEN now() ELSE NULL END
    WHERE public.pending_registration_otp.challenge_id = v_otp.challenge_id;
    RETURN QUERY SELECT
      false,
      CASE WHEN v_otp.attempts + 1 >= v_otp.max_attempts THEN 'TOO_MANY_ATTEMPTS' ELSE 'INVALID_CODE' END,
      GREATEST(v_otp.max_attempts - (v_otp.attempts + 1), 0),
      v_ev, v_pv, (v_ev AND v_pv);
    RETURN;
  END IF;

  -- Valid OTP: consume atomically and mark ONLY this channel verified.
  UPDATE public.pending_registration_otp
  SET consumed_at = now(), verified_at = now()
  WHERE public.pending_registration_otp.challenge_id = v_otp.challenge_id;

  IF p_channel = 'EMAIL' THEN
    UPDATE public.pending_customer_registration
    SET email_verified_at = now(), updated_at = now()
    WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;
    v_ev := true;
  ELSE
    UPDATE public.pending_customer_registration
    SET phone_verified_at = now(), updated_at = now()
    WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;
    v_pv := true;
  END IF;

  RETURN QUERY SELECT true, 'VERIFIED',
    GREATEST(v_otp.max_attempts - v_otp.attempts, 0),
    v_ev, v_pv, (v_ev AND v_pv);
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_verify_otp(text, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_verify_otp(text, uuid, text, text) TO loomstack_app;

CREATE OR REPLACE FUNCTION public.loomstack_pending_reg_change_contact(
  p_token_hash text,
  p_channel text,
  p_new_destination text
)
RETURNS TABLE (
  registration_id uuid,
  email text,
  phone_e164 text,
  email_verified boolean,
  phone_verified boolean
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_reg public.pending_customer_registration%ROWTYPE;
  v_new text;
BEGIN
  IF p_channel NOT IN ('EMAIL', 'PHONE') THEN
    RAISE EXCEPTION 'Invalid channel' USING ERRCODE = '22023';
  END IF;

  SELECT * INTO v_reg
  FROM public.pending_customer_registration r
  WHERE r.registration_token_hash = lower(btrim(p_token_hash))
  FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'Pending registration not found' USING ERRCODE = 'P0002';
  END IF;
  IF v_reg.status <> 'PENDING' OR v_reg.expires_at <= now() THEN
    RAISE EXCEPTION 'Pending registration expired or inactive' USING ERRCODE = 'P0001';
  END IF;

  IF p_channel = 'EMAIL' THEN
    v_new := lower(btrim(p_new_destination));
    IF v_new = '' OR position('@' in v_new) = 0 THEN
      RAISE EXCEPTION 'Valid email is required' USING ERRCODE = '22023';
    END IF;
    IF EXISTS (SELECT 1 FROM public.app_user u WHERE lower(u.email) = v_new) THEN
      RAISE EXCEPTION 'An account with this email already exists' USING ERRCODE = '23505';
    END IF;
    IF v_new <> v_reg.email THEN
      UPDATE public.pending_customer_registration
      SET email = v_new, email_verified_at = NULL, updated_at = now()
      WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;

      UPDATE public.pending_registration_otp
      SET consumed_at = now()
      WHERE public.pending_registration_otp.registration_id = v_reg.registration_id
        AND channel = 'EMAIL'
        AND consumed_at IS NULL;

      v_reg.email := v_new;
      v_reg.email_verified_at := NULL;
    END IF;
  ELSE
    v_new := btrim(p_new_destination);
    IF v_new !~ '^\+[1-9][0-9]{9,14}$' THEN
      RAISE EXCEPTION 'Valid E.164 phone is required' USING ERRCODE = '22023';
    END IF;
    IF v_new <> v_reg.phone_e164 THEN
      UPDATE public.pending_customer_registration
      SET phone_e164 = v_new, phone_verified_at = NULL, updated_at = now()
      WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;

      UPDATE public.pending_registration_otp
      SET consumed_at = now()
      WHERE public.pending_registration_otp.registration_id = v_reg.registration_id
        AND channel = 'PHONE'
        AND consumed_at IS NULL;

      v_reg.phone_e164 := v_new;
      v_reg.phone_verified_at := NULL;
    END IF;
  END IF;

  RETURN QUERY SELECT v_reg.registration_id, v_reg.email, v_reg.phone_e164,
    (v_reg.email_verified_at IS NOT NULL), (v_reg.phone_verified_at IS NOT NULL);
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_change_contact(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_change_contact(text, text, text) TO loomstack_app;

-- ATOMIC FINALIZATION GATE: Creates permanent app_user ONLY after BOTH email AND phone verified.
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

  UPDATE public.pending_customer_registration
  SET status = 'COMPLETED',
      completed_user_id = v_uid,
      completed_at = now(),
      updated_at = now()
  WHERE public.pending_customer_registration.registration_id = v_reg.registration_id;

  PERFORM public.loomstack_auth_log_event(
    v_uid, NULL, 'AUTH_CUSTOMER_DUAL_VERIFIED_REGISTERED', 'app_user', v_uid,
    'SUCCESS', 'Both email and WhatsApp verified prior to permanent account creation',
    jsonb_build_object('registration_id', v_reg.registration_id)
  );

  RETURN QUERY SELECT v_uid, v_reg.email, v_reg.full_name, v_reg.phone_e164,
    'ACTIVE'::text, v_reg.email_verified_at, v_reg.phone_verified_at;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_pending_reg_finalize(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_pending_reg_finalize(text) TO loomstack_app;

-- ---------------------------------------------------------------------------
-- 5. Idempotent WhatsApp webhook event recorder
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.loomstack_record_whatsapp_webhook_event(
  p_dedupe_key text,
  p_event_type text,
  p_waba_id text,
  p_phone_number_id text,
  p_provider_message_id text,
  p_recipient_or_sender text,
  p_status text,
  p_payload jsonb
)
RETURNS TABLE (
  inserted boolean,
  event_id uuid
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $f$
DECLARE
  v_eid uuid;
  v_upper_status text := upper(btrim(coalesce(p_status, '')));
BEGIN
  IF p_event_type NOT IN ('STATUS', 'MESSAGE', 'TEMPLATE_STATUS', 'OTHER') THEN
    RAISE EXCEPTION 'Invalid webhook event type' USING ERRCODE = '22023';
  END IF;

  INSERT INTO public.whatsapp_webhook_event (
    dedupe_key, event_type, waba_id, phone_number_id,
    provider_message_id, recipient_or_sender, status, payload
  )
  VALUES (
    p_dedupe_key, p_event_type, p_waba_id, p_phone_number_id,
    p_provider_message_id, p_recipient_or_sender, NULLIF(v_upper_status, ''), p_payload
  )
  ON CONFLICT (dedupe_key) DO NOTHING
  RETURNING public.whatsapp_webhook_event.event_id INTO v_eid;

  IF v_eid IS NULL THEN
    RETURN QUERY SELECT false, NULL::uuid;
    RETURN;
  END IF;

  -- Delivery status updates ONLY track delivery state — NEVER mark OTP/phone verified!
  IF p_event_type = 'STATUS'
     AND p_provider_message_id IS NOT NULL
     AND v_upper_status IN ('SENT', 'DELIVERED', 'READ', 'FAILED') THEN
    UPDATE public.pending_registration_otp
    SET delivery_status = v_upper_status
    WHERE provider_message_id = p_provider_message_id;
  END IF;

  RETURN QUERY SELECT true, v_eid;
END $f$;

REVOKE ALL ON FUNCTION public.loomstack_record_whatsapp_webhook_event(text, text, text, text, text, text, text, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.loomstack_record_whatsapp_webhook_event(text, text, text, text, text, text, text, jsonb) TO loomstack_app;
