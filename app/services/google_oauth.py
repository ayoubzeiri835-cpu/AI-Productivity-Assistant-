import logging
from datetime import datetime, timedelta, timezone
import os
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.models.user import User

logger = logging.getLogger(__name__)


def _dry_run_enabled() -> bool:
    return os.getenv("GOOGLE_CALENDAR_DRY_RUN", "false").lower() == "true"


def _google_client_id() -> str | None:
    return os.getenv("GOOGLE_CLIENT_ID")


def _google_client_secret() -> str | None:
    return os.getenv("GOOGLE_CLIENT_SECRET")


def is_google_oauth_configured() -> bool:
    """True when exchange_code_for_tokens() can actually complete - either
    dry-run mode is enabled, or real client credentials are set. This is
    the same condition exchange_code_for_tokens() enforces below; exposed
    here so callers (e.g. the callback route) can fail fast on a missing
    configuration before doing unrelated work such as validating a state
    token."""
    return _dry_run_enabled() or bool(_google_client_id() and _google_client_secret())


def build_authorization_url(user_id: int) -> str:
    logger.info("Building Google authorization URL for user_id=%s", user_id)
    
    state_token = create_access_token(
        data={"sub": str(user_id), "purpose": "oauth_state"},
        expires_delta=timedelta(minutes=5)
    )

    if _dry_run_enabled():
        logger.info("Google OAuth dry-run mode enabled")
        return "https://accounts.google.com/o/oauth2/v2/auth?client_id=dry-run&response_type=code&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fcalendar.events&state=" + state_token

    client_id = _google_client_id()
    if not client_id:
        logger.error("GOOGLE_CLIENT_ID is not configured")
        raise RuntimeError("GOOGLE_CLIENT_ID is not configured")

    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/api/v1/auth/google/callback")
    scopes = os.getenv("GOOGLE_SCOPES", "https://www.googleapis.com/auth/calendar.events")
    if not redirect_uri:
        logger.error("GOOGLE_REDIRECT_URI is empty")
        raise RuntimeError("GOOGLE_REDIRECT_URI is not configured")

    if not scopes:
        logger.error("GOOGLE_SCOPES is empty")
        raise RuntimeError("GOOGLE_SCOPES is not configured")

    logger.info("Using Google redirect URI=%s", redirect_uri)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "access_type": "offline",
        "prompt": "consent",
        "state": state_token,
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)


def exchange_code_for_tokens(db: Session, user: User, code: str) -> User:
    logger.info("Exchanging Google OAuth code for user=%s", user.email)
    if _dry_run_enabled():
        logger.info("Using dry-run Google OAuth token exchange")
        user.google_access_token = "dry-run-access-token"
        user.google_refresh_token = "dry-run-refresh-token"
        user.google_token_expiry = datetime.now(timezone.utc) + timedelta(hours=1)
        user.google_account_email = user.email
        user.google_connected = True
        db.add(user)
        db.commit()
        db.refresh(user)
        return user

    client_id = _google_client_id()
    client_secret = _google_client_secret()
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/api/v1/auth/google/callback")
    scopes = os.getenv("GOOGLE_SCOPES", "https://www.googleapis.com/auth/calendar.events").split(",")

    if not client_id or not client_secret:
        logger.error("Google OAuth credentials are not configured")
        raise RuntimeError("Google OAuth credentials are not configured")

    if not code:
        logger.warning("Google OAuth exchange received an empty code")
        raise RuntimeError("Authorization code is missing")

    from google_auth_oauthlib.flow import Flow
    import google.auth.transport.requests

    client_config = {
        "web": {
            "client_id": client_id,
            "project_id": "smart-arc",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "client_secret": client_secret,
            "redirect_uris": [redirect_uri]
        }
    }

    try:
        flow = Flow.from_client_config(client_config, scopes=scopes)
        flow.redirect_uri = redirect_uri
        flow.fetch_token(code=code)
        credentials = flow.credentials
    except Exception as exc:
        logger.exception("Failed to fetch token from Google")
        raise RuntimeError("Failed to exchange authorization code for tokens") from exc

    logger.info("Successfully exchanged Google OAuth code for user=%s", user.email)
    
    user.google_access_token = credentials.token
    user.google_refresh_token = credentials.refresh_token
    
    if credentials.expiry:
        # Google's expiry is naive UTC, we must make it timezone aware
        user.google_token_expiry = credentials.expiry.replace(tzinfo=timezone.utc)
    else:
        user.google_token_expiry = datetime.now(timezone.utc) + timedelta(hours=1)
        
    # We don't have the user's email from just calendar scopes, so use their app email as a placeholder
    user.google_account_email = user.email
    user.google_connected = True
    
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
