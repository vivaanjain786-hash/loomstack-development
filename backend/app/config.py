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

    @classmethod
    def validate_runtime_secrets(cls):
        if cls.APP_ENV == "production" and (
            not cls.SECRET_KEY or cls.SECRET_KEY == "replace-with-a-long-random-secret"
        ):
            raise RuntimeError("A strong SECRET_KEY must be configured in production.")
