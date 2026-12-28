"""Sign transaction context for database-side verification.

The matching verifier and protected key storage must be installed in PostgreSQL
before these claims provide an RLS security boundary. The key is supplied only by
deployment configuration and is never included in the signed payload.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

CONTEXT_TTL_SECONDS = 120
CONTEXT_VERSION = 1


@dataclass(frozen=True)
class SignedTransactionContext:
    payload: str
    signature: str


def decode_signing_key(encoded: str) -> bytes:
    try:
        key = base64.b64decode(encoded, altchars=b"-_", validate=True)
    except (ValueError, base64.binascii.Error):
        raise ValueError("DATABASE_CONTEXT_SIGNING_KEY must be URL-safe base64.") from None
    if len(key) < 32:
        raise ValueError("DATABASE_CONTEXT_SIGNING_KEY must decode to at least 32 bytes.")
    return key


def sign_transaction_context(
    encoded_key: str,
    *,
    user_id: str,
    tenant_id: str | None,
    company_id: str,
    customer_account_id: str | None,
    principal_type: str,
    backend_pid: int,
    now: int | None = None,
) -> SignedTransactionContext:
    key = decode_signing_key(encoded_key)
    issued_at = int(time.time()) if now is None else int(now)
    claims: dict[str, Any] = {
        "v": CONTEXT_VERSION,
        "user_id": user_id,
        "tenant_id": tenant_id or "",
        "company_id": company_id,
        "customer_account_id": customer_account_id or "",
        "principal_type": principal_type,
        "backend_pid": int(backend_pid),
        "issued_at": issued_at,
        "expires_at": issued_at + CONTEXT_TTL_SECONDS,
        "nonce": secrets.token_urlsafe(18),
    }
    payload = json.dumps(claims, sort_keys=True, separators=(",", ":"))
    signature = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return SignedTransactionContext(payload=payload, signature=signature)


def verify_transaction_context(
    encoded_key: str,
    *,
    payload: str,
    signature: str,
    backend_pid: int,
    settings: dict[str, str | None],
    now: int | None = None,
) -> bool:
    try:
        key = decode_signing_key(encoded_key)
        expected = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return False
        claims = json.loads(payload)
        current = int(time.time()) if now is None else int(now)
        issued_at = int(claims["issued_at"])
        expires_at = int(claims["expires_at"])
        if (
            claims["v"] != CONTEXT_VERSION
            or int(claims["backend_pid"]) != int(backend_pid)
            or issued_at > current + 5
            or expires_at <= current
            or expires_at - issued_at > CONTEXT_TTL_SECONDS
            or not claims.get("nonce")
        ):
            return False
        for name in (
            "user_id",
            "tenant_id",
            "company_id",
            "customer_account_id",
            "principal_type",
        ):
            if str(claims.get(name, "")) != str(settings.get(f"loomstack.{name}") or ""):
                return False
        return True
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False


def apply_signed_transaction_context(
    connection: Any,
    encoded_key: str,
    *,
    user_id: str,
    tenant_id: str | None,
    company_id: str,
    customer_account_id: str | None = None,
    principal_type: str = "internal",
) -> SignedTransactionContext:
    """Sign and apply transaction-local LoomStack context settings on one connection."""
    from sqlalchemy import text

    backend_pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
    signed = sign_transaction_context(
        encoded_key,
        user_id=user_id,
        tenant_id=tenant_id,
        company_id=company_id,
        customer_account_id=customer_account_id,
        principal_type=principal_type,
        backend_pid=backend_pid,
    )
    settings = {
        "loomstack.user_id": user_id,
        "loomstack.tenant_id": tenant_id or "",
        "loomstack.company_id": company_id,
        "loomstack.customer_account_id": customer_account_id or "",
        "loomstack.principal_type": principal_type,
        "loomstack.context_payload": signed.payload,
        "loomstack.context_signature": signed.signature,
    }
    for setting, value in settings.items():
        connection.execute(
            text("SELECT set_config(:setting, :value, true)"),
            {"setting": setting, "value": value},
        )
    return signed
