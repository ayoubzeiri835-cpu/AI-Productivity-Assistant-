from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.crud.tag import get_tags_for_user
from app.database import get_db
from app.models.user import User
from app.schemas.tag import TagRead

router = APIRouter()


@router.get("/", response_model=list[TagRead])
def list_tags(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> list[TagRead]:
    return get_tags_for_user(db, current_user.id)
