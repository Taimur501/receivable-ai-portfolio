"""Private desktop authorization for the synthetic Sheets source."""

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from gspread.http_client import HTTPClient

CONFIG = Path.home() / ".config" / "receivable-ai"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]


class SourceError(Exception):
    """Only non-sensitive, user-facing messages belong here."""


def private_file(path):
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise SourceError("Restrict the Google configuration to your Mac account.")
    return path.read_text(encoding="utf-8")


def check_scopes(credentials):
    if list(credentials.scopes or []) != SCOPES or (
        credentials.granted_scopes is not None
        and list(credentials.granted_scopes) != SCOPES
    ):
        raise SourceError(
            "Unexpected Google permissions. Revoke and authorize read-only access."
        )


def connect(config=CONFIG, *, authorize=False):
    """Only the explicit authorize option may open a browser."""
    try:
        if config.is_symlink() or config.stat().st_mode & 0o077:
            raise SourceError(
                "Use a private configuration folder with permissions 700."
            )
        sheet_id = (
            os.getenv("RECEIVABLE_AI_SHEET_ID")
            or private_file(config / "sheet_id").strip()
        )
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", sheet_id):
            raise SourceError("Check the Sheet ID. Use the ID alone.")
        client = json.loads(private_file(config / "client.json"))
        settings = client["installed"]
        if (
            settings["auth_uri"] != "https://accounts.google.com/o/oauth2/auth"
            or settings["token_uri"] != "https://oauth2.googleapis.com/token"
        ):
            raise SourceError("Check the Google desktop client configuration.")
        token = config / "token.json"
        if authorize:
            flow = InstalledAppFlow.from_client_config(
                client, SCOPES, autogenerate_code_verifier=True
            )
            credentials = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                timeout_seconds=180,
                authorization_prompt_message=None,
                prompt="consent",
                access_type="offline",
                include_granted_scopes="false",
            )
            check_scopes(credentials)
            if not credentials.refresh_token:
                raise SourceError(
                    "Google did not grant renewable access. Authorize again."
                )
            with NamedTemporaryFile(mode="w", dir=config, delete=False) as out:
                out.write(credentials.to_json())
            os.replace(out.name, token)
        else:
            if not token.exists():
                raise SourceError(
                    "Google consent needed. Run python -m scripts.check_sheets --authorize"
                )
            credentials = Credentials.from_authorized_user_info(
                json.loads(private_file(token))
            )
            check_scopes(credentials)
            if credentials.client_id != settings["client_id"]:
                raise SourceError("Google client changed. Authorize again.")
            if not credentials.valid:
                credentials.refresh(Request())
                check_scopes(credentials)
        client = HTTPClient(credentials)
        client.set_timeout((5, 30))
        return client, sheet_id
    except SourceError:
        raise
    except Exception:
        # OAuth exceptions can include tokens, client details or redirect URLs.
        raise SourceError(
            "Google sign-in failed. Check desktop settings and network, then authorize again."
        ) from None
