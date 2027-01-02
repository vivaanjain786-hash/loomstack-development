"""Meta WhatsApp Cloud API senders (mill alerts + official Authentication OTP templates).

Authentication OTP payload matches Meta WhatsApp Cloud API v25.0 specification:
  - Uses template category AUTHENTICATION with Copy Code button.
  - Passes the 6-digit OTP in BOTH `body` AND `button` (`sub_type: "url"`, `index: "0"`).
  - Never logs or leaks WHATSAPP_ACCESS_TOKEN or OTP codes.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from typing import Any

import requests

_VERSION_RE = re.compile(r"(v\d+\.\d+)")
_OTP_RE = re.compile(r"^\d{6}$")
_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
_DUMMY_PHONES = frozenset(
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


class WhatsAppProviderError(RuntimeError):
    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        retryable: bool = False,
        code: str = "WHATSAPP_ERROR",
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.code = code


def normalize_graph_api_version(raw: str | None) -> str:
    """Extract canonical Graph API version (e.g. 'v25.0'), even if given a full endpoint URL."""
    match = _VERSION_RE.search(str(raw or "").strip())
    return match.group(1) if match else "v25.0"


def normalize_whatsapp_recipient(phone_raw: str | None) -> tuple[str, str]:
    """Validate and return (e164_with_plus, meta_digits_only) for a mobile number."""
    raw = str(phone_raw or "").strip()
    digits = re.sub(r"[^0-9]", "", raw)
    if len(digits) == 10:
        digits = f"91{digits}"
    if not (10 <= len(digits) <= 15):
        raise WhatsAppProviderError(
            "Mobile number must be in valid E.164 format (10 to 15 digits).",
            status_code=400,
            code="INVALID_PHONE",
        )
    core = digits[-10:]
    if core in _DUMMY_PHONES or len(set(core)) == 1:
        raise WhatsAppProviderError(
            "Dummy or placeholder mobile numbers are not allowed.",
            status_code=400,
            code="INVALID_PHONE",
        )
    return f"+{digits}", digits


def _read_whatsapp_settings(config: Any | None) -> dict[str, Any]:
    def _get(key: str, default: str = "") -> str:
        if config is None:
            return os.getenv(key, default).strip()
        return str(config.get(key, default) or "").strip()

    raw_version = _get("WHATSAPP_GRAPH_API_VERSION") or _get("WHATSAPP_API_VERSION") or "v25.0"
    version = normalize_graph_api_version(raw_version)
    timeout_raw = (
        os.getenv("WHATSAPP_TIMEOUT_SECONDS", "15")
        if config is None
        else config.get("WHATSAPP_TIMEOUT_SECONDS", 15)
    )
    retries_raw = (
        os.getenv("WHATSAPP_MAX_RETRIES", "2")
        if config is None
        else config.get("WHATSAPP_MAX_RETRIES", 2)
    )
    return {
        "access_token": _get("WHATSAPP_ACCESS_TOKEN"),
        "phone_number_id": _get("WHATSAPP_PHONE_NUMBER_ID"),
        "business_account_id": _get("WHATSAPP_BUSINESS_ACCOUNT_ID"),
        "recipient_number": _get("WHATSAPP_RECIPIENT_NUMBER"),
        "version": version,
        "template_name": _get("WHATSAPP_TEMPLATE_NAME", "loomstack_verification_otp"),
        "template_language": _get("WHATSAPP_TEMPLATE_LANGUAGE", "en_US"),
        "timeout_seconds": max(3.0, min(float(timeout_raw or 15), 30.0)),
        "max_retries": max(0, min(int(retries_raw if retries_raw is not None else 2), 3)),
    }


def whatsapp_otp_readiness(config: Any | None = None) -> dict[str, Any]:
    """Return honest live readiness metadata without ever exposing the access token."""
    s = _read_whatsapp_settings(config)
    configured = bool(
        s["access_token"]
        and s["phone_number_id"]
        and s["template_name"]
        and s["template_language"]
    )
    return {
        "configured": configured,
        "mode": "LIVE" if configured else "SANDBOX",
        "status": "READY" if configured else "NOT_CONFIGURED",
        "provider": "whatsapp-cloud-api",
        "graph_api_version": s["version"],
        "phone_number_id": s["phone_number_id"] or None,
        "business_account_id": s["business_account_id"] or None,
        "template_name": s["template_name"] or None,
        "template_language": s["template_language"] or None,
    }


def build_authentication_otp_payload(
    *,
    to_digits: str,
    otp_code: str,
    template_name: str,
    language_code: str,
) -> dict[str, Any]:
    """Build Meta's official Authentication Template (Copy Code) payload.

    Meta requires the OTP in BOTH the body parameter AND button parameter
    with `sub_type: "url"` and `index: "0"`.
    """
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_digits,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language_code},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": otp_code}],
                },
                {
                    "type": "button",
                    "sub_type": "url",
                    "index": "0",
                    "parameters": [{"type": "text", "text": otp_code}],
                },
            ],
        },
    }


def _sanitize_meta_error(body: Any, status_code: int) -> tuple[str, str]:
    err = body.get("error", {}) if isinstance(body, dict) else {}
    code = err.get("code") if isinstance(err, dict) else None
    if code == 190 or status_code == 401:
        return "WHATSAPP_AUTH_FAILED", "WhatsApp access token is invalid or expired."
    if code == 131030:
        return (
            "WHATSAPP_RECIPIENT_NOT_ALLOWED",
            "Recipient number is not allowed in the current WhatsApp test mode.",
        )
    if code in {132000, 132001, 132018}:
        return (
            "WHATSAPP_TEMPLATE_ERROR",
            "WhatsApp verification template is not ready or parameters do not match.",
        )
    if status_code == 429 or code == 130429:
        return "WHATSAPP_RATE_LIMITED", "WhatsApp rate limit reached. Please retry shortly."
    if status_code >= 500:
        return "WHATSAPP_UNAVAILABLE", "WhatsApp service is temporarily unavailable."
    msg = err.get("message") if isinstance(err, dict) else None
    if msg and "EAA" not in str(msg) and len(str(msg)) < 180:
        return f"WHATSAPP_HTTP_{status_code}", str(msg)
    return f"WHATSAPP_HTTP_{status_code}", f"WhatsApp delivery failed (HTTP {status_code})."


def send_whatsapp_otp_template(
    *,
    recipient_phone: str,
    otp_code: str,
    config: Any | None = None,
    session: Any | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Send a 6-digit OTP via Meta WhatsApp Cloud API authentication template."""
    cleaned_otp = str(otp_code or "").strip()
    if not _OTP_RE.match(cleaned_otp):
        raise WhatsAppProviderError(
            "OTP must be exactly 6 digits.",
            status_code=400,
            code="INVALID_OTP",
        )

    e164, to_digits = normalize_whatsapp_recipient(recipient_phone)
    s = _read_whatsapp_settings(config)
    missing = [
        name
        for name, val in (
            ("WHATSAPP_ACCESS_TOKEN", s["access_token"]),
            ("WHATSAPP_PHONE_NUMBER_ID", s["phone_number_id"]),
            ("WHATSAPP_TEMPLATE_NAME", s["template_name"]),
        )
        if not val
    ]
    if missing:
        raise WhatsAppProviderError(
            f"WhatsApp OTP provider is not configured ({', '.join(missing)}).",
            status_code=503,
            code="WHATSAPP_NOT_CONFIGURED",
        )

    url = f"https://graph.facebook.com/{s['version']}/{s['phone_number_id']}/messages"
    payload = build_authentication_otp_payload(
        to_digits=to_digits,
        otp_code=cleaned_otp,
        template_name=s["template_name"],
        language_code=s["template_language"],
    )
    http = session or requests
    last_err: WhatsAppProviderError | None = None

    for attempt in range(s["max_retries"] + 1):
        try:
            response = http.post(
                url,
                headers={
                    "Authorization": f"Bearer {s['access_token']}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=s["timeout_seconds"],
            )
        except requests.Timeout:
            last_err = WhatsAppProviderError(
                "WhatsApp provider timed out. Please try again.",
                status_code=504,
                retryable=True,
                code="WHATSAPP_TIMEOUT",
            )
        except requests.RequestException:
            last_err = WhatsAppProviderError(
                "Unable to reach WhatsApp provider right now.",
                status_code=502,
                retryable=True,
                code="WHATSAPP_NETWORK_ERROR",
            )
        else:
            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.status_code >= 400:
                err_code, err_msg = _sanitize_meta_error(body, response.status_code)
                retryable = response.status_code in _TRANSIENT_STATUSES
                last_err = WhatsAppProviderError(
                    err_msg,
                    status_code=response.status_code,
                    retryable=retryable,
                    code=err_code,
                )
                if not retryable:
                    raise last_err
            else:
                messages = body.get("messages", []) if isinstance(body, dict) else []
                msg_id = str(messages[0].get("id", "")).strip() if messages else ""
                if not msg_id:
                    raise WhatsAppProviderError(
                        "Meta did not return a WhatsApp message ID.",
                        status_code=502,
                        code="WHATSAPP_EMPTY_RESPONSE",
                    )
                return {
                    "provider": "whatsapp-cloud-api",
                    "mode": "LIVE",
                    "status": "SENT",
                    "message_id": msg_id,
                    "recipient_e164": e164,
                }

        if attempt < s["max_retries"]:
            sleep_fn(0.4 * (2**attempt))

    raise last_err or WhatsAppProviderError(
        "WhatsApp OTP delivery failed.",
        status_code=502,
        code="WHATSAPP_ERROR",
    )


def send_whatsapp_notification(data: dict[str, Any], config: Any | None = None, session=None):
    s = _read_whatsapp_settings(config)
    missing = [
        name
        for name, value in (
            ("WHATSAPP_ACCESS_TOKEN", s["access_token"]),
            ("WHATSAPP_PHONE_NUMBER_ID", s["phone_number_id"]),
            ("WHATSAPP_RECIPIENT_NUMBER", s["recipient_number"]),
            ("WHATSAPP_TEMPLATE_NAME", s["template_name"]),
        )
        if not value
    ]
    if missing:
        raise WhatsAppProviderError(
            f"WhatsApp configuration missing: {', '.join(missing)}",
            retryable=False,
        )

    url = f"https://graph.facebook.com/{s['version']}/{s['phone_number_id']}/messages"
    details = (
        f"Order reference: {data.get('order_reference') or 'Not identified'}; "
        f"Delivery date: {data.get('delivery_date') or 'Not identified'}"
    )
    parameters = [
        data["mill"],
        data["sender"][:100],
        data["subject"][:150],
        details[:500],
        data["received_at"][:50],
    ]
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": s["recipient_number"],
        "type": "template",
        "template": {
            "name": s["template_name"],
            "language": {"code": s["template_language"]},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": value} for value in parameters],
                }
            ],
        },
    }

    http = session or requests
    response = http.post(
        url,
        headers={
            "Authorization": f"Bearer {s['access_token']}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=20,
    )
    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text}
    if response.status_code >= 400:
        err_code, err_msg = _sanitize_meta_error(body, response.status_code)
        retryable = response.status_code in _TRANSIENT_STATUSES
        raise WhatsAppProviderError(
            err_msg,
            status_code=response.status_code,
            retryable=retryable,
            code=err_code,
        )
    messages = body.get("messages", []) if isinstance(body, dict) else []
    if not messages or not messages[0].get("id"):
        raise WhatsAppProviderError("Meta did not return a WhatsApp message ID")
    return body
