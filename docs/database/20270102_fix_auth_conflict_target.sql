-- Fix ON CONFLICT (user_id) ambiguity in RETURNS TABLE (user_id ...) PL/pgSQL functions
-- by explicitly targeting auth_user_security_pkey (zero schema changes, preserves RLS & grants).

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
  ON CONFLICT ON CONSTRAINT auth_user_security_pkey DO UPDATE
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
  ON CONFLICT ON CONSTRAINT auth_user_security_pkey DO UPDATE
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
