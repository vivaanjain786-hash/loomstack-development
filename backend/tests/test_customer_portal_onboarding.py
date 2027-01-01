"""Regression tests for missing-contact customer masters & portal onboarding."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app import create_app
from app.domain.customer_onboarding import (
    evaluate_onboarding_state,
    generate_invite_token,
    hash_invite_token,
    normalize_optional_email,
    normalize_optional_phone,
    normalize_pan_gstin,
    require_onboarding_contacts,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ONBOARDING_SQL = REPO_ROOT / "docs" / "database" / "20270101_customer_portal_onboarding.sql"


class _FakeResult:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows if rows is not None else []

    def scalar_one(self):
        return self._scalar if self._scalar is not None else self._rows[0]

    def scalar_one_or_none(self):
        return self._scalar

    def one_or_none(self):
        return self._rows[0] if self._rows else None

    def one(self):
        return self._rows[0]

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeConn:
    def __init__(self, handler):
        self._handler = handler
        self._in_tx = True
        self.is_active = True
        self.calls = []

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

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        p = dict(params or {})
        self.calls.append((sql, p))
        if "SELECT set_config(" in sql:
            return _FakeResult(scalar="ok")
        if "SELECT status FROM public.app_user" in sql:
            return _FakeResult(scalar="ACTIVE")
        if "FROM public.user_company_access" in sql:
            return _FakeResult(scalar=1)
        if "FROM public.user_role" in sql:
            return _FakeResult(scalar=1)
        if "SELECT pg_backend_pid()" in sql:
            return _FakeResult(scalar=1001)
        return self._handler(sql, p)


class _FakeEngine:
    def __init__(self, conn):
        self._conn = conn

    def connect(self):
        return self._conn

    def dispose(self):
        pass


def _make_app(handler, *, principal="internal", user_id=None, company_id=None, tenant_id=None):
    uid = user_id or uuid4()
    cid = company_id or uuid4()
    tid = tenant_id or uuid4()
    conn = _FakeConn(handler)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "AUTHENTICATE_REQUEST": lambda: str(uid),
        }
    )
    app.extensions["loomstack_engine"] = _FakeEngine(conn)
    headers = {"X-Company-Id": str(cid), "X-Tenant-Id": str(tid)}
    if principal == "customer":
        headers = {"X-Customer-Account-Id": str(uuid4())}
    return app, app.test_client(), headers, conn, uid, cid


# ---------------------------------------------------------------------------
# 1. Domain normalization & anti-dummy checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_missing_email_and_phone_normalize_to_null(raw):
    assert normalize_optional_email(raw) is None
    assert normalize_optional_phone(raw) is None


@pytest.mark.parametrize(
    "dummy",
    [
        "test@test.com",
        "dummy@example.com",
        "unknown@example.com",
        "noreply@example.com",
        "n/a",
        "none",
        "-",
        "not-an-email",
    ],
)
def test_dummy_or_invalid_emails_rejected(dummy):
    with pytest.raises(ValueError):
        normalize_optional_email(dummy)


@pytest.mark.parametrize(
    "dummy",
    ["0000000000", "9999999999", "1111111111", "1234567890", "n/a", "-", "12345"],
)
def test_dummy_or_invalid_phones_rejected(dummy):
    with pytest.raises(ValueError):
        normalize_optional_phone(dummy)


def test_valid_contacts_and_pan_gstin_normalized():
    assert normalize_optional_email("  Buyer@AcmeTextiles.IN ") == "buyer@acmetextiles.in"
    assert normalize_optional_phone("98201 23456") == "+919820123456"
    assert normalize_optional_phone("+91-9820123456") == "+919820123456"
    pan, gstin = normalize_pan_gstin("abcde1234f", "27abcde1234f1z5")
    assert pan == "ABCDE1234F"
    assert gstin == "27ABCDE1234F1Z5"
    with pytest.raises(ValueError, match="PAN or GSTIN"):
        normalize_pan_gstin("", None)


def test_require_onboarding_contacts_demands_both():
    with pytest.raises(ValueError, match="email"):
        require_onboarding_contacts("", "+919820123456")
    with pytest.raises(ValueError, match="mobile"):
        require_onboarding_contacts("buyer@acmetextiles.in", "")
    assert require_onboarding_contacts("buyer@acmetextiles.in", "9820123456") == (
        "buyer@acmetextiles.in",
        "+919820123456",
    )


def test_onboarding_state_machine_enforces_contacts_verification_and_mfa():
    s1 = evaluate_onboarding_state(
        primary_email=None,
        primary_phone=None,
        email_verified_at=None,
        phone_verified_at=None,
        mfa_required=True,
        mfa_verified_at=None,
    )
    assert s1["onboarding_status"] == "PENDING_CONTACT_VERIFICATION"
    assert s1["onboarding_complete"] is False

    s2 = evaluate_onboarding_state(
        primary_email="buyer@acme.in",
        primary_phone="+919820123456",
        email_verified_at=None,
        phone_verified_at=None,
        mfa_required=True,
        mfa_verified_at=None,
    )
    assert s2["onboarding_status"] == "PENDING_VERIFICATION"
    assert s2["onboarding_complete"] is False

    s3 = evaluate_onboarding_state(
        primary_email="buyer@acme.in",
        primary_phone="+919820123456",
        email_verified_at="2027-01-01T00:00:00Z",
        phone_verified_at="2027-01-01T00:00:00Z",
        mfa_required=True,
        mfa_verified_at=None,
    )
    assert s3["onboarding_status"] == "PENDING_MFA"
    assert s3["onboarding_complete"] is False

    s4 = evaluate_onboarding_state(
        primary_email="buyer@acme.in",
        primary_phone="+919820123456",
        email_verified_at="2027-01-01T00:00:00Z",
        phone_verified_at="2027-01-01T00:00:00Z",
        mfa_required=True,
        mfa_verified_at="2027-01-01T00:01:00Z",
    )
    assert s4["onboarding_status"] == "COMPLETE"
    assert s4["onboarding_complete"] is True


# ---------------------------------------------------------------------------
# 2. Customer master creation & bulk import (missing contacts -> NULL)
# ---------------------------------------------------------------------------


def test_create_and_import_customers_allow_missing_contacts_as_null():
    seen_identities: dict[str, str] = {}
    seen_accounts: dict[tuple[str, str], str] = {}
    contact_inserts: list[dict] = []

    def handler(sql, params):
        if "SELECT customer_identity_id FROM public.customer_identity" in sql:
            key = params.get("gstin") or params.get("pan")
            return _FakeResult(scalar=seen_identities.get(key))
        if "INSERT INTO public.customer_identity" in sql:
            iid = str(params["identity_id"])
            for k in (params.get("gstin"), params.get("pan")):
                if k:
                    seen_identities[k] = iid
            return _FakeResult(scalar=iid)
        if "SELECT customer_account_id FROM public.customer_company_account" in sql:
            aid = seen_accounts.get((str(params["company_id"]), str(params["identity_id"])))
            return _FakeResult(scalar=aid)
        if "INSERT INTO public.customer_company_account" in sql:
            aid = str(params["account_id"])
            seen_accounts[(str(params["company_id"]), str(params["identity_id"]))] = aid
            return _FakeResult(scalar=aid)
        if "INSERT INTO public.customer_contact" in sql:
            contact_inserts.append(params)
            return _FakeResult(scalar=1)
        if "FROM public.customer_company_account a JOIN public.customer_identity i" in sql:
            return _FakeResult(
                rows=[
                    {
                        "customer_account_id": params["account_id"],
                        "company_id": uuid4(),
                        "account_status": "ACTIVE",
                        "credit_days": 30,
                        "credit_limit": None,
                        "portal_status": "INACTIVE",
                        "customer_identity_id": uuid4(),
                        "display_name": "Acme",
                        "legal_name": None,
                        "pan": "ABCDE1234F",
                        "gstin": "27ABCDE1234F1Z5",
                        "identity_status": "UNVERIFIED",
                    }
                ]
            )
        return _FakeResult(rows=[])

    _, client, headers, _, _, _ = _make_app(handler)

    # Single create with missing email & phone succeeds with NULLs.
    r1 = client.post(
        "/api/v1/customers",
        headers=headers,
        json={"display_name": "Legacy Buyer", "gstin": "27ABCDE1234F1Z5"},
    )
    assert r1.status_code == 201
    assert r1.get_json()["email"] is None
    assert r1.get_json()["phone"] is None

    # Duplicate create for same GSTIN in same company returns 409.
    r_dup = client.post(
        "/api/v1/customers",
        headers=headers,
        json={"display_name": "Legacy Buyer Dup", "gstin": "27ABCDE1234F1Z5"},
    )
    assert r_dup.status_code == 409
    assert r_dup.get_json()["error"]["code"] == "DUPLICATE_CUSTOMER"

    # Bulk import: 1 valid (missing contacts), 1 duplicate, 1 dummy phone, 1 missing PAN/GSTIN.
    r_imp = client.post(
        "/api/v1/customers/import",
        headers=headers,
        json={
            "customers": [
                {"display_name": "No Contact Mill", "pan": "BCDEF2345G", "email": "", "phone": ""},
                {"display_name": "Legacy Buyer Again", "gstin": "27ABCDE1234F1Z5"},
                {"display_name": "Dummy Phone Co", "pan": "CDEFG3456H", "phone": "9999999999"},
                {"display_name": "No Tax ID Co"},
            ]
        },
    )
    assert r_imp.status_code == 200
    body = r_imp.get_json()
    assert body["created"] == 1
    assert body["skipped_duplicate"] == 1
    assert body["error_count"] == 2
    assert contact_inserts == []


# ---------------------------------------------------------------------------
# 3. Unauthorized claims & mandatory onboarding portal gate
# ---------------------------------------------------------------------------


def test_claim_rejects_business_name_pan_or_gstin_without_invitation_token():
    def handler(sql, params):
        if "FROM public.customer_portal_membership AS membership" in sql:
            return _FakeResult(rows=[(uuid4(), None)])
        return _FakeResult(rows=[])

    _, client, headers, _, _, _ = _make_app(handler, principal="customer")
    resp = client.post(
        "/api/v1/auth/portal/claim-invitation",
        headers=headers,
        json={
            "business_name": "Acme Textiles",
            "pan": "ABCDE1234F",
            "gstin": "27ABCDE1234F1Z5",
            "email": "attacker@gmail.com",
            "phone": "9820123456",
        },
    )
    assert resp.status_code == 403
    assert resp.get_json()["error"]["code"] == "CLAIM_TOKEN_REQUIRED"


def test_normal_portal_access_blocked_until_onboarding_and_mfa_complete():
    def handler(sql, params):
        if "FROM public.customer_portal_membership AS membership" in sql:
            if "onboarding_status" in sql:
                return _FakeResult(
                    rows=[
                        {
                            "onboarding_status": "PENDING_MFA",
                            "mfa_required": True,
                            "mfa_verified_at": None,
                            "email_verified_at": "2027-01-01T00:00:00Z",
                            "phone_verified_at": "2027-01-01T00:00:00Z",
                            "primary_email": "buyer@acme.in",
                            "primary_phone": "+919820123456",
                        }
                    ]
                )
            return _FakeResult(rows=[(uuid4(), None)])
        return _FakeResult(rows=[])

    _, client, headers, _, _, _ = _make_app(handler, principal="customer")
    blocked = client.get("/api/v1/portal/catalogue", headers=headers)
    assert blocked.status_code == 403
    assert "onboarding incomplete" in blocked.get_data(as_text=True).lower()


def test_staff_invitation_stores_only_sha256_hash_and_returns_token_once():
    acct_id, ident_id = uuid4(), uuid4()
    stored: dict = {}

    def handler(sql, params):
        if "SELECT customer_account_id, customer_identity_id" in sql:
            return _FakeResult(
                rows=[
                    {
                        "customer_account_id": acct_id,
                        "customer_identity_id": ident_id,
                        "account_status": "ACTIVE",
                    }
                ]
            )
        if "INSERT INTO public.customer_portal_invitation" in sql:
            stored.update(params)
            return _FakeResult(scalar=1)
        return _FakeResult(rows=[])

    _, client, headers, _, _, _ = _make_app(handler)
    resp = client.post(
        f"/api/v1/customers/{acct_id}/portal-invitations",
        headers=headers,
        json={"expires_hours": 48},
    )
    assert resp.status_code == 201
    data = resp.get_json()
    raw = data["claim_token"]
    assert stored["token_hash"] == hash_invite_token(raw)
    assert raw != stored["token_hash"]


def test_token_generation_is_unique_and_hashed():
    t1, t2 = generate_invite_token(), generate_invite_token()
    assert t1 != t2
    assert len(hash_invite_token(t1)) == 64


# ---------------------------------------------------------------------------
# 4. SQL migration integrity checks
# ---------------------------------------------------------------------------


def test_onboarding_sql_preserves_nullable_contacts_and_enforces_security():
    sql = ONBOARDING_SQL.read_text(encoding="utf-8")
    # Never adds NOT NULL on customer_contact.email or phone.
    assert "SET NOT NULL" not in sql.upper()
    assert "customer_contact_email_not_dummy_check" in sql
    assert "customer_contact_phone_not_dummy_check" in sql
    assert "customer_portal_invitation" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "loomstack_internal_company_ok" in sql
    assert "claim_customer_portal_invitation" in sql
    assert "mfa_required" in sql
    assert "onboarding_status" in sql
