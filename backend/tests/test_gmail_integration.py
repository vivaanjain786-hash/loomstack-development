"""Tests for live Gmail sending provider, all 11 email templates, keyed OTPs,
password reset OTP flow, idempotent notifications, and cross-tenant guards.
"""

from __future__ import annotations

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app import create_app
from app.domain.auth_security import hash_otp_code, provider_readiness
from app.domain.email_templates import SUPPORTED_EMAIL_TEMPLATES, render_email_template
from app.security.rate_limit import reset_memory_rate_limits
from integrations.gmail_sender import (
    GMAIL_SEND_SCOPES,
    GmailSenderError,
    build_mime_message,
    gmail_sender_readiness,
    load_gmail_send_credentials,
    resolve_sender_profile,
    send_gmail_email,
)


class _HttpError(Exception):
    def __init__(self, status: int, message: str = "provider error"):
        super().__init__(message)
        self.resp = Mock(status=status)


@pytest.fixture(autouse=True)
def _reset_rl():
    reset_memory_rate_limits()
    yield
    reset_memory_rate_limits()


# ---------------------------------------------------------------------------
# 1. All 11 responsive templates + XSS escaping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("template_key", SUPPORTED_EMAIL_TEMPLATES)
def test_all_email_templates_render_and_escape_html(template_key):
    rendered = render_email_template(
        template_key,
        {
            "recipient_name": "<script>alert(1)</script> Buyer",
            "otp_code": "482913",
            "expiry_minutes": 5,
            "claim_token": "tok_example_1234567890",
            "expires_at": "2027-01-05T00:00:00Z",
            "invoice_number": "INV-2027-001",
            "receipt_reference": "RCPT-001",
            "order_number": "SO-001",
            "dispatch_number": "DSP-001",
            "note_number": "CN-001",
            "grand_total": "12500.00",
            "amount": "12500.00",
            "outstanding_amount": "5000.00",
            "closing_balance": "5000.00",
            "period_label": "Jan 2027",
        },
        company_name="Meghaji & Co.",
    )
    assert rendered.subject
    assert rendered.text_body
    assert "Meghaji &amp; Co." in rendered.html_body
    assert "<script>" not in rendered.html_body
    assert "&lt;script&gt;" in rendered.html_body


# ---------------------------------------------------------------------------
# 2. Gmail sender config, readiness, OAuth refresh, retries & timeouts
# ---------------------------------------------------------------------------


def test_company_specific_sender_resolution():
    cfg = {
        "GMAIL_SENDER_EMAIL": "meghajico@gmail.com",
        "GMAIL_SENDER_NAME": "Meghaji & Co.",
        "GMAIL_SEND_TOKEN_FILE": "secrets/gmail_send_token.json",
        "GMAIL_COMPANY_SENDERS_JSON": json.dumps(
            {
                "SOLO": {
                    "email": "solo@example.com",
                    "name": "Solo Fashion",
                    "token_file": "secrets/solo_send_token.json",
                }
            }
        ),
    }
    p_default = resolve_sender_profile(cfg, company_code="MEGHAJI")
    assert p_default["email"] == "meghajico@gmail.com"
    p_solo = resolve_sender_profile(cfg, company_code="SOLO")
    assert p_solo["email"] == "solo@example.com"
    assert p_solo["name"] == "Solo Fashion"


def test_gmail_readiness_and_provider_status_honesty(tmp_path):
    token_file = tmp_path / "gmail_send_token.json"
    token_file.write_text(
        json.dumps(
            {
                "scopes": GMAIL_SEND_SCOPES,
                "refresh_token": "fake-refresh-token",
                "token": "fake-access-token",
            }
        ),
        encoding="utf-8",
    )
    cfg = {
        "GMAIL_SEND_TOKEN_FILE": str(token_file),
        "GMAIL_SENDER_EMAIL": "meghajico@gmail.com",
        "GMAIL_SENDER_NAME": "Meghaji & Co.",
    }
    r = gmail_sender_readiness(cfg)
    assert r["configured"] is True
    assert r["mode"] == "LIVE"
    assert r["sender_email"] == "meghajico@gmail.com"
    assert "refresh_token" not in json.dumps(r).replace("has_refresh_token", "")

    matrix = provider_readiness(cfg)
    assert matrix["email"]["configured"] is True
    assert matrix["email"]["mode"] == "LIVE"
    assert matrix["whatsapp"]["configured"] is False
    assert matrix["whatsapp"]["mode"] == "SANDBOX"


