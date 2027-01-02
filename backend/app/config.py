import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / ".env", override=False)


class Config:
    APP_NAME = os.getenv("APP_NAME", "LoomStack API")
    APP_ENV = os.getenv("APP_ENV", "development")
    SECRET_KEY = os.getenv("SECRET_KEY", "")
    DATABASE_URL = os.getenv("DATABASE_URL", "")
    DATABASE_RUNTIME_ROLE = os.getenv("DATABASE_RUNTIME_ROLE", "loomstack_app")
    DATABASE_CONTEXT_SIGNING_KEY = os.getenv("DATABASE_CONTEXT_SIGNING_KEY", "")
    SQLALCHEMY_ECHO = os.getenv("SQLALCHEMY_ECHO", "false").lower() == "true"
    CORS_ORIGINS = tuple(
        item.strip() for item in os.getenv("CORS_ORIGINS", "").split(",") if item.strip()
    )
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
    INTERNAL_AUTHENTICATOR = None
    CUSTOMER_AUTHENTICATOR = None
    TENANT_MEMBERSHIP_VALIDATOR = None
    OBJECT_STORAGE_ENDPOINT = os.getenv("OBJECT_STORAGE_ENDPOINT", "")
    OBJECT_STORAGE_REGION = os.getenv("OBJECT_STORAGE_REGION", "auto")
    OBJECT_STORAGE_BUCKET = os.getenv("OBJECT_STORAGE_BUCKET", "")
    OBJECT_STORAGE_ACCESS_KEY = os.getenv("OBJECT_STORAGE_ACCESS_KEY", "")
    OBJECT_STORAGE_SECRET_KEY = os.getenv("OBJECT_STORAGE_SECRET_KEY", "")
    OBJECT_STORAGE_PRESIGN_SECONDS = int(os.getenv("OBJECT_STORAGE_PRESIGN_SECONDS", "900"))
    OCR_PROVIDER = os.getenv("OCR_PROVIDER", "tesseract").lower()
    OCR_LANGUAGE = os.getenv("OCR_LANGUAGE", "eng")
    TESSERACT_CMD = os.getenv("TESSERACT_CMD", "")
    GOOGLE_APPLICATION_CREDENTIALS = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")
    GMAIL_CREDENTIALS_FILE = os.getenv("GMAIL_CREDENTIALS_FILE", "")
    GMAIL_TOKEN_FILE = os.getenv("GMAIL_TOKEN_FILE", "")
    GMAIL_SEND_TOKEN_FILE = os.getenv("GMAIL_SEND_TOKEN_FILE", "")
    GMAIL_SENDER_EMAIL = os.getenv("GMAIL_SENDER_EMAIL", "")
    GMAIL_SENDER_NAME = os.getenv("GMAIL_SENDER_NAME", "Meghaji & Co.")
    GMAIL_SEND_TIMEOUT_SECONDS = float(os.getenv("GMAIL_SEND_TIMEOUT_SECONDS", "15"))
    GMAIL_SEND_MAX_RETRIES = int(os.getenv("GMAIL_SEND_MAX_RETRIES", "2"))
    GMAIL_COMPANY_SENDERS_JSON = os.getenv("GMAIL_COMPANY_SENDERS_JSON", "")
    GMAIL_POLL_INTERVAL = int(os.getenv("GMAIL_POLL_INTERVAL", "60"))
    GMAIL_COMPANY_ID = os.getenv("GMAIL_COMPANY_ID", "")
    GMAIL_TENANT_ID = os.getenv("GMAIL_TENANT_ID", "")
    GMAIL_SYSTEM_USER_ID = os.getenv("GMAIL_SYSTEM_USER_ID", "")
    REDIS_URL = os.getenv("REDIS_URL", "")
    WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    WHATSAPP_BUSINESS_ACCOUNT_ID = os.getenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "")
    WHATSAPP_RECIPIENT_NUMBER = os.getenv("WHATSAPP_RECIPIENT_NUMBER", "")
    WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "")
    WHATSAPP_GRAPH_API_VERSION = (
        os.getenv("WHATSAPP_GRAPH_API_VERSION", "") or os.getenv("WHATSAPP_API_VERSION", "v25.0")
    )
    WHATSAPP_TEMPLATE_NAME = os.getenv("WHATSAPP_TEMPLATE_NAME", "loomstack_verification_otp")
    WHATSAPP_TEMPLATE_LANGUAGE = os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en_US")
    WHATSAPP_TIMEOUT_SECONDS = float(os.getenv("WHATSAPP_TIMEOUT_SECONDS", "15"))
    WHATSAPP_MAX_RETRIES = int(os.getenv("WHATSAPP_MAX_RETRIES", "2"))
    WHATSAPP_WEBHOOK_SECRET = os.getenv(
        "WHATSAPP_WEBHOOK_VERIFY_TOKEN", os.getenv("WHATSAPP_WEBHOOK_SECRET", "")
    )
    WHATSAPP_WEBHOOK_VERIFY_TOKEN = os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")
    WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
    GMAIL_WEBHOOK_SECRET = os.getenv("GMAIL_WEBHOOK_SECRET", "")
    OUTBOX_MAX_ATTEMPTS = int(os.getenv("OUTBOX_MAX_ATTEMPTS", "8"))
    OUTBOX_RETRY_BASE_SECONDS = int(os.getenv("OUTBOX_RETRY_BASE_SECONDS", "30"))
    SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "28800"))
    PENDING_REGISTRATION_TTL_SECONDS = int(os.getenv("PENDING_REGISTRATION_TTL_SECONDS", "86400"))
    ACTIVATION_TOKEN_TTL_SECONDS = int(os.getenv("ACTIVATION_TOKEN_TTL_SECONDS", "86400"))
    PASSWORD_RESET_TOKEN_TTL_SECONDS = int(os.getenv("PASSWORD_RESET_TOKEN_TTL_SECONDS", "3600"))
    OTP_TTL_SECONDS = int(os.getenv("OTP_TTL_SECONDS", "300"))
    OTP_RESEND_COOLDOWN_SECONDS = int(os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60"))
    OTP_HMAC_KEY = os.getenv("OTP_HMAC_KEY", "")
    AUTH_RATE_LIMIT_LOGIN_IP = int(os.getenv("AUTH_RATE_LIMIT_LOGIN_IP", "15"))
    AUTH_RATE_LIMIT_LOGIN_EMAIL = int(os.getenv("AUTH_RATE_LIMIT_LOGIN_EMAIL", "8"))
    AUTH_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("AUTH_RATE_LIMIT_WINDOW_SECONDS", "300"))
    AUTH_RATE_LIMIT_SENSITIVE = int(os.getenv("AUTH_RATE_LIMIT_SENSITIVE", "10"))
    AUTH_VERIFICATION_MODE = os.getenv("AUTH_VERIFICATION_MODE", "sandbox").lower()
    AUTH_MFA_SECRET_KEY = os.getenv("AUTH_MFA_SECRET_KEY", "")
    SMS_PROVIDER_API_KEY = os.getenv("SMS_PROVIDER_API_KEY", "")
    OWNER_ROLE_CODES = tuple(
        item.strip()
        for item in os.getenv("OWNER_ROLE_CODES", "SUPER_ADMIN").split(",")
        if item.strip()
    )

    @classmethod
    def validate_runtime_secrets(cls):
        if cls.APP_ENV == "production" and (
            not cls.SECRET_KEY or cls.SECRET_KEY == "replace-with-a-long-random-secret"
        ):
            raise RuntimeError("A strong SECRET_KEY must be configured in production.")
        if cls.APP_ENV == "production" and not cls.DATABASE_CONTEXT_SIGNING_KEY:
            raise RuntimeError("DATABASE_CONTEXT_SIGNING_KEY must be configured in production.")

    @classmethod
    def validate_integration_config(cls, *, require_gmail=False, require_whatsapp=False):
        missing = []
        if require_gmail:
            if not cls.GMAIL_CREDENTIALS_FILE:
                missing.append("GMAIL_CREDENTIALS_FILE")
            if not cls.GMAIL_TOKEN_FILE:
                missing.append("GMAIL_TOKEN_FILE")
            if not cls.GMAIL_COMPANY_ID:
                missing.append("GMAIL_COMPANY_ID")
        if require_whatsapp:
            for name in (
                "WHATSAPP_ACCESS_TOKEN",
                "WHATSAPP_PHONE_NUMBER_ID",
                "WHATSAPP_RECIPIENT_NUMBER",
                "WHATSAPP_TEMPLATE_NAME",
            ):
                if not getattr(cls, name, ""):
                    missing.append(name)
        return missing
