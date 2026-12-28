import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from integrations.gmail_auth import get_gmail_service
from integrations.mill_email_reader import get_confirmation_emails
from integrations.whatsapp_sender import send_whatsapp_notification

logger = logging.getLogger(__name__)


def gmail_notification_idempotency_key(message_id: str) -> str:
    return f"gmail:{message_id}:whatsapp"


def _set_company(connection, company_id: str, config=None) -> None:
    """Apply signed transaction context when configured, otherwise company GUC."""
    cfg = config or {}
    signing_key = str(cfg.get("DATABASE_CONTEXT_SIGNING_KEY") or "").strip()
    system_user_id = str(cfg.get("GMAIL_SYSTEM_USER_ID") or "").strip()
    tenant_id = str(cfg.get("GMAIL_TENANT_ID") or "").strip() or None
    if signing_key and system_user_id:
        from app.security.signed_context import apply_signed_transaction_context

        apply_signed_transaction_context(
            connection,
            signing_key,
            user_id=system_user_id,
            tenant_id=tenant_id,
            company_id=company_id,
            principal_type="internal",
        )
        return
    connection.execute(
        text("SELECT set_config('loomstack.company_id', :company_id, true)"),
        {"company_id": company_id},
    )


def _parse_iso_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _sync_state(connection, company_id: str, environment: str, status: str, error=None):
    connection.execute(
        text("""
            INSERT INTO public.integration_sync_state
              (sync_id, company_id, provider, environment, status, last_synced_at,
               last_error, updated_at)
            VALUES
              (:sync_id, :company_id, 'GMAIL', :environment, :status,
               CASE WHEN :status='SUCCESS' THEN now() ELSE NULL END,
               :error, now())
            ON CONFLICT (company_id, provider, environment) DO UPDATE SET
              status=EXCLUDED.status,
              last_synced_at=COALESCE(EXCLUDED.last_synced_at,
                                     public.integration_sync_state.last_synced_at),
              last_error=EXCLUDED.last_error,
              updated_at=now()
        """),
        {
            "sync_id": uuid4(),
            "company_id": company_id,
            "environment": environment,
            "status": status,
            "error": str(error)[:2000] if error else None,
        },
    )


