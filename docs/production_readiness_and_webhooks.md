# LoomStack ERP — Production Readiness & Meta WhatsApp Webhook Guide

This guide documents the production deployment checklist, mandatory dual-verification registration architecture, external integrations, and exact Meta WhatsApp Cloud API webhook setup for **Meghaji And Co.**

## 1. Mandatory Dual-Verification Customer Registration

- `POST /api/v1/auth/customer/register` creates a temporary row in `public.pending_customer_registration` (24-hour TTL, hashed password only) and returns `202 Accepted` with `session: null` and `account_created: false`.
- **Zero** permanent rows are created in `app_user`, `customer_identity`, `customer_company_account`, `customer_portal_membership`, `user_role`, `user_company_access`, or session tables before BOTH:
  - 6-digit Email OTP (Gmail API) is verified, AND
  - 6-digit WhatsApp OTP (Meta Cloud API `v25.0`, template `loomstack_verification_otp`, `en_US`) is verified.
- Changing email or phone via `POST /api/v1/auth/customer/registration/change-contact` atomically clears that channel's verification timestamp and invalidates all prior unconsumed OTPs.
- Cleanup: `SELECT * FROM public.loomstack_cleanup_expired_pending_registrations(24);` (or owner-authorized `POST /api/v1/auth/admin/cleanup-pending-registrations`). Schedule hourly via cron / worker in production.

## 2. Meta WhatsApp Cloud API Webhook Setup

### Callback URL (requires public HTTPS)
```
https://<your-production-api-domain>/api/v1/webhooks/whatsapp
```
> **Note:** A laptop hotspot IP (`http://192.168.137.1:5000`) or Google Sites URL cannot receive Meta webhooks. Deploy the Flask API behind HTTPS (TLS 1.2+) or use a temporary HTTPS tunnel only during controlled development.

### Required environment variables
- `WHATSAPP_API_VERSION=v25.0`
- `WHATSAPP_GRAPH_API_VERSION=v25.0`
- `WHATSAPP_PHONE_NUMBER_ID=1499238996609369`
- `WHATSAPP_BUSINESS_ACCOUNT_ID=1493645715616147`
- `WHATSAPP_TEMPLATE_NAME=loomstack_verification_otp`
- `WHATSAPP_TEMPLATE_LANGUAGE=en_US`
- `WHATSAPP_ACCESS_TOKEN=<secret>`
- `WHATSAPP_WEBHOOK_VERIFY_TOKEN=<long-random-verify-token>`
- `WHATSAPP_APP_SECRET=<meta-app-secret-for-X-Hub-Signature-256>`

### Meta App Dashboard subscriptions
1. Under **WhatsApp → Configuration → Webhook**, enter the callback URL above and the exact `WHATSAPP_WEBHOOK_VERIFY_TOKEN`.
2. Subscribe to fields:
   - `messages` (incoming customer messages + `sent` / `delivered` / `read` / `failed` message statuses)
   - `message_template_status_update` (template approval/rejection events)
3. Signature verification uses constant-time HMAC-SHA256 (`X-Hub-Signature-256`) against `WHATSAPP_APP_SECRET`.
4. All webhook events are deduplicated atomically in `public.whatsapp_webhook_event` via `UNIQUE (dedupe_key)`. Delivery statuses update `delivery_status` only — they **never** mark a customer's phone verified.

## 3. Required Production Environment Variables

| Area | Variables |
| --- | --- |
| Core Flask | `APP_ENV=production`, `SECRET_KEY`, `CORS_ORIGINS`, `DATABASE_URL` (`loomstack_app` role only!), `DATABASE_CONTEXT_SIGNING_KEY`, `OTP_HMAC_KEY`, `AUTH_MFA_SECRET_KEY`, `AUTH_VERIFICATION_MODE=live` |
| Gmail API | `GMAIL_CREDENTIALS_FILE`, `GMAIL_TOKEN_FILE` (`gmail.readonly`), `GMAIL_SEND_TOKEN_FILE` (`gmail.send`), `GMAIL_SENDER_EMAIL=meghajico@gmail.com`, `GMAIL_SENDER_NAME=Meghaji & Co.` |
| WhatsApp | `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_API_VERSION=v25.0`, `WHATSAPP_TEMPLATE_NAME=loomstack_verification_otp`, `WHATSAPP_TEMPLATE_LANGUAGE=en_US`, `WHATSAPP_WEBHOOK_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` |
| Cloudflare R2 | `OBJECT_STORAGE_ENDPOINT`, `OBJECT_STORAGE_REGION=auto`, `OBJECT_STORAGE_BUCKET` (separate prod bucket!), `OBJECT_STORAGE_ACCESS_KEY`, `OBJECT_STORAGE_SECRET_KEY`, `OBJECT_STORAGE_PRESIGN_SECONDS=900` |
| Rate limiting | `REDIS_URL` (recommended for multi-worker Gunicorn deployments) |

## 4. Production Deployment Checklist

- [ ] Provision production Neon branch with restricted `loomstack_app` runtime role (never `neondb_owner` or `loomstack_migrator`).
- [ ] Apply migrations in manifest order using `backend/scripts/migration_runner.py` with `loomstack_migrator`.
- [ ] Set `APP_ENV=production`, strong CSPRNG `SECRET_KEY`, `DATABASE_CONTEXT_SIGNING_KEY`, `OTP_HMAC_KEY`, and `AUTH_MFA_SECRET_KEY`.
- [ ] Configure separate production Cloudflare R2 private bucket (no public ACLs).
- [ ] Switch Meta WhatsApp Business app from Test Mode to Live Mode and register `WHATSAPP_WEBHOOK_VERIFY_TOKEN` + `WHATSAPP_APP_SECRET`.
- [ ] Verify Gmail OAuth tokens are mounted read-only or writable only by the app user for automatic refresh (`0600` permissions).
- [ ] Schedule hourly cleanup job for `loomstack_cleanup_expired_pending_registrations(24)`.
- [ ] Configure HTTPS reverse proxy / platform TLS for Flask (`gunicorn -w 4 -b 0.0.0.0:5000 wsgi:app`) and Next.js dashboard.
- [ ] Build Flutter release APK/AAB with `--dart-define=API_BASE_URL=https://<your-production-api-domain>`.
- [ ] Review `docs/database/cleanup_dry_run_report.json` and obtain explicit owner approval before modifying or deactivating any named accounts (`Sheetal`, `Yuvan`, `Jash`) or synthetic validation records.
