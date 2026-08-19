import logging
import random

from fastapi import Depends, FastAPI
from sqlalchemy.orm import Session

from app.api.v1 import api_router
from app.database import get_db, init_db
from app.models import Category, Task, User

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="AI Productivity Assistant", version="0.1.0")
app.include_router(api_router, prefix="/api/v1")

init_db()


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}








