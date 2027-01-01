"""Comprehensive tests for authentication hardening, sessions, activation,
password reset, verification OTP, TOTP MFA, rate limiting, and pre-membership claims.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app import create_app
from app.domain.auth_security import (
    compute_totp,
    generate_opaque_token,
    generate_otp_code,
    generate_recovery_codes,
    generate_totp_secret,
    hash_otp_code,
    hash_password,
    hash_token,
    protect_totp_secret,
    provider_readiness,
    unprotect_totp_secret,
    validate_password_strength,
    verify_password,
    verify_totp,
)
from app.security.rate_limit import reset_memory_rate_limits
from app.security.signed_context import sign_transaction_context

REPO_ROOT = Path(__file__).resolve().parents[2]
AUTH_SQL = REPO_ROOT / "docs" / "database" / "20270102_auth_hardening_and_sessions.sql"
TEST_SIGNING_KEY = base64.urlsafe_b64encode(b"k" * 32).decode("ascii")


class _Res:
    def __init__(self, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows if rows is not None else []

    def scalar_one(self):
        return self._scalar if self._scalar is not None else self._rows[0]

    def scalar_one_or_none(self):
        return self._scalar

    def one(self):
        return self._rows[0]

    def one_or_none(self):
        return self._rows[0] if self._rows else None

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Conn:
    def __init__(self, handler):
        self._handler = handler
        self._in_tx = True
        self.is_active = True
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def in_transaction(self):
        return self._in_tx

    def begin(self):
        self._in_tx = True
        return self

    def begin_nested(self):
        ctx = MagicMock()
        ctx.__enter__ = lambda s: s
        ctx.__exit__ = lambda s, *a: False
        return ctx

    def commit(self):
        self._in_tx = False

    def rollback(self):
        self._in_tx = False

    def close(self):
        self._in_tx = False

    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        p = dict(params or {})
        self.calls.append((sql, p))
        if "SELECT set_config(" in sql:
            return _Res(scalar="ok")
        if "SELECT pg_backend_pid()" in sql:
            return _Res(scalar=99)
        return self._handler(sql, p)


class _Engine:
    def __init__(self, handler):
        self._handler = handler

    def connect(self):
        return _Conn(self._handler)

    def begin(self):
        return _Conn(self._handler)


@pytest.fixture(autouse=True)
def _reset_rl():
    reset_memory_rate_limits()
    yield
    reset_memory_rate_limits()


# ---------------------------------------------------------------------------
# 1. Crypto / Password / OTP / TOTP unit tests
# ---------------------------------------------------------------------------


def test_password_strength_and_hashing():
    pw = "LoomStack!2027Strong"
    validate_password_strength(pw)
    hashed = hash_password(pw)
    assert verify_password(hashed, pw) is True
    assert verify_password(hashed, "wrong-password") is False
    assert verify_password(None, pw) is False

    for weak in ("short", "password123", "alllowercaseletters", "   spaces   "):
        with pytest.raises(ValueError):
            validate_password_strength(weak)


def test_totp_envelope_verification_and_recovery_codes():
    secret = generate_totp_secret()
    master = "test-master-secret-key-at-least-32-chars"
    envelope = protect_totp_secret(secret, master)
    assert secret not in envelope
    assert unprotect_totp_secret(envelope, master) == secret
    with pytest.raises(ValueError):
        unprotect_totp_secret(envelope, "different-wrong-master-key")

    now = 1_700_000_000
    step = now // 30
    code = compute_totp(secret, step)
    assert verify_totp(secret, code, now=now) == step
    assert verify_totp(secret, "000000" if code != "000000" else "111111", now=now) is None

    raw_codes, hashes = generate_recovery_codes(8)
    assert len(raw_codes) == 8
    assert len(set(hashes)) == 8
    assert all(len(h) == 64 for h in hashes)


def test_otp_and_token_hashing_are_domain_separated():
    tok = generate_opaque_token(32)
    assert len(hash_token(tok)) == 64
    otp = generate_otp_code(6)
    assert len(otp) == 6 and otp.isdigit()
    h_email = hash_otp_code("u1", "EMAIL", "a@b.com", otp)
    h_phone = hash_otp_code("u1", "PHONE", "a@b.com", otp)
    assert h_email != h_phone


def test_provider_readiness_never_claims_live_without_creds():
    status = provider_readiness({})
    assert status["email"]["configured"] is False
    assert status["email"]["mode"] == "SANDBOX"
    assert status["whatsapp"]["configured"] is False
    assert status["sms"]["configured"] is False
    assert status["manual_delivery_supported"] is True


# ---------------------------------------------------------------------------
# 2. Staff login, lockout, inactive rejection, rate limit, session & logout
# ---------------------------------------------------------------------------


def test_staff_login_success_wrong_password_unknown_and_inactive():
    uid, cid, tid = uuid4(), uuid4(), uuid4()
    pw = "ValidOwner!2027"
    pw_hash = hash_password(pw)
    users = {
        "owner@loomstack.test": {
            "user_id": uid,
            "email": "owner@loomstack.test",
            "full_name": "Owner",
            "phone_e164": "+919820123456",
            "password_hash": pw_hash,
            "status": "ACTIVE",
            "email_verified_at": datetime.now(UTC),
            "phone_verified_at": datetime.now(UTC),
            "must_change_password": False,
            "failed_login_attempts": 0,
            "locked_until": None,
            "mfa_enabled": False,
        },
        "invited@loomstack.test": {
            "user_id": uuid4(),
            "email": "invited@loomstack.test",
            "full_name": "Invited Staff",
            "phone_e164": None,
            "password_hash": pw_hash,
            "status": "INVITED",
            "email_verified_at": None,
            "phone_verified_at": None,
            "must_change_password": False,
            "failed_login_attempts": 0,
            "locked_until": None,
            "mfa_enabled": False,
        },
        "locked@loomstack.test": {
            "user_id": uuid4(),
            "email": "locked@loomstack.test",
            "full_name": "Locked User",
            "phone_e164": None,
            "password_hash": pw_hash,
            "status": "ACTIVE",
            "email_verified_at": None,
            "phone_verified_at": None,
            "must_change_password": False,
            "failed_login_attempts": 5,
            "locked_until": datetime.now(UTC) + timedelta(minutes=10),
            "mfa_enabled": False,
        },
    }
    created_sessions = {}

    def handler(sql, p):
        assert "FROM public.app_user" not in sql, "Login must NEVER query app_user directly"
        if "loomstack_auth_lookup_identity" in sql:
            u = users.get(p["email"])
            return _Res(rows=[u] if u else [])
        if "loomstack_auth_record_login_result" in sql:
            return _Res(rows=[{"failed_login_attempts": 0, "locked_until": None}])
        if "loomstack_auth_list_internal_companies" in sql:
            return _Res(
                rows=[
                    {
                        "company_id": cid,
                        "company_code": "SOLO",
                        "display_name": "Solo Fashion",
                        "tenant_id": tid,
                        "role_codes": ["SUPER_ADMIN"],
                    }
                ]
            )
        if "loomstack_auth_create_session" in sql:
            sid = uuid4()
            created_sessions[p["token_hash"]] = sid
            return _Res(
                rows=[
                    {
                        "session_id": sid,
                        "expires_at": datetime.now(UTC) + timedelta(hours=8),
                    }
                ]
            )
        return _Res(rows=[])

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "s" * 40,
            "DATABASE_CONTEXT_SIGNING_KEY": TEST_SIGNING_KEY,
        }
    )
    app.extensions["loomstack_engine"] = _Engine(handler)
    client = app.test_client()

    # Valid login
    r_ok = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@loomstack.test", "password": pw, "principal_type": "internal"},
    )
    assert r_ok.status_code == 200
    body = r_ok.get_json()
    assert body["companies"][0]["tenant_id"] == str(tid)
    assert body["companies"][0]["company_code"] == "SOLO"
    assert hash_token(body["session"]) in created_sessions

    # Wrong password
    r_bad = client.post(
        "/api/v1/auth/login",
        json={
            "email": "owner@loomstack.test",
            "password": "WrongPassword!1",
            "principal_type": "internal",
        },
    )
    assert r_bad.status_code == 401
    assert r_bad.get_json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Unknown user
    r_unk = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@loomstack.test", "password": pw, "principal_type": "internal"},
    )
    assert r_unk.status_code == 401

    # Invited / inactive user
    r_inv = client.post(
        "/api/v1/auth/login",
        json={"email": "invited@loomstack.test", "password": pw, "principal_type": "internal"},
    )
    assert r_inv.status_code == 401

    # Locked user
    r_lock = client.post(
        "/api/v1/auth/login",
        json={"email": "locked@loomstack.test", "password": pw, "principal_type": "internal"},
    )
    assert r_lock.status_code == 429
    assert r_lock.get_json()["error"]["code"] == "ACCOUNT_LOCKED"


def test_login_rate_limit_triggers_429():
    def handler(sql, p):
        if "loomstack_auth_lookup_identity" in sql:
            return _Res(rows=[])
        return _Res(rows=[])

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "s" * 40,
            "AUTH_RATE_LIMIT_LOGIN_IP": 3,
            "AUTH_RATE_LIMIT_LOGIN_EMAIL": 3,
            "AUTH_RATE_LIMIT_WINDOW_SECONDS": 60,
        }
    )
    app.extensions["loomstack_engine"] = _Engine(handler)
    client = app.test_client()
    codes = [
        client.post(
            "/api/v1/auth/login",
            json={"email": "spam@test.com", "password": "wrong"},
        ).status_code
        for _ in range(4)
    ]
    assert codes == [401, 401, 401, 429]


def test_pre_membership_customer_claim_uses_onboarding_context():
    uid, inv_id, cid, acct_id, ident_id, mem_id = (uuid4() for _ in range(6))
    seen_settings = {}
    token = generate_opaque_token(32)

    def handler(sql, p):
        if "loomstack_auth_validate_session" in sql:
            return _Res(
                rows=[
                    {
                        "session_id": uuid4(),
                        "user_id": uid,
                        "principal_type": "customer",
                        "expires_at": datetime.now(UTC) + timedelta(hours=1),
                        "mfa_verified_at": None,
                        "must_change_password": False,
                    }
                ]
            )
        if "loomstack_auth_get_user_state" in sql:
            return _Res(scalar="ACTIVE")
        if "claim_customer_portal_invitation" in sql:
            return _Res(
                rows=[
                    {
                        "invitation_id": inv_id,
                        "company_id": cid,
                        "customer_account_id": acct_id,
                        "customer_identity_id": ident_id,
                        "membership_id": mem_id,
                        "onboarding_status": "PENDING_MFA",
                    }
                ]
            )
        return _Res(rows=[])

    class _CapturingConn(_Conn):
        def execute(self, stmt, params=None):
            if "SELECT set_config(" in str(stmt):
                seen_settings[params["setting"]] = params["value"]
            return super().execute(stmt, params)

    class _CapturingEngine(_Engine):
        def connect(self):
            return _CapturingConn(self._handler)

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "s" * 40,
            "DATABASE_CONTEXT_SIGNING_KEY": TEST_SIGNING_KEY,
        }
    )
    app.extensions["loomstack_engine"] = _CapturingEngine(handler)
    client = app.test_client()

    # NO X-Customer-Account-Id header supplied (brand-new pre-membership customer)!
    resp = client.post(
        "/api/v1/auth/portal/claim-invitation",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "claim_token": generate_opaque_token(32),
            "email": "newbuyer@textiles.in",
            "phone": "9820123456",
        },
    )
    assert resp.status_code == 200
    assert resp.get_json()["onboarding_status"] == "PENDING_MFA"
    assert seen_settings["loomstack.principal_type"] == "customer_onboarding"
    assert seen_settings["loomstack.customer_account_id"] == ""
    assert seen_settings["loomstack.company_id"] == ""
    assert seen_settings["loomstack.context_signature"]


def test_forgot_password_never_enumerates_or_leaks_token():
    def handler(sql, p):
        if "loomstack_auth_lookup_identity" in sql:
            return _Res(rows=[])
        return _Res(rows=[])

    app = create_app({"TESTING": True, "SECRET_KEY": "s" * 40})
    app.extensions["loomstack_engine"] = _Engine(handler)
    resp = app.test_client().post(
        "/api/v1/auth/forgot-password",
        json={"email": "unknown@loomstack.test"},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["accepted"] is True
    assert "token" not in data


def test_signed_context_supports_customer_onboarding_principal():
    signed = sign_transaction_context(
        TEST_SIGNING_KEY,
        user_id=str(uuid4()),
        tenant_id=None,
        company_id="",
        customer_account_id=None,
        principal_type="customer_onboarding",
        backend_pid=1234,
    )
    assert '"principal_type":"customer_onboarding"' in signed.payload
    assert '"company_id":""' in signed.payload
    assert len(signed.signature) == 64


def test_auth_migration_sql_enforces_rls_and_least_privilege():
    sql = AUTH_SQL.read_text(encoding="utf-8")
    assert "DISABLE ROW LEVEL SECURITY" not in sql.upper()
    assert "NO FORCE" not in sql.upper()
    assert "REVOKE ALL ON public.auth_session FROM PUBLIC, loomstack_app" in sql
    assert "REVOKE ALL ON public.auth_action_token FROM PUBLIC, loomstack_app" in sql
    assert "REVOKE ALL ON public.auth_verification_challenge FROM PUBLIC, loomstack_app" in sql
    assert "REVOKE ALL ON public.auth_mfa_factor FROM PUBLIC, loomstack_app" in sql
    assert "REVOKE ALL ON public.auth_mfa_recovery_code FROM PUBLIC, loomstack_app" in sql
    assert "loomstack_onboarding_context_is_valid" in sql
    assert "SET search_path = pg_catalog, public" in sql
    assert "Both email and mobile number must be verified before claiming" in sql
