"""Automated tests for official Meta WhatsApp Cloud API v25.0 OTP verification."""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest
import requests

from app.domain.auth_security import dispatch_verification_message, provider_readiness
from integrations.whatsapp_sender import (
    WhatsAppProviderError,
    build_authentication_otp_payload,
    normalize_graph_api_version,
    normalize_whatsapp_recipient,
    send_whatsapp_otp_template,
    whatsapp_otp_readiness,
)


class _Resp:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def _wa_config():
    return {
        "WHATSAPP_ACCESS_TOKEN": "EAA_FAKE_TEST_TOKEN_DO_NOT_LEAK",
        "WHATSAPP_PHONE_NUMBER_ID": "1499238996609369",
        "WHATSAPP_BUSINESS_ACCOUNT_ID": "1493645715616147",
        "WHATSAPP_API_VERSION": "https://graph.facebook.com/v25.0/1499238996609369/messages",
        "WHATSAPP_TEMPLATE_NAME": "loomstack_verification_otp",
        "WHATSAPP_TEMPLATE_LANGUAGE": "en_US",
        "WHATSAPP_TIMEOUT_SECONDS": 15,
        "WHATSAPP_MAX_RETRIES": 2,
    }


def test_normalize_graph_version_accepts_short_or_full_url():
    assert normalize_graph_api_version("v25.0") == "v25.0"
    assert (
        normalize_graph_api_version("https://graph.facebook.com/v25.0/1499238996609369/messages")
        == "v25.0"
    )
    assert normalize_graph_api_version("") == "v25.0"


def test_normalize_whatsapp_recipient_e164_and_dummy_rejection():
    assert normalize_whatsapp_recipient("9820123456") == ("+919820123456", "919820123456")
    assert normalize_whatsapp_recipient("+91 98201-23456") == ("+919820123456", "919820123456")
    for bad in ("12345", "9999999999", "0000000000", "1234567890", ""):
        with pytest.raises(WhatsAppProviderError) as exc:
            normalize_whatsapp_recipient(bad)
        assert exc.value.code == "INVALID_PHONE"


def test_authentication_otp_payload_matches_meta_v25_spec():
    payload = build_authentication_otp_payload(
        to_digits="919820123456",
        otp_code="482913",
        template_name="loomstack_verification_otp",
        language_code="en_US",
    )
    assert payload["messaging_product"] == "whatsapp"
    assert payload["recipient_type"] == "individual"
    assert payload["to"] == "919820123456"
    assert payload["type"] == "template"
    tpl = payload["template"]
    assert tpl["name"] == "loomstack_verification_otp"
    assert tpl["language"] == {"code": "en_US"}
    assert tpl["components"] == [
        {"type": "body", "parameters": [{"type": "text", "text": "482913"}]},
        {
            "type": "button",
            "sub_type": "url",
            "index": "0",
            "parameters": [{"type": "text", "text": "482913"}],
        },
    ]


def test_whatsapp_otp_readiness_hides_access_token():
    cfg = _wa_config()
    ready = whatsapp_otp_readiness(cfg)
    assert ready["configured"] is True
    assert ready["mode"] == "LIVE"
    assert ready["graph_api_version"] == "v25.0"
    assert ready["template_name"] == "loomstack_verification_otp"
    assert ready["template_language"] == "en_US"
    assert "EAA_FAKE_TEST_TOKEN" not in json.dumps(ready)
    assert provider_readiness(cfg)["whatsapp"]["mode"] == "LIVE"


def test_send_whatsapp_otp_success_and_url_normalization():
    session = Mock()
    session.post.return_value = _Resp(200, {"messages": [{"id": "wamid.OTP123"}]})
    result = send_whatsapp_otp_template(
        recipient_phone="+919820123456",
        otp_code="739104",
        config=_wa_config(),
        session=session,
    )
    assert result == {
        "provider": "whatsapp-cloud-api",
        "mode": "LIVE",
        "status": "SENT",
        "message_id": "wamid.OTP123",
        "recipient_e164": "+919820123456",
    }
    called_url = session.post.call_args.args[0]
    assert called_url == "https://graph.facebook.com/v25.0/1499238996609369/messages"


def test_send_whatsapp_otp_rejects_bad_otp_and_sanitizes_api_failures():
    with pytest.raises(WhatsAppProviderError) as exc:
        send_whatsapp_otp_template(
            recipient_phone="+919820123456",
            otp_code="12ab56",
            config=_wa_config(),
            session=Mock(),
        )
    assert exc.value.code == "INVALID_OTP"

    # Non-retryable 401 token error — never leaks token!
    s401 = Mock()
    s401.post.return_value = _Resp(
        401, {"error": {"code": 190, "message": "Invalid token EAA_FAKE_TEST_TOKEN"}}
    )
    with pytest.raises(WhatsAppProviderError) as exc:
        send_whatsapp_otp_template(
            recipient_phone="+919820123456",
            otp_code="123456",
            config=_wa_config(),
            session=s401,
            sleep_fn=lambda _: None,
        )
    assert exc.value.code == "WHATSAPP_AUTH_FAILED"
    assert "EAA_FAKE_TEST_TOKEN" not in str(exc.value)
    assert s401.post.call_count == 1

    # Transient 503 retries and succeeds.
    s503 = Mock()
    s503.post.side_effect = [
        _Resp(503, {"error": {"message": "temporary"}}),
        _Resp(200, {"messages": [{"id": "wamid.RETRY"}]}),
    ]
    res = send_whatsapp_otp_template(
        recipient_phone="9820123456",
        otp_code="654321",
        config=_wa_config(),
        session=s503,
        sleep_fn=lambda _: None,
    )
    assert res["message_id"] == "wamid.RETRY"
    assert s503.post.call_count == 2

    # Timeout fails with sanitized code.
    sto = Mock()
    sto.post.side_effect = requests.Timeout("timed out")
    with pytest.raises(WhatsAppProviderError) as exc:
        send_whatsapp_otp_template(
            recipient_phone="+919820123456",
            otp_code="123456",
            config=_wa_config(),
            session=sto,
            sleep_fn=lambda _: None,
        )
    assert exc.value.code == "WHATSAPP_TIMEOUT"

    # Recipient not allowed in Meta test mode (#131030).
    s131 = Mock()
    s131.post.return_value = _Resp(
        400, {"error": {"code": 131030, "message": "Recipient phone number not in allowed list"}}
    )
    with pytest.raises(WhatsAppProviderError) as exc:
        send_whatsapp_otp_template(
            recipient_phone="+919820123456",
            otp_code="123456",
            config=_wa_config(),
            session=s131,
        )
    assert exc.value.code == "WHATSAPP_RECIPIENT_NOT_ALLOWED"


def test_dispatch_phone_uses_honest_sandbox_when_unconfigured():
    out = dispatch_verification_message(
        channel="PHONE",
        destination="+919820123456",
        subject="Verify",
        body="Code",
        idempotency_key="k-1",
        config={"AUTH_VERIFICATION_MODE": "sandbox"},
        otp_code="123456",
    )
    assert out["mode"] == "SANDBOX"
    assert out["status"] == "SANDBOX_QUEUED"
    assert "not configured" in out["message"].lower() or "sandbox" in out["message"].lower()