def test_oauth_refresh_persists_atomically_and_sanitizes_failure(tmp_path):
    token_file = tmp_path / "gmail_send_token.json"
    token_file.write_text('{"refresh_token":"r","scopes":["https://www.googleapis.com/auth/gmail.send"]}')

    # Success refresh persists refreshed JSON.
    good_creds = Mock(valid=False, expired=True, refresh_token="secret-rt")
    good_creds.to_json.return_value = json.dumps(
        {"token": "new-tok", "refresh_token": "secret-rt", "scopes": GMAIL_SEND_SCOPES}
    )
    loaded = load_gmail_send_credentials(
        token_file,
        request_factory=Mock(return_value=Mock()),
        credentials_loader=lambda *a, **kw: good_creds,
    )
    assert loaded is good_creds
    good_creds.refresh.assert_called_once()
    assert "new-tok" in token_file.read_text(encoding="utf-8")

    # Failure never leaks raw token/secret message.
    bad_creds = Mock(valid=False, expired=True, refresh_token="super-secret-rt")
    bad_creds.refresh.side_effect = RuntimeError("invalid_grant super-secret-rt")
    with pytest.raises(GmailSenderError) as exc_info:
        load_gmail_send_credentials(
            token_file,
            request_factory=Mock(return_value=Mock()),
            credentials_loader=lambda *a, **kw: bad_creds,
        )
    assert exc_info.value.code == "GMAIL_SEND_OAUTH_EXPIRED"
    assert "super-secret-rt" not in exc_info.value.message


def test_send_retries_transient_errors_and_handles_timeout():
    service = Mock()
    send_mock = service.users.return_value.messages.return_value.send
    send_mock.return_value.execute.side_effect = [
        _HttpError(503, "unavailable"),
        {"id": "msg-ok-1", "threadId": "thr-1"},
    ]
    cfg = {
        "GMAIL_SENDER_EMAIL": "meghajico@gmail.com",
        "GMAIL_SENDER_NAME": "Meghaji & Co.",
        "GMAIL_SEND_MAX_RETRIES": 2,
    }
    res = send_gmail_email(
        config=cfg,
        recipient_email="buyer@example.com",
        subject="Hello",
        text_body="Body",
        html_body="<p>Body</p>",
        idempotency_key="idem-1",
        service=service,
        sleep_fn=lambda _s: None,
    )
    assert res.status == "SENT"
    assert res.message_id == "msg-ok-1"
    assert send_mock.return_value.execute.call_count == 2

    # Timeout fails with sanitized GmailSenderError.
    send_mock.return_value.execute.side_effect = TimeoutError("socket timed out")
    with pytest.raises(GmailSenderError) as exc_info:
        send_gmail_email(
            config=cfg,
            recipient_email="buyer@example.com",
            subject="Slow",
            text_body="Body",
            idempotency_key="idem-2",
            service=service,
            sleep_fn=lambda _s: None,
        )
    assert exc_info.value.code == "GMAIL_TIMEOUT"

    # 401/403 must NOT retry.
    send_mock.return_value.execute.reset_mock()
    send_mock.return_value.execute.side_effect = _HttpError(403, "forbidden")
    with pytest.raises(GmailSenderError) as exc_info:
        send_gmail_email(
            config=cfg,
            recipient_email="buyer@example.com",
            subject="Denied",
            text_body="Body",
            idempotency_key="idem-3",
            service=service,
            sleep_fn=lambda _s: None,
        )
    assert exc_info.value.code == "GMAIL_AUTH_REJECTED"
    assert send_mock.return_value.execute.call_count == 1


def test_mime_message_encodes_multipart_safely():
    raw_b64 = build_mime_message(
        sender_email="meghajico@gmail.com",
        sender_name="Meghaji & Co.",
        recipient_email="buyer@example.com",
        subject="Test\r\nInjected",
        text_body="Plain text",
        html_body="<p>HTML text</p>",
    )
    import base64

    decoded = base64.urlsafe_b64decode(raw_b64.encode("ascii")).decode("utf-8")
    assert "Subject: Test Injected" in decoded
    assert "multipart/alternative" in decoded


