from unittest.mock import Mock, patch

import pytest

from integrations.gmail_auth import get_gmail_service
from integrations.mill_email_reader import (
    extract_email_body,
    get_confirmation_emails,
    identify_mill,
)
from integrations.mill_notification_worker import gmail_notification_idempotency_key
from integrations.whatsapp_sender import (
    WhatsAppProviderError,
    send_whatsapp_notification,
)


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


def _config():
    return {
        "WHATSAPP_ACCESS_TOKEN": "test-token",
        "WHATSAPP_PHONE_NUMBER_ID": "123456",
        "WHATSAPP_RECIPIENT_NUMBER": "919999999999",
        "WHATSAPP_GRAPH_API_VERSION": "v23.0",
        "WHATSAPP_TEMPLATE_NAME": "mill_confirmation_alert",
        "WHATSAPP_TEMPLATE_LANGUAGE": "en",
    }


def test_mill_identification_and_malformed_email():
    assert identify_mill("orders@raymond.example", "Purchase confirmation", "Raymond") == "RAYMOND"
    assert identify_mill("unknown@example.com", "Newsletter", "No mill here") == "UNKNOWN"


def test_email_body_decoding_handles_malformed_payload():
    assert extract_email_body({"mimeType": "text/plain", "body": {"data": None}}) == ""


def test_duplicate_email_uses_stable_notification_key():
    assert gmail_notification_idempotency_key("gmail-123") == "gmail:gmail-123:whatsapp"


def test_gmail_poll_response_is_parsed_with_mocked_service():
    list_request = Mock()
    list_request.execute.return_value = {"messages": [{"id": "gmail-123"}]}
    get_request = Mock()
    get_request.execute.return_value = {
        "id": "gmail-123",
        "threadId": "thread-123",
        "payload": {
            "mimeType": "text/plain",
            "body": {"data": "UmF5bW9uZCBvcmRlciBDb25maXJtZWQgUE8tMQ=="},
            "headers": [
                {"name": "From", "value": "Raymond <orders@raymond.example>"},
                {"name": "Subject", "value": "Order Confirmation"},
            ],
        },
    }
    messages = Mock()
    messages.list.return_value = list_request
    messages.get.return_value = get_request
    users = Mock()
    users.messages.return_value = messages
    service = Mock()
    service.users.return_value = users

    emails = get_confirmation_emails(service=service, newer_than="1d", max_results=10)

    assert len(emails) == 1
    assert emails[0]["mill"] == "RAYMOND"
    assert emails[0]["message_id"] == "gmail-123"


def test_expired_oauth_refresh_failure_is_explicit(tmp_path):
    token_file = tmp_path / "token.json"
    token_file.write_text(
        '{"refresh_token":"refresh","client_id":"id","client_secret":"secret","type":"authorized_user"}'
    )
    credentials = Mock()
    credentials.valid = False
    credentials.expired = True
    credentials.refresh_token = "refresh"
    credentials.refresh.side_effect = RuntimeError("invalid_grant")
    with patch(
        "integrations.gmail_auth.Credentials.from_authorized_user_file",
        return_value=credentials,
    ):
        with pytest.raises(RuntimeError, match="GMAIL_OAUTH_EXPIRED"):
            get_gmail_service(
                config={
                    "GMAIL_CREDENTIALS_FILE": str(tmp_path / "credentials.json"),
                    "GMAIL_TOKEN_FILE": str(token_file),
                }
            )


def test_whatsapp_success_response():
    session = Mock()
    session.post.return_value = FakeResponse(
        200,
        {"messages": [{"id": "wamid.test"}]},
    )
    result = send_whatsapp_notification(
        {
            "mill": "Raymond",
            "sender": "mill@example.com",
            "subject": "Order confirmed",
            "order_reference": "PO-1",
            "delivery_date": "2026-01-31",
            "received_at": "2026-01-01T00:00:00Z",
        },
        config=_config(),
        session=session,
    )
    assert result["messages"][0]["id"] == "wamid.test"


@pytest.mark.parametrize(
    ("status_code", "retryable"),
    [(400, False), (429, True), (503, True)],
)
def test_whatsapp_failed_delivery(status_code, retryable):
    session = Mock()
    session.post.return_value = FakeResponse(
        status_code,
        {"error": {"message": "provider failure"}},
    )
    with pytest.raises(WhatsAppProviderError) as error:
        send_whatsapp_notification(
            {
                "mill": "Valiant",
                "sender": "mill@example.com",
                "subject": "Order confirmed",
                "order_reference": "PO-2",
                "delivery_date": "2026-01-31",
                "received_at": "2026-01-01T00:00:00Z",
            },
            config=_config(),
            session=session,
        )
    assert error.value.status_code == status_code
    assert error.value.retryable is retryable
