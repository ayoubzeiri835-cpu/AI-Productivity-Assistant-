import os

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

if "PYTEST_CURRENT_TEST" not in os.environ:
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

    model_config = SettingsConfigDict(extra="ignore")


settings = Settings()