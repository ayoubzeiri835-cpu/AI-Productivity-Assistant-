from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.crud.preference import create_preference, get_preferences_for_user
from app.database import get_db
from app.models.user import User
from app.schemas.preference import PreferenceCreate, PreferenceRead

router = APIRouter()


@router.post("/", response_model=PreferenceRead, status_code=status.HTTP_201_CREATED)
def create_new_preference(preference_in: PreferenceCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> PreferenceRead:
    return create_preference(db, preference_in, current_user.id)


@router.get("/", response_model=list[PreferenceRead])
def list_preferences(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> list[PreferenceRead]:
    return get_preferences_for_user(db, current_user.id)
