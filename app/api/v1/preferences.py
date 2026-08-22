import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.crud.preference import (
    create_preference,
    delete_preference,
    get_preference_by_user_and_key,
    get_preferences_for_user,
    update_preference_value,
)
from app.database import get_db
from app.models.preference import Preference
from app.models.user import User
from app.schemas.preference import PreferenceCreate, PreferenceRead, PreferenceUpdate

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/", response_model=PreferenceRead, status_code=status.HTTP_201_CREATED)
def create_new_preference(
    preference_in: PreferenceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PreferenceRead:
    if not preference_in.key or not preference_in.key.strip():
        raise HTTPException(status_code=400, detail="Preference key is required")

    try:
        existing = get_preference_by_user_and_key(db, current_user.id, preference_in.key)
    except Exception:
        logger.exception("Failed to query preference during creation for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Database connection failed") from None

    if existing:
        logger.warning(
            "Preference creation rejected, key already exists for user=%s: %s", current_user.email, preference_in.key
        )
        raise HTTPException(status_code=400, detail="Preference key already exists")

    try:
        return create_preference(db, preference_in, current_user.id)
    except Exception:
        logger.exception("Failed to create preference for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Failed to create preference") from None


@router.get("/", response_model=list[PreferenceRead])
def list_preferences(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> list[PreferenceRead]:
    try:
        return get_preferences_for_user(db, current_user.id)
    except Exception:
        logger.exception("Failed to list preferences for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Failed to list preferences") from None


@router.put("/{key}", response_model=PreferenceRead)
def update_existing_preference(
    key: str,
    preference_in: PreferenceUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PreferenceRead:
    try:
        preference = get_preference_by_user_and_key(db, current_user.id, key)
    except Exception:
        logger.exception("Failed to query preference during update for user=%s key=%s", current_user.email, key)
        raise HTTPException(status_code=500, detail="Database query failed") from None

    if not preference:
        logger.warning("Preference not found for update user=%s key=%s", current_user.email, key)
        raise HTTPException(status_code=404, detail="Preference not found")

    try:
        return update_preference_value(db, preference, preference_in)
    except Exception:
        logger.exception("Failed to update preference for user=%s key=%s", current_user.email, key)
        raise HTTPException(status_code=500, detail="Failed to update preference") from None


@router.delete("/{preference_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_existing_preference(
    preference_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        preference = (
            db.query(Preference)
            .filter(Preference.id == preference_id, Preference.user_id == current_user.id)
            .first()
        )
    except Exception:
        logger.exception(
            "Failed to query preference during delete for user=%s preference_id=%s", current_user.email, preference_id
        )
        raise HTTPException(status_code=500, detail="Database query failed") from None

    if not preference:
        logger.warning("Preference not found for delete user=%s preference_id=%s", current_user.email, preference_id)
        raise HTTPException(status_code=404, detail="Preference not found")

    try:
        delete_preference(db, preference)
    except Exception:
        logger.exception("Failed to delete preference_id=%s", preference_id)
        raise HTTPException(status_code=500, detail="Failed to delete preference") from None

    return None
