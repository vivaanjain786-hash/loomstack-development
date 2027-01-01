"""Domain validation and cryptographic helpers for customer master & portal onboarding."""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_DUMMY_EMAIL_VALUES = frozenset(
    {
        "none",
        "na",
        "n/a",
        "null",
        "-",
        "--",
        "nil",
        "unknown",
        "dummy",
        "test@test.com",
        "dummy@example.com",
        "unknown@example.com",
        "placeholder@example.com",
        "noreply@example.com",
        "noemail@example.com",
        "na@na.com",
        "a@b.com",
    }
)
_DUMMY_EMAIL_LOCAL_PREFIXES = ("dummy", "placeholder", "noemail", "noreply", "fake", "unknown")
_DUMMY_PHONE_DIGITS = frozenset(
    {
        "0000000000",
        "1111111111",
        "2222222222",
        "3333333333",
        "4444444444",
        "5555555555",
        "6666666666",
        "7777777777",
        "8888888888",
        "9999999999",
        "1234567890",
        "0123456789",
        "9876543210",
    }
)
_BLANK_PLACEHOLDERS = frozenset({"", "none", "null", "nil", "n/a", "na", "-", "--"})
_PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def normalize_optional_email(raw: Any) -> str | None:
    """Return normalized email, None when missing/blank, or raise ValueError on invalid/dummy."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("email must be a string")
    value = str(raw).strip().lower()
    if value == "":
        return None
    if value in _DUMMY_EMAIL_VALUES or value in _BLANK_PLACEHOLDERS:
        raise ValueError("Dummy or placeholder email addresses are not allowed")
    if not _EMAIL_RE.match(value):
        raise ValueError("Invalid email address format")
    local, domain = value.split("@", 1)
    if domain in {"example.com", "example.org", "example.net", "test.com", "invalid"}:
        if local in _DUMMY_EMAIL_LOCAL_PREFIXES or local in {"test", "user", "na", "none"}:
            raise ValueError("Dummy or placeholder email addresses are not allowed")
    if len(value) > 254:
        raise ValueError("Email address exceeds maximum length")
    return value


def normalize_optional_phone(raw: Any) -> str | None:
    """Return E.164 phone, None when missing/blank, or raise ValueError on invalid/dummy."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("phone must be a string")
    value = str(raw).strip()
    if value == "":
        return None
    if value.lower() in _BLANK_PLACEHOLDERS:
        raise ValueError("Dummy or placeholder phone numbers are not allowed")
    digits = re.sub(r"[^0-9]", "", value)
    if len(digits) == 10:
        normalized = f"+91{digits}"
        core_digits = digits
    elif value.startswith("+") and 10 <= len(digits) <= 15:
        normalized = f"+{digits}"
        core_digits = digits[-10:]
    elif len(digits) == 12 and digits.startswith("91"):
        normalized = f"+{digits}"
        core_digits = digits[-10:]
    else:
        raise ValueError("Primary mobile number must contain 10 to 15 digits")
    if core_digits in _DUMMY_PHONE_DIGITS or len(set(core_digits)) == 1:
        raise ValueError("Dummy or placeholder phone numbers are not allowed")
    return normalized


def normalize_pan_gstin(pan_raw: Any, gstin_raw: Any) -> tuple[str | None, str | None]:
    """Validate optional PAN/GSTIN while preserving requirement that at least one is present."""
    pan = str(pan_raw).strip().upper() if pan_raw is not None else ""
    gstin = str(gstin_raw).strip().upper() if gstin_raw is not None else ""
    pan_val = pan or None
    gstin_val = gstin or None
    if pan_val is not None and not _PAN_RE.match(pan_val):
        raise ValueError("Invalid PAN format")
    if gstin_val is not None and not _GSTIN_RE.match(gstin_val):
        raise ValueError("Invalid GSTIN format")
    if pan_val is None and gstin_val is None:
        raise ValueError("At least one of PAN or GSTIN is required for customer identity")
    return pan_val, gstin_val


def require_onboarding_contacts(email_raw: Any, phone_raw: Any) -> tuple[str, str]:
    """At first portal sign-in/onboarding, BOTH valid email and mobile number are mandatory."""
    email = normalize_optional_email(email_raw)
    phone = normalize_optional_phone(phone_raw)
    if not email:
        raise ValueError("A valid email address is required for customer portal onboarding")
    if not phone:
        raise ValueError("A valid primary mobile number is required for customer portal onboarding")
    return email, phone


def generate_invite_token() -> str:
    """Generate a high-entropy single-use invitation claim token."""
    return secrets.token_urlsafe(32)


def hash_invite_token(raw_token: str) -> str:
    """Hash invitation claim token with SHA-256 (only hash is stored in the database)."""
    cleaned = str(raw_token or "").strip()
    if len(cleaned) < 20:
        raise ValueError("Invalid invitation claim token")
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def evaluate_onboarding_state(
    *,
    primary_email: str | None,
    primary_phone: str | None,
    email_verified_at: Any,
    phone_verified_at: Any,
    mfa_required: bool,
    mfa_verified_at: Any,
) -> dict[str, Any]:
    """Compute canonical onboarding status enforcing contacts, verification, and MFA."""
    has_email = False
    has_phone = False
    try:
        has_email = normalize_optional_email(primary_email) is not None
    except ValueError:
        has_email = False
    try:
        has_phone = normalize_optional_phone(primary_phone) is not None
    except ValueError:
        has_phone = False

    requires_contact_capture = not (has_email and has_phone)
    requires_email_verification = email_verified_at is None
    requires_phone_verification = phone_verified_at is None
    requires_mfa = bool(mfa_required) and mfa_verified_at is None

    if requires_contact_capture:
        status = "PENDING_CONTACT_VERIFICATION"
    elif requires_email_verification or requires_phone_verification:
        status = "PENDING_VERIFICATION"
    elif requires_mfa:
        status = "PENDING_MFA"
    else:
        status = "COMPLETE"

    return {
        "onboarding_status": status,
        "onboarding_complete": status == "COMPLETE",
        "requires_contact_capture": requires_contact_capture,
        "requires_email_verification": requires_email_verification,
        "requires_phone_verification": requires_phone_verification,
        "requires_mfa": requires_mfa,
    }
