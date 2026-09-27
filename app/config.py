import sys

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Skip loading .env whenever running under pytest. "pytest" appears in
# sys.modules from the moment the pytest process starts (collection
# included) - unlike PYTEST_CURRENT_TEST, which is only set once a
# specific test begins executing, well after collection has already
# imported every test module (and, transitively, this one). Without this
# guard, a developer's local .env (real API keys, real OAuth credentials)
# leaks into the test process's os.environ the instant any test file's
# top-level imports reach this module - production .env loading is
# unaffected, since pytest is never imported outside a test run.
if "pytest" not in sys.modules:
    load_dotenv(override=False)


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./app.db"
    SECRET_KEY: str = "dev-secret-key"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_CLIENT_SECRET: str | None = None
    GOOGLE_REDIRECT_URI: str | None = "http://127.0.0.1:8000/api/v1/auth/google/callback"
    GOOGLE_SCOPES: str = "https://www.googleapis.com/auth/calendar.events"
    GOOGLE_CALENDAR_DRY_RUN: bool = False

    # AI foundation (TICKET-16). No vendor has been selected yet (see
    # README's open "Document Understanding / LLM" question) - AI_PROVIDER
    # defaults to "fake" so the app never accidentally expects a real key.
    AI_PROVIDER: str = "fake"
    AI_MODEL: str | None = None
    AI_API_KEY: str | None = None
    AI_TEMPERATURE: float = 0.2

    model_config = SettingsConfigDict(extra="ignore")


settings = Settings()