# ---------------------------------------------------------------------------
# 3. Keyed HMAC OTP digests bound to user, email, channel & purpose
# ---------------------------------------------------------------------------


def test_keyed_otp_hash_binds_purpose_and_secret():
    h1 = hash_otp_code(
        "u1", "EMAIL", "a@b.com", "123456", purpose="EMAIL_VERIFY", secret_key="k1"
    )
    h2 = hash_otp_code(
        "u1", "EMAIL", "a@b.com", "123456", purpose="PASSWORD_RESET", secret_key="k1"
    )
    h3 = hash_otp_code(
        "u1", "EMAIL", "a@b.com", "123456", purpose="EMAIL_VERIFY", secret_key="k2"
    )
    h4 = hash_otp_code(
        "u2", "EMAIL", "a@b.com", "123456", purpose="EMAIL_VERIFY", secret_key="k1"
    )
    assert len({h1, h2, h3, h4}) == 4


# ---------------------------------------------------------------------------
# 4. Notifications endpoint: idempotency & cross-tenant isolation
# ---------------------------------------------------------------------------


def test_send_document_email_deduplicates_and_blocks_cross_tenant():
    uid, cid, tid, other_invoice = uuid4(), uuid4(), uuid4(), uuid4()
    seen_logs: dict[str, dict] = {}

    class _R:
        def __init__(self, scalar=None, rows=None):
            self._scalar = scalar
            self._rows = rows or []

        def scalar_one(self):
            return self._scalar

        def scalar_one_or_none(self):
            return self._scalar

        def mappings(self):
            return self

        def one(self):
            return self._rows[0]

        def one_or_none(self):
            return self._rows[0] if self._rows else None

    class _C:
        in_transaction = lambda self: True  # noqa: E731
        is_active = True

        def begin(self):
            return self

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            p = dict(params or {})
            if "set_config" in sql:
                return _R(scalar="ok")
            if "pg_backend_pid" in sql:
                return _R(scalar=1001)
            if "loomstack_auth_get_user_state" in sql:
                return _R(scalar="ACTIVE")
            if "FROM public.user_company_access" in sql:
                return _R(scalar=1)
            if "FROM public.user_role" in sql:
                return _R(scalar=1)
            if "FROM public.email_dispatch_log WHERE company_id" in sql:
                hit = seen_logs.get(p["key"])
                return _R(rows=[hit] if hit else [])
            if "FROM public.company WHERE company_id" in sql:
                return _R(rows=[{"company_code": "MEGHAJI", "display_name": "Meghaji & Co."}])
            if "FROM public.sales_invoice" in sql:
                return _R(scalar=None)  # Not in this company (cross-tenant!)
            return _R(rows=[])

    class _E:
        def connect(self):
            return _C()

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "s" * 40,
            "AUTHENTICATE_REQUEST": lambda: str(uid),
        }
    )
    app.extensions["loomstack_engine"] = _E()
    headers = {"X-Company-Id": str(cid), "X-Tenant-Id": str(tid)}

    # Cross-tenant document blocked with 404.
    r_cross = app.test_client().post(
        "/api/v1/notifications/email/send-document",
        headers=headers,
        json={
            "template_key": "sales_invoice",
            "recipient_email": "buyer@example.com",
            "idempotency_key": "inv-cross-1",
            "entity_type": "SALES_INVOICE",
            "entity_id": str(other_invoice),
            "context": {"invoice_number": "INV-999"},
        },
    )
    assert r_cross.status_code == 404

    # Duplicate idempotency_key returns duplicate=True without sending.
    seen_logs["inv-dup-1"] = {
        "dispatch_id": uuid4(),
        "status": "SENT",
        "provider_message_id": "msg-existing",
        "provider_mode": "LIVE",
    }
    r_dup = app.test_client().post(
        "/api/v1/notifications/email/send-document",
        headers=headers,
        json={
            "template_key": "sales_invoice",
            "recipient_email": "buyer@example.com",
            "idempotency_key": "inv-dup-1",
            "context": {"invoice_number": "INV-1"},
        },
    )
    assert r_dup.status_code == 200
    assert r_dup.get_json()["duplicate"] is True
    assert r_dup.get_json()["provider_message_id"] == "msg-existing"
