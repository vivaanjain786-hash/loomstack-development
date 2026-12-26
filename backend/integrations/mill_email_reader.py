import base64
import re
from datetime import UTC, datetime

from integrations.gmail_auth import get_gmail_service

MILLS = {
    "valiant": ["valiant"],
    "raymond": ["raymond"],
    "grado": ["grado"],
    "cadini": ["cadini", "cardini"],
    "jtex": ["jtex", "j-tex"],
}


def decode_body(data):
    if not data:
        return ""

    decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))

    return decoded.decode("utf-8", errors="replace")


def extract_email_body(payload):
    mime_type = payload.get("mimeType", "")
    body = payload.get("body", {}).get("data")

    if mime_type == "text/plain" and body:
        return decode_body(body)

    for part in payload.get("parts", []):
        result = extract_email_body(part)

        if result:
            return result

    if body:
        return decode_body(body)

    return ""


def identify_mill(sender, subject, body):
    text = f"{sender} {subject} {body}".lower()

    for mill, aliases in MILLS.items():
        if any(alias in text for alias in aliases):
            return mill.upper()

    return "UNKNOWN"


def extract_field(text, patterns):
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)

        if match:
            return match.group(1).strip()

    return None


def get_confirmation_emails(service=None, newer_than="7d", max_results=100):
    service = service or get_gmail_service()

    query = (
        f"newer_than:{newer_than} "
        "{subject:(confirmation) subject:(confirmed) "
        'subject:(order) "delivery date"}'
    )

    response = (
        service.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    )

    results = []

    for item in response.get("messages", []):
        message = (
            service.users().messages().get(userId="me", id=item["id"], format="full").execute()
        )

        headers = {
            h["name"].lower(): h["value"] for h in message.get("payload", {}).get("headers", [])
        }

        sender = headers.get("from", "")
        subject = headers.get("subject", "")
        body = extract_email_body(message.get("payload", {}))

        mill = identify_mill(sender, subject, body)

        # Avoid notifying for unrelated messages.
        if mill == "UNKNOWN":
            continue

        order_reference = extract_field(
            body,
            [
                r"(?:order\s*(?:no|number|ref))\s*[:#-]?\s*(.+)",
                r"(?:confirmation\s*(?:no|number))\s*[:#-]?\s*(.+)",
            ],
        )

        delivery_date = extract_field(
            body,
            [
                r"(?:expected\s+)?delivery\s+date\s*[:\-]?\s*(.+)",
                r"dispatch\s+date\s*[:\-]?\s*(.+)",
            ],
        )

        results.append(
            {
                "message_id": message["id"],
                "thread_id": message.get("threadId"),
                "sender": sender,
                "subject": subject,
                "mill": mill,
                "order_reference": order_reference,
                "delivery_date": delivery_date,
                "body": body[:2500],
                "received_at": datetime.now(UTC).isoformat(),
                "gmail_url": ("https://mail.google.com/mail/u/0/#all/" + message["id"]),
            }
        )

    return results
