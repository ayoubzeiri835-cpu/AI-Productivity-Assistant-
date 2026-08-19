import logging
import os
import urllib.parse
from pathlib import Path

from sqlalchemy import create_engine, exc, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)


def _resolve_sqlite_path(database_url: str) -> str:
    if not database_url.startswith("sqlite"):
        return database_url

    parsed = urllib.parse.urlsplit(database_url)
    if parsed.scheme != "sqlite":
        return database_url

    db_path = urllib.parse.unquote(parsed.path or "")
    if not db_path:
        return str(Path(__file__).resolve().parent.parent / "app.db")

    if os.name == "nt" and db_path.startswith("/") and len(db_path) > 2 and db_path[1].isalpha() and db_path[2] == ":":
        db_path = db_path[1:]

    if db_path.startswith("/./"):
        db_path = db_path[2:]

    if os.name == "nt" and db_path.startswith("/") and len(db_path) > 2 and db_path[1].isalpha() and db_path[2] == ":":
        db_path = db_path[1:]

    if not os.path.isabs(db_path):
        project_root = Path(__file__).resolve().parent.parent
        db_path = str((project_root / db_path).resolve())

    return db_path


DATABASE_URL = settings.DATABASE_URL
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

if DATABASE_URL.startswith("sqlite"):
    db_path = _resolve_sqlite_path(DATABASE_URL)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    try:
        logger.info("Database initialized successfully at %s", DATABASE_URL)
    except exc.SQLAlchemyError:
        logger.exception("Database initialization failed")
        raise
