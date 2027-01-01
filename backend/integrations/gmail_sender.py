"""Live Gmail API sending provider (separate from gmail.readonly ingestion).

Security guarantees:
  - Uses ONLY the https://www.googleapis.com/auth/gmail.send scope.
  - NEVER launches interactive OAuth (no InstalledAppFlow / browser prompts).
  - Performs automatic OAuth token refresh using the stored refresh token and
    persists refreshed credentials atomically with restrictive permissions.
  - Enforces bounded HTTP timeouts and bounded retries for transient errors only.
  - Sanitizes all exceptions so OAuth tokens, client secrets, and email contents
    are NEVER leaked in logs or API responses.
  - Supports per-company authorized sender accounts.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

logger = logging.getLogger(__name__)

GMAIL_SEND_SCOPES = ["https://www.googleapis.com/auth/gmail.send"]
BACKEND_ROOT = Path(__file__).resolve().parents[1]
_TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


class GmailSenderError(RuntimeError):
    """Sanitized exception raised when Gmail sending fails or is misconfigured."""

    def __init__(self, code: str, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class GmailSendResult:
    provider: str
    mode: str  # 'LIVE'
    status: str  # 'SENT'
    message_id: str
    thread_id: str | None
    sender_email: str
    idempotency_key: str


def _resolve_path(raw: str) -> Path:
    path = Path(str(raw).strip())
    if path.is_absolute():
        return path
    return (BACKEND_ROOT / path).resolve()


def _parse_company_senders(config: Any) -> dict[str, dict[str, str]]:
    raw = str(config.get("GMAIL_COMPANY_SENDERS_JSON", "") or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Invalid GMAIL_COMPANY_SENDERS_JSON ignored.")
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for key, val in parsed.items():
        if isinstance(val, dict) and val.get("email"):
            out[str(key).strip().upper()] = {
                "email": str(val["email"]).strip().lower(),
                "name": str(val.get("name", "")).strip(),
                "token_file": str(val.get("token_file", "")).strip(),
            }
    return out


def resolve_sender_profile(
    config: Any,
    *,
    company_code: str | None = None,
    company_id: str | None = None,
) -> dict[str, str]:
    """Return authorized sender email, display name, and token file path."""
    default_email = str(config.get("GMAIL_SENDER_EMAIL", "") or "").strip().lower()
    default_name = str(config.get("GMAIL_SENDER_NAME", "LoomStack ERP") or "LoomStack ERP").strip()
    default_token = str(config.get("GMAIL_SEND_TOKEN_FILE", "") or "").strip()

    company_map = _parse_company_senders(config)
    for lookup in (company_code, company_id):
        if lookup and str(lookup).strip().upper() in company_map:
            entry = company_map[str(lookup).strip().upper()]
            return {
                "email": entry["email"],
                "name": entry.get("name") or default_name,
                "token_file": entry.get("token_file") or default_token,
            }
    return {
        "email": default_email,
        "name": default_name,
        "token_file": default_token,
    }


def gmail_sender_readiness(
    config: Any,
    *,
    company_code: str | None = None,
    company_id: str | None = None,
) -> dict[str, Any]:
    """Report honest Gmail sending readiness without exposing secret values."""
    profile = resolve_sender_profile(config, company_code=company_code, company_id=company_id)
    token_raw = profile["token_file"]
    sender_email = profile["email"]

    if not token_raw:
        return {
            "configured": False,
            "mode": "SANDBOX",
            "status": "NOT_CONFIGURED",
            "provider": "gmail-api",
            "sender_email": sender_email or None,
            "scope": GMAIL_SEND_SCOPES[0],
            "has_refresh_token": False,
        }

    token_path = _resolve_path(token_raw)
    if not token_path.is_file():
        return {
            "configured": False,
            "mode": "SANDBOX",
            "status": "TOKEN_FILE_MISSING",
            "provider": "gmail-api",
            "sender_email": sender_email or None,
            "scope": GMAIL_SEND_SCOPES[0],
            "has_refresh_token": False,
        }

    try:
        meta = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "configured": False,
            "mode": "SANDBOX",
            "status": "TOKEN_FILE_INVALID",
            "provider": "gmail-api",
            "sender_email": sender_email or None,
            "scope": GMAIL_SEND_SCOPES[0],
            "has_refresh_token": False,
        }

    scopes = meta.get("scopes") or []
    has_send_scope = GMAIL_SEND_SCOPES[0] in scopes
    has_refresh = bool(meta.get("refresh_token"))
    configured = bool(sender_email and has_send_scope and (has_refresh or meta.get("token")))
    return {
        "configured": configured,
        "mode": "LIVE" if configured else "SANDBOX",
        "status": "READY" if configured else "SCOPE_OR_SENDER_MISSING",
        "provider": "gmail-api",
        "sender_email": sender_email or None,
        "scope": GMAIL_SEND_SCOPES[0],
        "has_refresh_token": has_refresh,
    }


def _atomic_write_token(token_path: Path, payload: str) -> None:
    token_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".gmail_tok_", dir=str(token_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, token_path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def load_gmail_send_credentials(
    token_file: str | Path,
    *,
    request_factory: Callable[[], Any] | None = None,
    credentials_loader: Callable[..., Any] | None = None,
):
    """Load & refresh gmail.send OAuth credentials without interactive browser flow."""
    token_path = _resolve_path(str(token_file))
    if not token_path.is_file():
        raise GmailSenderError(
            "GMAIL_SEND_NOT_CONFIGURED",
            "Email sending credentials are not configured.",
            status_code=503,
        )

    loader = credentials_loader or Credentials.from_authorized_user_file
    try:
        creds = loader(str(token_path), GMAIL_SEND_SCOPES)
    except Exception as exc:
        raise GmailSenderError(
            "GMAIL_SEND_CREDENTIALS_INVALID",
            "Email sending credentials could not be loaded.",
            status_code=503,
        ) from exc

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            req = request_factory() if request_factory else Request()
            try:
                creds.refresh(req)
            except Exception as exc:
                raise GmailSenderError(
                    "GMAIL_SEND_OAUTH_EXPIRED",
                    "Email sending authorization expired and could not be refreshed.",
                    status_code=503,
                ) from exc
            try:
                _atomic_write_token(token_path, creds.to_json())
            except Exception:
                # Non-fatal if refreshed in-memory token succeeds for this send.
                logger.warning("Failed to persist refreshed Gmail send token.")
        else:
            raise GmailSenderError(
                "GMAIL_SEND_AUTH_REQUIRED",
                "Email sending requires valid pre-authorized OAuth credentials.",
                status_code=503,
            )

    return creds


def build_gmail_send_service(
    creds,
    *,
    timeout_seconds: float = 15.0,
    service_builder: Callable[..., Any] | None = None,
):
    if service_builder is not None:
        return service_builder("gmail", "v1", credentials=creds, cache_discovery=False)

    import google_auth_httplib2
    import httplib2
    from googleapiclient.discovery import build

    authed_http = google_auth_httplib2.AuthorizedHttp(
        creds,
        http=httplib2.Http(timeout=max(3.0, min(timeout_seconds, 60.0))),
    )
    return build("gmail", "v1", http=authed_http, cache_discovery=False)


def build_mime_message(
    *,
    sender_email: str,
    sender_name: str,
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    reply_to: str | None = None,
) -> str:
    msg = EmailMessage()
    clean_subject = " ".join(str(subject).splitlines()).strip()[:200]
    msg["From"] = formataddr((sender_name, sender_email))
    msg["To"] = recipient_email.strip()
    msg["Subject"] = clean_subject
    msg["Message-ID"] = make_msgid(
        domain=sender_email.split("@")[-1] if "@" in sender_email else None
    )
    if reply_to:
        msg["Reply-To"] = reply_to.strip()

    msg.set_content(text_body, subtype="plain", charset="utf-8")
    if html_body:
        msg.add_alternative(html_body, subtype="html", charset="utf-8")

    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def _extract_http_status(exc: Exception) -> int | None:
    resp = getattr(exc, "resp", None)
    if resp is not None:
        status = getattr(resp, "status", None)
        if isinstance(status, int):
            return status
        try:
            return int(status)
        except (TypeError, ValueError):
            return None
    return None


def send_gmail_email(
    *,
    config: Any,
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    idempotency_key: str,
    company_code: str | None = None,
    company_id: str | None = None,
    reply_to: str | None = None,
    service: Any | None = None,
    service_builder: Callable[..., Any] | None = None,
    request_factory: Callable[[], Any] | None = None,
    credentials_loader: Callable[..., Any] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> GmailSendResult:
    """Send one email via Gmail API users.messages.send with bounded retries & timeouts."""
    recipient = str(recipient_email or "").strip().lower()
    if not recipient or "@" not in recipient or "\n" in recipient or "\r" in recipient:
        raise GmailSenderError(
            "GMAIL_INVALID_RECIPIENT",
            "A valid recipient email address is required.",
            status_code=400,
        )

    profile = resolve_sender_profile(config, company_code=company_code, company_id=company_id)
    sender_email = profile["email"]
    sender_name = profile["name"]
    if not sender_email or "@" not in sender_email:
        raise GmailSenderError(
            "GMAIL_SENDER_NOT_CONFIGURED",
            "Official sender email address is not configured.",
            status_code=503,
        )

    timeout_seconds = float(config.get("GMAIL_SEND_TIMEOUT_SECONDS", 15))
    max_retries = max(0, min(int(config.get("GMAIL_SEND_MAX_RETRIES", 2)), 4))

    raw_b64 = build_mime_message(
        sender_email=sender_email,
        sender_name=sender_name,
        recipient_email=recipient,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        reply_to=reply_to or sender_email,
    )

    if service is None:
        creds = load_gmail_send_credentials(
            profile["token_file"],
            request_factory=request_factory,
            credentials_loader=credentials_loader,
        )
        service = build_gmail_send_service(
            creds,
            timeout_seconds=timeout_seconds,
            service_builder=service_builder,
        )

    last_code = "GMAIL_SEND_FAILED"
    last_message = "Email delivery failed temporarily. Please try again."

    for attempt in range(max_retries + 1):
        try:
            response = (
                service.users()
                .messages()
                .send(userId="me", body={"raw": raw_b64})
                .execute()
            )
            msg_id = str((response or {}).get("id") or "").strip()
            thread_id = str((response or {}).get("threadId") or "").strip() or None
            if not msg_id:
                raise GmailSenderError(
                    "GMAIL_EMPTY_RESPONSE",
                    "Email provider did not return a message identifier.",
                )
            return GmailSendResult(
                provider="gmail-api",
                mode="LIVE",
                status="SENT",
                message_id=msg_id,
                thread_id=thread_id,
                sender_email=sender_email,
                idempotency_key=idempotency_key,
            )
        except GmailSenderError:
            raise
        except TimeoutError:
            last_code = "GMAIL_TIMEOUT"
            last_message = "Email provider timed out."
        except Exception as exc:
            status = _extract_http_status(exc)
            if status in _TRANSIENT_HTTP_STATUSES:
                last_code = f"GMAIL_HTTP_{status}"
                last_message = "Email provider is temporarily unavailable."
            elif status in {401, 403}:
                raise GmailSenderError(
                    "GMAIL_AUTH_REJECTED",
                    "Email sending authorization was rejected by the provider.",
                    status_code=503,
                ) from exc
            elif status is not None and 400 <= status < 500:
                raise GmailSenderError(
                    f"GMAIL_HTTP_{status}",
                    "Email could not be accepted by the provider.",
                    status_code=502,
                ) from exc
            else:
                last_code = "GMAIL_NETWORK_ERROR"
                last_message = "Email delivery encountered a network error."

        if attempt < max_retries:
            sleep_fn(0.4 * (2**attempt))

    raise GmailSenderError(last_code, last_message, status_code=502)
