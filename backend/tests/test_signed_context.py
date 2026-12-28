import base64
import json

import pytest

from app.security.signed_context import (
    CONTEXT_TTL_SECONDS,
    decode_signing_key,
    sign_transaction_context,
    verify_transaction_context,
)

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
CLAIMS = {
    "user_id": "b400a936-9b67-4461-a16a-f60c6384f916",
    "tenant_id": "99a09a3e-5678-4ed8-8042-2353c04a195f",
    "company_id": "b1717898-6863-469e-99ae-f4f1c91111a4",
    "customer_account_id": "98ee7832-4c33-4d24-8ff5-8dad0717d652",
    "principal_type": "customer",
}


def signed_context(now=1_800_000_000):
    signed = sign_transaction_context(KEY, **CLAIMS, backend_pid=321, now=now)
    settings = {f"loomstack.{name}": value for name, value in CLAIMS.items()}
    return signed, settings


def test_signed_transaction_context_verifies_matching_claims_and_backend_pid():
    signed, settings = signed_context()

    assert verify_transaction_context(
        KEY,
        payload=signed.payload,
        signature=signed.signature,
        backend_pid=321,
        settings=settings,
        now=1_800_000_001,
    )


@pytest.mark.parametrize(
    ("changed_setting", "changed_value"),
    [
        ("loomstack.user_id", "00000000-0000-0000-0000-000000000001"),
        ("loomstack.company_id", "00000000-0000-0000-0000-000000000002"),
        ("loomstack.customer_account_id", "00000000-0000-0000-0000-000000000003"),
    ],
)
def test_signed_context_rejects_forged_guc_values(changed_setting, changed_value):
    signed, settings = signed_context()
    settings[changed_setting] = changed_value

    assert not verify_transaction_context(
        KEY,
        payload=signed.payload,
        signature=signed.signature,
        backend_pid=321,
        settings=settings,
        now=1_800_000_001,
    )


def test_signed_context_rejects_modified_payload_and_wrong_backend():
    signed, settings = signed_context()
    claims = json.loads(signed.payload)
    claims["company_id"] = "00000000-0000-0000-0000-000000000002"
    modified_payload = json.dumps(claims, sort_keys=True, separators=(",", ":"))

    assert not verify_transaction_context(
        KEY,
        payload=modified_payload,
        signature=signed.signature,
        backend_pid=321,
        settings=settings,
        now=1_800_000_001,
    )
    assert not verify_transaction_context(
        KEY,
        payload=signed.payload,
        signature=signed.signature,
        backend_pid=322,
        settings=settings,
        now=1_800_000_001,
    )


def test_signed_context_expires_and_rejects_overlong_lifetime():
    signed, settings = signed_context()

    assert not verify_transaction_context(
        KEY,
        payload=signed.payload,
        signature=signed.signature,
        backend_pid=321,
        settings=settings,
        now=1_800_000_000 + CONTEXT_TTL_SECONDS,
    )


def test_signing_key_must_be_urlsafe_base64_and_at_least_32_bytes():
    assert len(decode_signing_key(KEY)) == 32
    with pytest.raises(ValueError, match="URL-safe base64"):
        decode_signing_key("not a key!")
    with pytest.raises(ValueError, match="at least 32 bytes"):
        decode_signing_key(base64.urlsafe_b64encode(b"short").decode("ascii"))


def test_invalid_signature_is_rejected_without_raising():
    signed, settings = signed_context()

    assert not verify_transaction_context(
        KEY,
        payload=signed.payload,
        signature="00" * 32,
        backend_pid=321,
        settings=settings,
        now=1_800_000_001,
    )


def test_apply_signed_transaction_context_and_worker_helper():
    from app.security.signed_context import apply_signed_transaction_context
    from integrations.mill_notification_worker import _set_company

    captured = {}

    class FakeResult:
        def scalar_one(self):
            return 456

    class FakeConnection:
        def execute(self, statement, params=None):
            sql = str(statement)
            if "pg_backend_pid" in sql:
                return FakeResult()
            if params and "setting" in params:
                captured[params["setting"]] = params["value"]
            return FakeResult()

    conn = FakeConnection()
    signed = apply_signed_transaction_context(
        conn,
        KEY,
        user_id=CLAIMS["user_id"],
        tenant_id=CLAIMS["tenant_id"],
        company_id=CLAIMS["company_id"],
        principal_type="internal",
    )
    assert captured["loomstack.context_payload"] == signed.payload
    assert captured["loomstack.context_signature"] == signed.signature
    assert captured["loomstack.principal_type"] == "internal"

    captured.clear()
    _set_company(
        conn,
        CLAIMS["company_id"],
        {
            "DATABASE_CONTEXT_SIGNING_KEY": KEY,
            "GMAIL_SYSTEM_USER_ID": CLAIMS["user_id"],
            "GMAIL_TENANT_ID": CLAIMS["tenant_id"],
        },
    )
    assert captured["loomstack.user_id"] == CLAIMS["user_id"]
    assert captured["loomstack.company_id"] == CLAIMS["company_id"]
    assert "loomstack.context_signature" in captured
