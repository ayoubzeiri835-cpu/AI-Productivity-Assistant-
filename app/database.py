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


def ensure_task_schema_compatibility() -> None:
    if not DATABASE_URL.startswith("sqlite"):
        return

    try:
        with engine.begin() as connection:
            inspector = inspect(connection)
            if "tasks" not in inspector.get_table_names():
                return

            columns = [column["name"] for column in inspector.get_columns("tasks")]
            if "status" not in columns:
                logger.warning("Detected legacy SQLite task schema without status; migrating automatically.")
                connection.execute(text("ALTER TABLE tasks ADD COLUMN status VARCHAR(20) DEFAULT 'TODO'"))

                if "is_completed" in columns:
                    connection.execute(
                        text(
                            "UPDATE tasks SET status = CASE WHEN is_completed = 1 THEN 'COMPLETED' ELSE 'TODO' END WHERE status IS NULL OR status = ''"
                        )
                    )

                if "start_datetime" not in columns:
                    connection.execute(text("ALTER TABLE tasks ADD COLUMN start_datetime DATETIME"))
                if "deadline" not in columns:
                    connection.execute(text("ALTER TABLE tasks ADD COLUMN deadline DATETIME"))
                if "estimated_duration" not in columns:
                    connection.execute(text("ALTER TABLE tasks ADD COLUMN estimated_duration INTEGER DEFAULT 0"))

                connection.execute(text("UPDATE tasks SET status = 'TODO' WHERE status IS NULL OR status = ''"))
                connection.execute(text("UPDATE tasks SET estimated_duration = 0 WHERE estimated_duration IS NULL"))
    except exc.SQLAlchemyError:
        logger.exception("Legacy task schema migration failed")
        raise


def init_db() -> None:
    try:
        Base.metadata.create_all(bind=engine)
        ensure_task_schema_compatibility()
        logger.info("Database initialized successfully at %s", DATABASE_URL)
    except exc.SQLAlchemyError:
        logger.exception("Database initialization failed")
        raise
