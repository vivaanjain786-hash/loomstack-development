import os
from typing import Any

import requests


class WhatsAppProviderError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


def send_whatsapp_notification(data: dict[str, Any], config: Any | None = None, session=None):
    if config is None:
        token = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
        phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
        recipient = os.getenv("WHATSAPP_RECIPIENT_NUMBER", "")
        version = os.getenv("WHATSAPP_GRAPH_API_VERSION", "v23.0")
        template = os.getenv("WHATSAPP_TEMPLATE_NAME", "")
        language = os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en")
    else:
        token = str(config.get("WHATSAPP_ACCESS_TOKEN", "")).strip()
        phone_id = str(config.get("WHATSAPP_PHONE_NUMBER_ID", "")).strip()
        recipient = str(config.get("WHATSAPP_RECIPIENT_NUMBER", "")).strip()
        version = str(config.get("WHATSAPP_GRAPH_API_VERSION", "v23.0")).strip()
        template = str(config.get("WHATSAPP_TEMPLATE_NAME", "")).strip()
        language = str(config.get("WHATSAPP_TEMPLATE_LANGUAGE", "en")).strip()
    missing = [
        name
        for name, value in (
            ("WHATSAPP_ACCESS_TOKEN", token),
            ("WHATSAPP_PHONE_NUMBER_ID", phone_id),
            ("WHATSAPP_RECIPIENT_NUMBER", recipient),
            ("WHATSAPP_TEMPLATE_NAME", template),
        )
        if not value
    ]
    if missing:
        raise WhatsAppProviderError(
            f"WhatsApp configuration missing: {', '.join(missing)}",
            retryable=False,
        )

    url = f"https://graph.facebook.com/{version}/{phone_id}/messages"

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
        "to": recipient,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": language},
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
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=20,
    )

    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text}
    if response.status_code >= 400:
        error = body.get("error", {}) if isinstance(body, dict) else {}
        message = error.get("message") if isinstance(error, dict) else str(body)
        retryable = response.status_code in {429, 500, 502, 503, 504}
        raise WhatsAppProviderError(
            message or f"WhatsApp API returned HTTP {response.status_code}",
            status_code=response.status_code,
            retryable=retryable,
        )
    messages = body.get("messages", []) if isinstance(body, dict) else []
    if not messages or not messages[0].get("id"):
        raise WhatsAppProviderError("Meta did not return a WhatsApp message ID")
    return body
