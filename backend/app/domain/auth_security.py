"""Core cryptographic, password, OTP, TOTP MFA, and honest delivery helpers.

Security properties:
- Uses CSPRNG (`secrets`) for all tokens, OTPs, TOTP secrets, and recovery codes.
- Stores only SHA-256 hashes of opaque session tokens, action tokens, OTPs, and
  recovery codes in PostgreSQL.
- Encrypts/authenticates TOTP secrets with a key derived from runtime config
  (never hardcoded).
- Provides RFC 6238 TOTP verification with replay-safe time-step tracking.
- Never reports external email/WhatsApp/SMS delivery as sent when live provider
  credentials are absent.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote

from werkzeug.security import check_password_hash, generate_password_hash

from app.domain.integration_adapters import SandboxEmailAdapter, SandboxWhatsAppAdapter

_COMMON_WEAK_PASSWORDS = frozenset(
    {
        "password123",
        "password1234",
        "admin123456",
        "qwerty12345",
        "welcome1234",
        "loomstack123",
        "1234567890",
        "letmein1234",
        "changeme123",
    }
)
_DUMMY_PASSWORD_HASH = generate_password_hash("LoomStack-Constant-Time-Dummy!987654")


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def verify_password(stored_hash: str | None, password: str) -> bool:
    candidate_hash = stored_hash if stored_hash else _DUMMY_PASSWORD_HASH
    matched = check_password_hash(str(candidate_hash), password)
    return bool(stored_hash) and matched


def validate_password_strength(password: str) -> None:
    if not isinstance(password, str) or len(password) < 10:
        raise ValueError("Password must be at least 10 characters long.")
    if len(password) > 128:
        raise ValueError("Password must not exceed 128 characters.")
    if password.strip() != password:
        raise ValueError("Password must not start or end with spaces.")
    if password.lower() in _COMMON_WEAK_PASSWORDS:
        raise ValueError("Password is too common. Choose a stronger password.")
    has_upper = any(ch.isupper() for ch in password)
    has_lower = any(ch.islower() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    has_symbol = any(not ch.isalnum() for ch in password)
    if sum((has_upper, has_lower, has_digit, has_symbol)) < 3:
        raise ValueError(
            "Password must include at least 3 of: uppercase letters, lowercase letters, "
            "numbers, and symbols."
        )


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    cleaned = str(raw_token or "").strip()
    if len(cleaned) < 20:
        raise ValueError("Invalid token format.")
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def generate_otp_code(digits: int = 6) -> str:
    return f"{secrets.randbelow(10**digits):0{digits}d}"


def hash_otp_code(
    user_id: str,
    channel: str,
    destination: str,
    code: str,
    *,
    purpose: str = "EMAIL_VERIFY",
    secret_key: str = "",
) -> str:
    """Compute a purpose-bound keyed HMAC-SHA256 OTP digest (never stores plaintext)."""
    norm_dest = destination.strip().lower()
    norm_purpose = purpose.strip().upper()
    material = f"otp-v2:{user_id}:{norm_purpose}:{channel.upper()}:{norm_dest}:{code.strip()}"
    if secret_key:
        key = hashlib.sha256(f"loomstack-otp-key-v1:{secret_key}".encode()).digest()
        return hmac.new(key, material.encode("utf-8"), hashlib.sha256).hexdigest()
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def ip_prefix(remote_addr: str | None) -> str | None:
    if not remote_addr:
        return None
    raw = str(remote_addr).strip()
    if "." in raw:
        parts = raw.split(".")
        if len(parts) == 4:
            return ".".join(parts[:3]) + ".0/24"
    if ":" in raw:
        parts = raw.split(":")
        return ":".join(parts[:4]) + "::/64"
    return raw[:32]


# ---------------------------------------------------------------------------
# Authenticated secret protection for TOTP secrets stored in PostgreSQL
# ---------------------------------------------------------------------------


def _derive_mfa_key(master_secret: str) -> bytes:
    if not master_secret:
        raise RuntimeError("AUTH_MFA_SECRET_KEY or SECRET_KEY must be configured.")
    return hashlib.sha256(f"loomstack-totp-envelope-v1:{master_secret}".encode()).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(key, nonce + struct.pack(">I", counter), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def protect_totp_secret(secret_b32: str, master_secret: str) -> str:
    key = _derive_mfa_key(master_secret)
    nonce = secrets.token_bytes(16)
    plaintext = secret_b32.encode("utf-8")
    stream = _keystream(key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream, strict=True))
    mac = hmac.new(key, nonce + ciphertext, hashlib.sha256).hexdigest()
    nonce_b64 = base64.urlsafe_b64encode(nonce).decode()
    ct_b64 = base64.urlsafe_b64encode(ciphertext).decode()
    return f"v1:{nonce_b64}:{ct_b64}:{mac}"


def unprotect_totp_secret(envelope: str, master_secret: str) -> str:
    key = _derive_mfa_key(master_secret)
    parts = str(envelope or "").split(":")
    if len(parts) != 4 or parts[0] != "v1":
        raise ValueError("Invalid protected MFA secret envelope.")
    nonce = base64.urlsafe_b64decode(parts[1].encode())
    ciphertext = base64.urlsafe_b64decode(parts[2].encode())
    expected_mac = hmac.new(key, nonce + ciphertext, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_mac, parts[3]):
        raise ValueError("MFA secret authentication failed.")
    stream = _keystream(key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True)).decode("utf-8")


# ---------------------------------------------------------------------------
# RFC 6238 TOTP & single-use recovery codes (pure stdlib)
# ---------------------------------------------------------------------------


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _normalize_b32(secret_b32: str) -> bytes:
    cleaned = re.sub(r"\s+", "", secret_b32.upper())
    padding = "=" * ((8 - len(cleaned) % 8) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def compute_totp(secret_b32: str, time_step: int, digits: int = 6) -> str:
    key = _normalize_b32(secret_b32)
    msg = struct.pack(">Q", int(time_step))
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{code_int % (10**digits):0{digits}d}"


def verify_totp(
    secret_b32: str,
    code: str,
    *,
    period: int = 30,
    window: int = 1,
    now: float | None = None,
) -> int | None:
    cleaned = re.sub(r"\s+", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", cleaned):
        return None
    current_step = int((time.time() if now is None else now) // period)
    for delta in range(-window, window + 1):
        step = current_step + delta
        if step < 0:
            continue
        expected = compute_totp(secret_b32, step)
        if hmac.compare_digest(expected, cleaned):
            return step
    return None


def build_otpauth_uri(secret_b32: str, account_email: str, issuer: str = "LoomStack") -> str:
    label = quote(f"{issuer}:{account_email}")
    return (
        f"otpauth://totp/{label}?secret={secret_b32}"
        f"&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"
    )


def generate_recovery_codes(count: int = 8) -> tuple[list[str], list[str]]:
    raw_codes: list[str] = []
    hashes: list[str] = []
    for _ in range(count):
        raw = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        raw_codes.append(raw)
        hashes.append(hash_recovery_code(raw))
    return raw_codes, hashes


def hash_recovery_code(code: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]", "", str(code or "")).upper()
    return hashlib.sha256(f"loomstack-recovery-v1:{normalized}".encode()).hexdigest()


# ---------------------------------------------------------------------------
# Honest verification & invitation provider readiness reporting
# ---------------------------------------------------------------------------


def provider_readiness(config: Any) -> dict[str, Any]:
    from integrations.gmail_sender import gmail_sender_readiness
    from integrations.whatsapp_sender import whatsapp_otp_readiness

    email_status = gmail_sender_readiness(config)
    wa_status = whatsapp_otp_readiness(config)
    sms_live = bool(config.get("SMS_PROVIDER_API_KEY"))
    return {
        "email": {
            "configured": bool(email_status["configured"]),
            "mode": email_status["mode"],
            "status": email_status["status"],
            "provider": email_status["provider"],
            "sender_email": email_status.get("sender_email"),
            "has_refresh_token": bool(email_status.get("has_refresh_token")),
        },
        "whatsapp": {
            "configured": bool(wa_status["configured"]),
            "mode": wa_status["mode"],
            "status": wa_status["status"],
            "provider": wa_status["provider"],
            "graph_api_version": wa_status.get("graph_api_version"),
            "template_name": wa_status.get("template_name"),
            "template_language": wa_status.get("template_language"),
        },
        "sms": {
            "configured": sms_live,
            "mode": "LIVE" if sms_live else "SANDBOX",
            "status": "READY" if sms_live else "NOT_CONFIGURED",
        },
        "manual_delivery_supported": True,
    }


def dispatch_verification_message(
    *,
    channel: str,
    destination: str,
    subject: str,
    body: str,
    idempotency_key: str,
    config: Any,
    html_body: str | None = None,
    otp_code: str = "",
    company_code: str | None = None,
    company_id: str | None = None,
) -> dict[str, Any]:
    """Send verification via live Gmail API (EMAIL) or Meta WhatsApp Cloud API (PHONE).

    Never fabricates live delivery and never logs OTPs or OAuth/API credentials.
    """
    mode_setting = str(config.get("AUTH_VERIFICATION_MODE", "sandbox")).lower()
    if mode_setting == "test":
        return {
            "provider": "isolated-test-adapter",
            "mode": "TEST",
            "status": "TEST_CAPTURED",
            "external_reference": f"test-{idempotency_key[:12]}",
            "message": "Captured by isolated test adapter only.",
        }

    if channel == "EMAIL":
        from integrations.gmail_sender import (
            GmailSenderError,
            gmail_sender_readiness,
            send_gmail_email,
        )

        readiness = gmail_sender_readiness(
            config, company_code=company_code, company_id=company_id
        )
        if readiness["configured"]:
            try:
                sent = send_gmail_email(
                    config=config,
                    recipient_email=destination,
                    subject=subject,
                    text_body=body,
                    html_body=html_body,
                    idempotency_key=idempotency_key,
                    company_code=company_code,
                    company_id=company_id,
                )
                return {
                    "provider": sent.provider,
                    "mode": sent.mode,
                    "status": sent.status,
                    "external_reference": sent.message_id,
                    "sender_email": sent.sender_email,
                    "message": "Verification email sent successfully.",
                }
            except GmailSenderError as exc:
                return {
                    "provider": "gmail-api",
                    "mode": "LIVE",
                    "status": "FAILED",
                    "external_reference": None,
                    "error_code": exc.code,
                    "message": exc.message,
                }

        outcome = SandboxEmailAdapter().send(
            destination=destination,
            subject=subject,
            body=body,
            idempotency_key=idempotency_key,
        )
    else:
        from integrations.whatsapp_sender import (
            WhatsAppProviderError,
            send_whatsapp_otp_template,
            whatsapp_otp_readiness,
        )

        wa_ready = whatsapp_otp_readiness(config)
        if wa_ready["configured"] and otp_code:
            try:
                sent = send_whatsapp_otp_template(
                    recipient_phone=destination,
                    otp_code=otp_code,
                    config=config,
                )
                return {
                    "provider": sent["provider"],
                    "mode": sent["mode"],
                    "status": sent["status"],
                    "external_reference": sent["message_id"],
                    "message": "Verification code sent on WhatsApp.",
                }
            except WhatsAppProviderError as exc:
                return {
                    "provider": "whatsapp-cloud-api",
                    "mode": "LIVE",
                    "status": "FAILED",
                    "external_reference": None,
                    "error_code": exc.code,
                    "message": str(exc),
                }

        outcome = SandboxWhatsAppAdapter().send(
            destination=destination,
            subject=subject,
            body=body,
            idempotency_key=idempotency_key,
        )
    return {
        "provider": outcome.provider,
        "mode": outcome.mode,
        "status": outcome.status,
        "external_reference": outcome.external_reference,
        "message": outcome.message,
    }
