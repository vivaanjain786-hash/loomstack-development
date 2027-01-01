"""Provider interfaces and explicit sandbox adapters for external integrations.

NEVER claims external delivery, verification, or statutory submission succeeded
when running in sandbox mode or without live provider credentials.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class IntegrationOutcome:
    provider: str
    mode: str  # 'LIVE' or 'SANDBOX'
    status: str  # 'SANDBOX_QUEUED', 'NOT_CONFIGURED', 'SENT', 'FAILED'
    idempotency_key: str
    external_reference: str | None
    message: str


class NotificationProvider(Protocol):
    def send(
        self, *, destination: str, subject: str, body: str, idempotency_key: str
    ) -> IntegrationOutcome: ...


class GstVerificationProvider(Protocol):
    def verify_gstin(self, *, gstin: str, idempotency_key: str) -> IntegrationOutcome: ...


class SandboxEmailAdapter:
    provider_name = "email-sandbox"

    def send(
        self, *, destination: str, subject: str, body: str, idempotency_key: str
    ) -> IntegrationOutcome:
        configured = bool(os.getenv("SMTP_HOST") or os.getenv("GMAIL_OAUTH_CREDENTIALS"))
        ref = hashlib.sha256(f"email:{idempotency_key}:{destination}".encode()).hexdigest()[:16]
        if not configured:
            return IntegrationOutcome(
                provider=self.provider_name,
                mode="SANDBOX",
                status="NOT_CONFIGURED",
                idempotency_key=idempotency_key,
                external_reference=None,
                message="Email credentials not configured; message NOT sent externally.",
            )
        return IntegrationOutcome(
            provider=self.provider_name,
            mode="SANDBOX",
            status="SANDBOX_QUEUED",
            idempotency_key=idempotency_key,
            external_reference=f"sbx-mail-{ref}",
            message="Queued in sandbox adapter; no external email delivered.",
        )


class SandboxWhatsAppAdapter:
    provider_name = "whatsapp-sandbox"

    def send(
        self, *, destination: str, subject: str, body: str, idempotency_key: str
    ) -> IntegrationOutcome:
        configured = bool(
            os.getenv("WHATSAPP_ACCESS_TOKEN") and os.getenv("WHATSAPP_PHONE_NUMBER_ID")
        )
        ref = hashlib.sha256(f"wa:{idempotency_key}:{destination}".encode()).hexdigest()[:16]
        if not configured:
            return IntegrationOutcome(
                provider=self.provider_name,
                mode="SANDBOX",
                status="NOT_CONFIGURED",
                idempotency_key=idempotency_key,
                external_reference=None,
                message="WhatsApp Cloud API credentials not configured; message NOT sent.",
            )
        return IntegrationOutcome(
            provider=self.provider_name,
            mode="SANDBOX",
            status="SANDBOX_QUEUED",
            idempotency_key=idempotency_key,
            external_reference=f"sbx-wa-{ref}",
            message="Queued in sandbox adapter; no WhatsApp message sent.",
        )


class SandboxGstVerificationAdapter:
    provider_name = "gst-verification-sandbox"

    def verify_gstin(self, *, gstin: str, idempotency_key: str) -> IntegrationOutcome:
        configured = bool(os.getenv("GST_PROVIDER_API_KEY"))
        if not configured:
            return IntegrationOutcome(
                provider=self.provider_name,
                mode="SANDBOX",
                status="NOT_CONFIGURED",
                idempotency_key=idempotency_key,
                external_reference=None,
                message=(
                    "GST provider credentials not configured; "
                    "statutory verification NOT performed."
                ),
            )
        return IntegrationOutcome(
            provider=self.provider_name,
            mode="SANDBOX",
            status="SANDBOX_QUEUED",
            idempotency_key=idempotency_key,
            external_reference=None,
            message="Sandbox mode active; GSTIN NOT verified with statutory portal.",
        )


def provider_readiness_matrix() -> dict[str, dict[str, object]]:
    """Return honest live vs sandbox readiness without exposing secret values."""
    from integrations.gmail_sender import gmail_sender_readiness

    gmail_cfg = {
        "GMAIL_SEND_TOKEN_FILE": os.getenv("GMAIL_SEND_TOKEN_FILE", ""),
        "GMAIL_SENDER_EMAIL": os.getenv("GMAIL_SENDER_EMAIL", ""),
        "GMAIL_SENDER_NAME": os.getenv("GMAIL_SENDER_NAME", ""),
        "GMAIL_COMPANY_SENDERS_JSON": os.getenv("GMAIL_COMPANY_SENDERS_JSON", ""),
    }
    email_status = gmail_sender_readiness(gmail_cfg)
    return {
        "email": {
            "configured": bool(email_status["configured"]),
            "mode": email_status["mode"],
            "status": email_status["status"],
            "sender_email": email_status.get("sender_email"),
            "statutory_or_live_delivery": bool(email_status["configured"]),
        },
        "whatsapp": {
            "configured": bool(
                os.getenv("WHATSAPP_ACCESS_TOKEN") and os.getenv("WHATSAPP_PHONE_NUMBER_ID")
            ),
            "mode": "SANDBOX",
            "statutory_or_live_delivery": False,
        },
        "gst_verification": {
            "configured": bool(os.getenv("GST_PROVIDER_API_KEY")),
            "mode": "SANDBOX",
            "statutory_or_live_delivery": False,
        },
        "object_storage": {
            "configured": bool(os.getenv("S3_BUCKET") or os.getenv("R2_BUCKET")),
            "mode": (
                "LIVE" if (os.getenv("S3_BUCKET") or os.getenv("R2_BUCKET")) else "NOT_CONFIGURED"
            ),
            "statutory_or_live_delivery": bool(os.getenv("S3_BUCKET") or os.getenv("R2_BUCKET")),
        },
        "ocr": {
            "configured": True,
            "mode": "ON_DEVICE_MLKIT_PLUS_SERVER_PARSER",
            "statutory_or_live_delivery": True,
        },
        "tally_migration": {
            "configured": True,
            "mode": "STAGING_ONLY_HISTORICAL_IMPORT",
            "statutory_or_live_delivery": False,
        },
    }
