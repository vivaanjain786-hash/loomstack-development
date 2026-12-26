import os
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def get_gmail_service(config: Any | None = None, service_builder=None):
    if config is None:
        credentials_file = os.getenv("GMAIL_CREDENTIALS_FILE", "")
        token_file_raw = os.getenv("GMAIL_TOKEN_FILE", "")
    else:
        credentials_file = str(config.get("GMAIL_CREDENTIALS_FILE", "")).strip()
        token_file_raw = str(config.get("GMAIL_TOKEN_FILE", "")).strip()
    if not credentials_file:
        raise RuntimeError("GMAIL_CREDENTIALS_FILE is not configured")
    if not token_file_raw:
        raise RuntimeError("GMAIL_TOKEN_FILE is not configured")
    token_file = Path(token_file_raw)

    creds = None

    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:
                raise RuntimeError("GMAIL_OAUTH_EXPIRED") from exc
        else:
            flow = InstalledAppFlow.from_client_secrets_file(credentials_file, SCOPES)
            creds = flow.run_local_server(port=0)

        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(creds.to_json())
        token_file.chmod(0o600)

    builder = service_builder or build
    return builder("gmail", "v1", credentials=creds, cache_discovery=False)