def ingest_gmail_email(engine, company_id: str, email: dict[str, Any], config):
    with engine.begin() as connection:
        _set_company(connection, company_id, config)
        existing = (
            connection.execute(
                text("""
                    SELECT email_id, metadata
                    FROM public.email_message
                    WHERE provider_message_id=:message_id
                """),
                {"message_id": email["message_id"]},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            return {"duplicate": True, "email_id": str(existing["email_id"])}

        email_id = uuid4()
        metadata = dict(email)
        metadata["company_id"] = company_id
        metadata["processing_status"] = "PENDING_NOTIFICATION"
        connection.execute(
            text("""
                INSERT INTO public.email_message
                  (email_id, provider_message_id, thread_id, sender, received_at,
                   subject, metadata)
                VALUES
                  (:email_id, :message_id, :thread_id, :sender, :received_at,
                   :subject, CAST(:metadata AS JSONB))
            """),
            {
                "email_id": email_id,
                "message_id": email["message_id"],
                "thread_id": email.get("thread_id"),
                "sender": email.get("sender"),
                "received_at": datetime.now(UTC),
                "subject": email.get("subject"),
                "metadata": __import__("json").dumps(metadata),
            },
        )

        if not email.get("mill") or email["mill"] == "UNKNOWN":
            connection.execute(
                text("""
                    UPDATE public.email_message
                    SET metadata=CAST(:metadata AS JSONB)
                    WHERE email_id=:email_id
                """),
                {
                    "email_id": email_id,
                    "metadata": __import__("json").dumps(
                        {
                            **metadata,
                            "processing_status": "MALFORMED",
                            "processing_error": "Mill could not be identified",
                        }
                    ),
                },
            )
            return {"duplicate": False, "email_id": str(email_id), "malformed": True}

        po_id = None
        order_reference = email.get("order_reference")
        if order_reference:
            po_id = connection.execute(
                text("""
                        SELECT po_id FROM public.procurement_order
                        WHERE company_id=:company_id
                          AND po_number=:po_number
                        LIMIT 1
                    """),
                {
                    "company_id": company_id,
                    "po_number": str(order_reference).strip(),
                },
            ).scalar_one_or_none()

        if po_id is not None:
            confirmation_id = uuid4()
            existing_confirmation = connection.execute(
                text("""
                        SELECT confirmation_id
                        FROM public.supplier_confirmation
                        WHERE po_id=:po_id
                          AND email_message_id=:message_id
                    """),
                {"po_id": po_id, "message_id": email["message_id"]},
            ).scalar_one_or_none()
            if existing_confirmation is None:
                connection.execute(
                    text("""
                        INSERT INTO public.supplier_confirmation
                          (confirmation_id, po_id, email_message_id, email_thread_id,
                           confirmed_at, promised_delivery_date, source_document_id,
                           raw_payload, status)
                        VALUES
                          (:confirmation_id, :po_id, :message_id, :thread_id, now(),
                           :promised_date, NULL, CAST(:payload AS JSONB), 'PENDING_REVIEW')
                    """),
                    {
                        "confirmation_id": confirmation_id,
                        "po_id": po_id,
                        "message_id": email["message_id"],
                        "thread_id": email.get("thread_id"),
                        "promised_date": _parse_iso_date(email.get("delivery_date")),
                        "payload": __import__("json").dumps(email),
                    },
                )

        recipient = str(config.get("WHATSAPP_RECIPIENT_NUMBER", "")).strip()
        template = str(config.get("WHATSAPP_TEMPLATE_NAME", "")).strip()
        if recipient and template:
            event_id = uuid4()
            route_id = uuid4()
            notification_id = uuid4()
            outbox_id = uuid4()
            idempotency_key = gmail_notification_idempotency_key(email["message_id"])
            existing_event = connection.execute(
                text("""
                        SELECT event_id FROM public.business_event
                        WHERE company_id=:company_id
                          AND idempotency_key=:idempotency_key
                    """),
                {"company_id": company_id, "idempotency_key": idempotency_key},
            ).scalar_one_or_none()
            if existing_event is None:
                connection.execute(
                    text("""
                        INSERT INTO public.business_event
                          (event_id, company_id, event_type, source_type, source_id,
                           occurred_at, correlation_id, idempotency_key, payload)
                        VALUES
                          (:event_id, :company_id, 'GMAIL_CONFIRMATION_NOTIFICATION',
                           'EMAIL_MESSAGE', :source_id, now(), :correlation_id,
                           :idempotency_key, CAST(:payload AS JSONB))
                    """),
                    {
                        "event_id": event_id,
                        "company_id": company_id,
                        "source_id": email_id,
                        "correlation_id": uuid4(),
                        "idempotency_key": idempotency_key,
                        "payload": __import__("json").dumps(email),
                    },
                )
                connection.execute(
                    text("""
                        INSERT INTO public.recipient_route
                          (route_id, user_id, customer_contact_id, channel, destination,
                           destination_verified_at, consent_status, preferences)
                        VALUES
                          (:route_id, NULL, NULL, 'WHATSAPP', :destination,
                           now(), 'GRANTED', CAST(:preferences AS JSONB))
                    """),
                    {
                        "route_id": route_id,
                        "destination": recipient,
                        "preferences": __import__("json").dumps({"source": "GMAIL_CONFIRMATION"}),
                    },
                )
                connection.execute(
                    text("""
                        INSERT INTO public.notification
                          (notification_id, event_id, route_id, template_version,
                           status, scheduled_at)
                        VALUES
                          (:notification_id, :event_id, :route_id, :template_version,
                           'QUEUED', now())
                    """),
                    {
                        "notification_id": notification_id,
                        "event_id": event_id,
                        "route_id": route_id,
                        "template_version": template,
                    },
                )
                connection.execute(
                    text("""
                        INSERT INTO public.outbox_message
                          (outbox_id, event_id, status, attempts, available_at, last_error)
                        VALUES
                          (:outbox_id, :event_id, 'PENDING', 0, now(), NULL)
                    """),
                    {"outbox_id": outbox_id, "event_id": event_id},
                )
        return {"duplicate": False, "email_id": str(email_id), "po_matched": po_id is not None}


def process_whatsapp_outbox(engine, company_id: str, config, limit=50):
    max_attempts = int(config.get("OUTBOX_MAX_ATTEMPTS", 8))
    retry_base = int(config.get("OUTBOX_RETRY_BASE_SECONDS", 30))
    processed = 0
    retrying = 0
    with engine.begin() as connection:
        _set_company(connection, company_id, config)
        messages = connection.execute(
            text("""
                    SELECT o.outbox_id, o.event_id, o.attempts, o.status,
                           n.notification_id, r.destination, n.template_version,
                           e.payload
                    FROM public.outbox_message o
                    JOIN public.business_event e ON e.event_id=o.event_id
                    JOIN public.notification n ON n.event_id=e.event_id
                    JOIN public.recipient_route r ON r.route_id=n.route_id
                    WHERE e.company_id=:company_id
                      AND r.channel='WHATSAPP'
                      AND o.status IN ('PENDING', 'RETRY')
                      AND o.available_at<=now()
                    ORDER BY o.available_at
                    LIMIT :limit
                """),
            {"company_id": company_id, "limit": limit},
        ).mappings()
        for message in list(messages):
            attempts = int(message["attempts"]) + 1
            payload = message["payload"] or {}
            if isinstance(payload, str):
                import json

                payload = json.loads(payload)
            try:
                result = send_whatsapp_notification(payload, config=config)
                provider_message_id = result["messages"][0]["id"]
                connection.execute(
                    text("""
                        UPDATE public.outbox_message
                        SET status='DISPATCHED', attempts=:attempts, last_error=NULL
                        WHERE outbox_id=:outbox_id
                    """),
                    {"attempts": attempts, "outbox_id": message["outbox_id"]},
                )
                connection.execute(
                    text("""
                        UPDATE public.notification
                        SET status='ACCEPTED'
                        WHERE notification_id=:notification_id
                    """),
                    {"notification_id": message["notification_id"]},
                )
                connection.execute(
                    text("""
                        INSERT INTO public.notification_attempt
                          (attempt_id, notification_id, connection_id,
                           provider_message_id, status, response, attempted_at)
                        VALUES
                          (:attempt_id, :notification_id, NULL,
                           :provider_message_id, 'ACCEPTED', CAST(:response AS JSONB), now())
                    """),
                    {
                        "attempt_id": uuid4(),
                        "notification_id": message["notification_id"],
                        "provider_message_id": provider_message_id,
                        "response": __import__("json").dumps(result),
                    },
                )
                processed += 1
            except Exception as exc:
                retryable = getattr(exc, "retryable", True)
                if attempts >= max_attempts or not retryable:
                    status = "FAILED"
                else:
                    status = "RETRY"
                    retrying += 1
                available_at = datetime.now(UTC) + timedelta(
                    seconds=retry_base * (2 ** min(attempts - 1, 10))
                )
                connection.execute(
                    text("""
                        UPDATE public.outbox_message
                        SET status=:status, attempts=:attempts, available_at=:available_at,
                            last_error=:error
                        WHERE outbox_id=:outbox_id
                    """),
                    {
                        "status": status,
                        "attempts": attempts,
                        "available_at": available_at,
                        "error": str(exc)[:2000],
                        "outbox_id": message["outbox_id"],
                    },
                )
                connection.execute(
                    text("""
                        UPDATE public.notification
                        SET status=:status
                        WHERE notification_id=:notification_id
                    """),
                    {
                        "status": "FAILED" if status == "FAILED" else "RETRY",
                        "notification_id": message["notification_id"],
                    },
                )
                connection.execute(
                    text("""
                        INSERT INTO public.notification_attempt
                          (attempt_id, notification_id, connection_id,
                           provider_message_id, status, response, attempted_at)
                        VALUES
                          (:attempt_id, :notification_id, NULL,
                           NULL, :status, CAST(:response AS JSONB), now())
                    """),
                    {
                        "attempt_id": uuid4(),
                        "notification_id": message["notification_id"],
                        "status": "FAILED" if status == "FAILED" else "RETRY",
                        "response": __import__("json").dumps({"error": str(exc)}),
                    },
                )
    return {"processed": processed, "retrying": retrying}


def poll_gmail_once(engine, config):
    company_id = str(config.get("GMAIL_COMPANY_ID", "")).strip()
    environment = str(config.get("APP_ENV", "development")).strip()
    if not company_id:
        return {
            "status": "NOT_CONFIGURED",
            "processed": 0,
            "reason": "GMAIL_COMPANY_ID is required",
        }
    with engine.begin() as connection:
        _set_company(connection, company_id, config)
        _sync_state(connection, company_id, environment, "RUNNING")
    try:
        service = get_gmail_service(config=config)
        emails = get_confirmation_emails(service=service)
        processed = 0
        duplicates = 0
        malformed = 0
        for email in emails:
            result = ingest_gmail_email(engine, company_id, email, config)
            processed += 1
            duplicates += 1 if result.get("duplicate") else 0
            malformed += 1 if result.get("malformed") else 0
        wa_result = process_whatsapp_outbox(engine, company_id, config)
        with engine.begin() as connection:
            _set_company(connection, company_id, config)
            _sync_state(connection, company_id, environment, "SUCCESS")
        return {
            "status": "SUCCESS",
            "processed": processed,
            "duplicates": duplicates,
            "malformed": malformed,
            "whatsapp": wa_result,
        }
    except RuntimeError as exc:
        status = "EXPIRED" if str(exc) == "GMAIL_OAUTH_EXPIRED" else "FAILED"
        with engine.begin() as connection:
            _set_company(connection, company_id, config)
            _sync_state(connection, company_id, environment, status, exc)
        return {"status": status, "processed": 0, "error": str(exc)}
    except Exception as exc:
        logger.exception("Gmail polling failed")
        with engine.begin() as connection:
            _set_company(connection, company_id, config)
            _sync_state(connection, company_id, environment, "FAILED", exc)
        return {"status": "FAILED", "processed": 0, "error": str(exc)}


def run_worker(app, engine, once=False):
    config = app.config
    interval = int(config.get("GMAIL_POLL_INTERVAL", 60))
    if once:
        return poll_gmail_once(engine, config)
    while True:
        result = poll_gmail_once(engine, config)
        logger.info("Gmail integration poll: %s", result)
        time.sleep(max(10, interval))
