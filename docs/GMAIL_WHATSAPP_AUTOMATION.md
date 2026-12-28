# Gmail and WhatsApp automation

## Gmail OAuth

1. Create a Google Cloud OAuth desktop client and download the JSON credentials.
2. Set `GMAIL_CREDENTIALS_FILE` and `GMAIL_TOKEN_FILE`.
3. Set `GMAIL_COMPANY_ID` to the LoomStack company that owns processed confirmations.
4. Run the one-time authorization:

```bash
cd backend
.venv/Scripts/python integrations/gmail_oauth_setup.py --credentials secrets/google_credentials.json --token secrets/gmail_token.json
```

The worker uses Gmail read-only scope and does not send or delete email. Protect token files with mode `0600` and a secret store in production.

## Gmail polling

Run manually once:

```bash
cd backend
.venv/Scripts/python integrations/run_mill_notifications.py --once
```

Run continuously:

```bash
cd backend
.venv/Scripts/python integrations/run_mill_notifications.py
```

Docker:

```bash
docker compose --profile integrations up integration-worker
```

Set `GMAIL_POLL_INTERVAL` in seconds.

## WhatsApp Cloud API

Configure:

- `WHATSAPP_ACCESS_TOKEN`
- `WHATSAPP_PHONE_NUMBER_ID`
- `WHATSAPP_GRAPH_API_VERSION`
- `WHATSAPP_TEMPLATE_NAME`
- `WHATSAPP_TEMPLATE_LANGUAGE`
- `WHATSAPP_RECIPIENT_NUMBER`
- `WHATSAPP_WEBHOOK_VERIFY_TOKEN`
- `WHATSAPP_WEBHOOK_SECRET`
- `WHATSAPP_APP_SECRET`

Register `GET /api/v1/webhooks/whatsapp` in the Meta App Dashboard webhook configuration. Use the verification token. Register status updates for the POST webhook.

Create notifications only after recipient consent. The API stores consent and rejects notifications without `consent_status=GRANTED`.

## Retries

The outbox worker uses `OUTBOX_MAX_ATTEMPTS` and exponential retry intervals from `OUTBOX_RETRY_BASE_SECONDS`. Non-retryable API errors fail immediately.

## Database migration

```bash
cd backend
alembic upgrade head
```

Migration `20261226_09_gmail_whatsapp_automation.py` adds company-scoped integration sync state. It must be reviewed and approved before production deployment.

> **Signed-context requirement:** `integration_sync_state` uses `public.loomstack_context_is_valid()` with active company and tenant membership checks under `FORCE ROW LEVEL SECURITY`. `mill_notification_worker.py` now applies HMAC-signed transaction context via `apply_signed_transaction_context` whenever `DATABASE_CONTEXT_SIGNING_KEY` and `GMAIL_SYSTEM_USER_ID` (plus optional `GMAIL_TENANT_ID`) are configured.

## Admin API

- `GET /api/v1/integrations/config-status`
- `GET /api/v1/integrations/status`
- `GET /api/v1/integrations/gmail/messages`
- `GET /api/v1/integrations/notifications`
- `POST /api/v1/integrations/gmail/poll`
- `POST /api/v1/integrations/outbox/process`
