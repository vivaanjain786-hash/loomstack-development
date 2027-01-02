"""Automated tests for dual-verification pending registrations, WhatsApp webhooks, and R2."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app import create_app
from app.domain.auth_security import hash_otp_code, hash_password, hash_token
from app.domain.object_storage import (
    company_object_prefix,
    compress_image_and_thumbnail,
    is_company_scoped_key,
    sanitize_filename,
    validate_upload_metadata,
)

RUN_POSTGRES_INTEGRATION = os.getenv("LOOMSTACK_RUN_POSTGRES_INTEGRATION", "").strip() == "1"


def _make_png_bytes(width: int = 800, height: int = 600, color=(194, 65, 12)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Cloudflare R2 / object storage validation & thumbnail tests
# ---------------------------------------------------------------------------


def test_r2_upload_validation_and_company_isolation():
    sha = hashlib.sha256(b"fabric-image").hexdigest()
    mime, digest = validate_upload_metadata(
        mime_type="image/webp",
        byte_size=1024,
        checksum_sha256=sha,
        images_only=True,
    )
    assert mime == "image/webp"
    assert digest == sha

    with pytest.raises(ValueError, match="Unsupported file type"):
        validate_upload_metadata(
            mime_type="application/pdf",
            byte_size=1024,
            checksum_sha256=sha,
            images_only=True,
        )
    with pytest.raises(ValueError, match="byte_size"):
        validate_upload_metadata(
            mime_type="image/jpeg",
            byte_size=11 * 1024 * 1024,
            checksum_sha256=sha,
            images_only=True,
        )
    with pytest.raises(ValueError, match="SHA-256"):
        validate_upload_metadata(
            mime_type="image/jpeg",
            byte_size=500,
            checksum_sha256="not-a-hash",
        )

    cid = uuid4()
    other = uuid4()
    key = f"{company_object_prefix(cid, 'catalogue')}swatch-1.webp"
    assert is_company_scoped_key(key, cid, "catalogue") is True
    assert is_company_scoped_key(key, other, "catalogue") is False
    assert (
        is_company_scoped_key(
            f"{company_object_prefix(cid, 'catalogue')}../evil", cid, "catalogue"
        )
        is False
    )
    assert sanitize_filename("../../etc/passwd.png") == "etc_passwd.png"


def test_r2_image_compression_and_thumbnail_preserves_dimensions():
    raw = _make_png_bytes(1800, 1200)
    out = compress_image_and_thumbnail(raw, max_dimension=1200, thumb_dimension=400)
    assert out["mime_type"] == "image/webp"
    assert out["main_width"] == 1200
    assert out["main_height"] == 800
    assert out["thumb_width"] == 400
    assert out["thumb_height"] == 267
    assert len(out["main_sha256"]) == 64
    assert len(out["thumb_sha256"]) == 64


# ---------------------------------------------------------------------------
# WhatsApp Webhook GET challenge, HMAC signature & event processing
# ---------------------------------------------------------------------------


def _webhook_app():
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "unit-test-secret",
            "WHATSAPP_WEBHOOK_VERIFY_TOKEN": "verify-tok-123",
            "WHATSAPP_APP_SECRET": "meta-app-secret-xyz",
            "WHATSAPP_WEBHOOK_SECRET": "",
        }
    )


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def test_whatsapp_webhook_get_challenge():
    app = _webhook_app()
    client = app.test_client()

    ok = client.get(
        "/api/v1/webhooks/whatsapp",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-tok-123",
            "hub.challenge": "99887766",
        },
    )
    assert ok.status_code == 200
    assert ok.get_data(as_text=True) == "99887766"

    bad = client.get(
        "/api/v1/webhooks/whatsapp",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "99887766",
        },
    )
    assert bad.status_code == 403


def test_whatsapp_webhook_post_signature_and_events():
    app = _webhook_app()
    client = app.test_client()

    payload = {
        "entry": [
            {
                "id": "1493645715616147",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "1499238996609369"},
                            "statuses": [
                                {
                                    "id": "wamid.HBgM1",
                                    "status": "delivered",
                                    "timestamp": "1735790000",
                                    "recipient_id": "919820123456",
                                }
                            ],
                            "messages": [
                                {
                                    "id": "wamid.IN1",
                                    "from": "919820123456",
                                    "type": "text",
                                    "text": {"body": "Need swatch"},
                                }
                            ],
                        },
                    },
                    {
                        "field": "message_template_status_update",
                        "value": {
                            "message_template_id": "tpl-1",
                            "message_template_name": "loomstack_verification_otp",
                            "event": "APPROVED",
                        },
                    },
                ],
            }
        ]
    }
    raw = json.dumps(payload).encode("utf-8")

    # Missing or bad signature MUST fail 401.
    no_sig = client.post(
        "/api/v1/webhooks/whatsapp", data=raw, content_type="application/json"
    )
    assert no_sig.status_code == 401
    assert (
        client.post(
            "/api/v1/webhooks/whatsapp",
            data=raw,
            content_type="application/json",
            headers={"X-Hub-Signature-256": "sha256=deadbeef"},
        ).status_code
        == 401
    )

    seen_keys: set[str] = set()
    fake_conn = MagicMock()
    fake_tx = MagicMock()
    fake_conn.begin.return_value = fake_tx

    def _exec(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        if "loomstack_record_whatsapp_webhook_event" in sql:
            key = params["dedupe_key"]
            is_new = key not in seen_keys
            seen_keys.add(key)
            res.scalar_one.return_value = is_new
            return res
        res.scalar_one_or_none.return_value = None
        return res

    fake_conn.execute.side_effect = _exec
    fake_engine = MagicMock()
    fake_engine.connect.return_value = fake_conn

    sig = _sign(raw, "meta-app-secret-xyz")
    with patch("app.routes.integrations.get_engine", return_value=fake_engine):
        first = client.post(
            "/api/v1/webhooks/whatsapp",
            data=raw,
            content_type="application/json",
            headers={"X-Hub-Signature-256": sig},
        )
        second = client.post(
            "/api/v1/webhooks/whatsapp",
            data=raw,
            content_type="application/json",
            headers={"X-Hub-Signature-256": sig},
        )

    assert first.status_code == 200
    d1 = first.get_json()
    assert d1["accepted"] is True
    assert d1["processed"] == 3
    assert d1["duplicates"] == 0
    assert d1["phone_verified_by_webhook"] is False

    assert second.status_code == 200
    d2 = second.get_json()
    assert d2["processed"] == 0
    assert d2["duplicates"] == 3


# ---------------------------------------------------------------------------
# Live Neon validation dual-verification gate & RLS isolation tests
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not RUN_POSTGRES_INTEGRATION, reason="Set LOOMSTACK_RUN_POSTGRES_INTEGRATION=1")
def test_live_neon_dual_verification_registration_gate_and_rls():
    from pathlib import Path

    from dotenv import dotenv_values
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    raw_app = env["DATABASE_URL"]
    u = make_url(raw_app)
    if u.drivername.lower() in {"postgres", "postgresql"}:
        u = u.set(drivername="postgresql+psycopg")
    engine = create_engine(u, pool_pre_ping=True)

    tag = uuid4().hex[:10]
    email = f"dualverify-{tag}@example.invalid"
    phone = f"+919820{int(tag[:6], 16) % 1000000:06d}"
    raw_token = f"tok-{uuid4().hex}-{uuid4().hex}"
    tok_hash = hash_token(raw_token)
    pw_hash = hash_password("StrongTestPass!2027")
    hmac_key = "test-dual-verify-hmac"

    with engine.connect() as conn:
        tx = conn.begin()
        try:
            # 1. Runtime role MUST NOT read pending or webhook tables directly.
            for tbl in (
                "pending_customer_registration",
                "pending_registration_otp",
                "whatsapp_webhook_event",
            ):
                with pytest.raises(DBAPIError):
                    conn.execute(text(f"SELECT count(*) FROM public.{tbl}"))
                tx.rollback()
                tx = conn.begin()

            # 2. Create pending registration (zero app_user created!).
            reg = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_create("
                    ":n, :e, :p, :pw, :th, 86400)"
                ),
                {"n": "Dual Verify Test", "e": email, "p": phone, "pw": pw_hash, "th": tok_hash},
            ).mappings().one()
            reg_id = str(reg["registration_id"])

            # Neither verified -> finalize MUST FAIL.
            with pytest.raises(DBAPIError, match="must be verified"):
                conn.execute(
                    text("SELECT * FROM public.loomstack_pending_reg_finalize(:th)"),
                    {"th": tok_hash},
                )
            tx.rollback()
            tx = conn.begin()

            # Re-create inside active rollback tx for full lifecycle proof.
            reg = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_create("
                    ":n, :e, :p, :pw, :th, 86400)"
                ),
                {"n": "Dual Verify Test", "e": email, "p": phone, "pw": pw_hash, "th": tok_hash},
            ).mappings().one()
            reg_id = str(reg["registration_id"])

            # Issue email OTP & phone OTP.
            email_code = "112233"
            phone_code = "445566"
            e_hash = hash_otp_code(
                reg_id, "EMAIL", email, email_code, purpose="EMAIL_VERIFY", secret_key=hmac_key
            )
            p_hash = hash_otp_code(
                reg_id, "PHONE", phone, phone_code, purpose="PHONE_VERIFY", secret_key=hmac_key
            )

            e_ch = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_create_otp("
                    ":th, 'EMAIL', :d, :h, 300, 60, 5, 'TEST')"
                ),
                {"th": tok_hash, "d": email, "h": e_hash},
            ).mappings().one()
            p_ch = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_create_otp("
                    ":th, 'PHONE', :d, :h, 300, 60, 5, 'TEST')"
                ),
                {"th": tok_hash, "d": phone, "h": p_hash},
            ).mappings().one()

            # Record WhatsApp delivery status via webhook idempotency (MUST NOT verify phone!).
            dedupe = hashlib.sha256(f"test-wa:{p_ch['challenge_id']}".encode()).hexdigest()
            conn.execute(
                text(
                    "SELECT public.loomstack_pending_reg_record_delivery(:cid, 'SENT', :mid)"
                ),
                {"cid": p_ch["challenge_id"], "mid": f"wamid.test.{tag}"},
            )
            ins1 = conn.execute(
                text(
                    "SELECT inserted FROM public.loomstack_record_whatsapp_webhook_event("
                    ":dk, 'STATUS', 'waba', 'pnid', :mid, :rec, 'DELIVERED', CAST('{}' AS JSONB))"
                ),
                {"dk": dedupe, "mid": f"wamid.test.{tag}", "rec": phone},
            ).scalar_one()
            ins2 = conn.execute(
                text(
                    "SELECT inserted FROM public.loomstack_record_whatsapp_webhook_event("
                    ":dk, 'STATUS', 'waba', 'pnid', :mid, :rec, 'DELIVERED', CAST('{}' AS JSONB))"
                ),
                {"dk": dedupe, "mid": f"wamid.test.{tag}", "rec": phone},
            ).scalar_one()
            assert ins1 is True and ins2 is False

            # Verify wrong OTP rejected.
            bad_res = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_verify_otp(:th, :cid, 'EMAIL', :h)"
                ),
                {"th": tok_hash, "cid": e_ch["challenge_id"], "h": "0" * 64},
            ).mappings().one()
            assert bad_res["verified"] is False
            assert bad_res["attempts_remaining"] == 4

            # Verify email ONLY -> still NOT both verified.
            e_ok = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_verify_otp(:th, :cid, 'EMAIL', :h)"
                ),
                {"th": tok_hash, "cid": e_ch["challenge_id"], "h": e_hash},
            ).mappings().one()
            assert e_ok["verified"] is True
            assert e_ok["email_verified"] is True
            assert e_ok["phone_verified"] is False
            assert e_ok["both_verified"] is False

            # Change email -> MUST invalidate email_verified!
            new_email = f"dualverify-new-{tag}@example.invalid"
            changed = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_change_contact(:th, 'EMAIL', :ne)"
                ),
                {"th": tok_hash, "ne": new_email},
            ).mappings().one()
            assert changed["email_verified"] is False

            # Re-verify new email & WhatsApp.
            ne_hash = hash_otp_code(
                reg_id, "EMAIL", new_email, "778899", purpose="EMAIL_VERIFY", secret_key=hmac_key
            )
            ne_ch = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_create_otp("
                    ":th, 'EMAIL', :d, :h, 300, 60, 5, 'TEST')"
                ),
                {"th": tok_hash, "d": new_email, "h": ne_hash},
            ).mappings().one()
            ne_ok = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_verify_otp(:th, :cid, 'EMAIL', :h)"
                ),
                {"th": tok_hash, "cid": ne_ch["challenge_id"], "h": ne_hash},
            ).mappings().one()
            assert ne_ok["verified"] is True and ne_ok["both_verified"] is False

            p_ok = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_pending_reg_verify_otp(:th, :cid, 'PHONE', :h)"
                ),
                {"th": tok_hash, "cid": p_ch["challenge_id"], "h": p_hash},
            ).mappings().one()
            assert p_ok["verified"] is True and p_ok["both_verified"] is True

            # BOTH verified -> finalize atomically creates permanent app_user
            # AND isolated self-service customer_portal_profile (NO financial link!).
            created = conn.execute(
                text("SELECT * FROM public.loomstack_pending_reg_finalize(:th)"),
                {"th": tok_hash},
            ).mappings().one()
            assert created["email"] == new_email
            assert created["phone_e164"] == phone
            assert created["email_verified_at"] is not None
            assert created["phone_verified_at"] is not None

            # Verify self-service profile was auto-established without any financial link.
            profile = conn.execute(
                text("SELECT * FROM public.loomstack_auth_get_or_init_portal_profile(:uid)"),
                {"uid": created["user_id"]},
            ).mappings().one()
            assert profile["account_tier"] == "SELF_SERVICE"
            assert profile["linked_company_id"] is None
            assert profile["linked_customer_account_id"] is None

            # Verify direct table access is strictly blocked for loomstack_app.
            for tbl in ("customer_portal_profile", "customer_portal_enquiry"):
                sp = conn.begin_nested()
                with pytest.raises(DBAPIError):
                    conn.execute(text(f"SELECT count(*) FROM public.{tbl}"))
                sp.rollback()

            # Verify self-service enquiry works & is strictly isolated by user_id.
            enq = conn.execute(
                text(
                    "SELECT * FROM public.loomstack_portal_submit_self_enquiry("
                    ":uid, 'meghaji', 'd1', 'RAY-402', 'Raymond', 50, 'METRE', 'Need swatch')"
                ),
                {"uid": created["user_id"]},
            ).mappings().one()
            listed_own = conn.execute(
                text("SELECT * FROM public.loomstack_portal_list_self_enquiries(:uid)"),
                {"uid": created["user_id"]},
            ).mappings().all()
            listed_other = conn.execute(
                text("SELECT * FROM public.loomstack_portal_list_self_enquiries(:uid)"),
                {"uid": uuid4()},
            ).mappings().all()
            assert len(listed_own) == 1 and listed_own[0]["enquiry_id"] == enq["enquiry_id"]
            assert listed_other == []
        finally:
            tx.rollback()


def test_register_customer_operational_error_returns_503_not_400():
    from sqlalchemy.exc import OperationalError

    app = create_app({"TESTING": True, "SECRET_KEY": "unit-secret"})
    fake_engine = MagicMock()
    fake_cm = MagicMock()
    fake_cm.__enter__.side_effect = OperationalError(
        "SELECT 1", {}, Exception("failed to resolve host")
    )
    fake_engine.begin.return_value = fake_cm

    with patch("app.routes.auth._get_engine", return_value=fake_engine):
        resp = app.test_client().post(
            "/api/v1/auth/customer/register",
            json={
                "full_name": "DNS Fail Test",
                "email": "dns-fail@example.invalid",
                "phone": "+919820112233",
                "password": "StrongTest!2027",
            },
        )
    assert resp.status_code == 503
    body = resp.get_json()
    assert body["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "resolve host" not in body["error"]["message"]


def test_register_customer_unexpected_sqlstate_returns_500_not_400():
    app = create_app({"TESTING": True, "SECRET_KEY": "unit-secret"})

    class _FakePgErr(Exception):
        sqlstate = "42501"

    fake_engine = MagicMock()
    fake_cm = MagicMock()
    fake_cm.__enter__.side_effect = DBAPIError("SELECT 1", {}, _FakePgErr("permission denied"))
    fake_engine.begin.return_value = fake_cm

    with patch("app.routes.auth._get_engine", return_value=fake_engine):
        resp = app.test_client().post(
            "/api/v1/auth/customer/register",
            json={
                "full_name": "Perm Fail Test",
                "email": "perm-fail@example.invalid",
                "phone": "+919820112233",
                "password": "StrongTest!2027",
            },
        )
    assert resp.status_code == 500
    assert resp.get_json()["error"]["code"] == "REGISTRATION_FAILED"


def test_register_customer_provider_failure_keeps_pending_reg_and_returns_202():
    from datetime import UTC, datetime, timedelta

    app = create_app({"TESTING": True, "SECRET_KEY": "unit-secret"})
    reg_id = uuid4()
    exp = datetime.now(UTC) + timedelta(hours=24)
    resend = datetime.now(UTC) + timedelta(seconds=60)
    recorded: list[str] = []

    fake_conn = MagicMock()

    def _exec(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        if "loomstack_pending_reg_create(" in sql:
            res.mappings.return_value.one.return_value = {
                "registration_id": reg_id,
                "email": "retry-ok@example.invalid",
                "phone_e164": "+919820112233",
                "full_name": "Retry Test",
                "expires_at": exp,
            }
        elif "loomstack_pending_reg_create_otp" in sql:
            res.mappings.return_value.one.return_value = {
                "challenge_id": uuid4(),
                "registration_id": reg_id,
                "destination": params["destination"],
                "expires_at": exp,
                "resend_after": resend,
            }
        elif "loomstack_pending_reg_record_delivery" in sql:
            recorded.append(params["status"])
        return res

    fake_conn.execute.side_effect = _exec
    fake_cm = MagicMock()
    fake_cm.__enter__.return_value = fake_conn
    fake_engine = MagicMock()
    fake_engine.begin.return_value = fake_cm

    def _fake_dispatch(**kw):
        if kw["channel"] == "EMAIL":
            return {"mode": "SANDBOX", "status": "NOT_CONFIGURED", "message": "not ready"}
        raise RuntimeError("WhatsApp socket timeout")

    with (
        patch("app.routes.auth._get_engine", return_value=fake_engine),
        patch("app.routes.auth.dispatch_verification_message", side_effect=_fake_dispatch),
    ):
        resp = app.test_client().post(
            "/api/v1/auth/customer/register",
            json={
                "full_name": "Retry Test",
                "email": "retry-ok@example.invalid",
                "phone": "+919820112233",
                "password": "StrongTest!2027",
            },
        )
    assert resp.status_code == 202
    data = resp.get_json()
    assert data["account_created"] is False
    assert data["session"] is None
    assert data["registration_token"]
    assert data["email_delivery_status"] == "SANDBOX_QUEUED"
    assert data["phone_delivery_status"] == "FAILED"
    assert data["phone_error_code"] == "PROVIDER_ERROR"
    assert recorded == ["SANDBOX_QUEUED", "FAILED"]
