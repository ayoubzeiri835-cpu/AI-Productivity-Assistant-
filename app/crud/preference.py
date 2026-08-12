from sqlalchemy.orm import Session

from app.models.preference import Preference
from app.schemas.preference import PreferenceCreate


def create_preference(db: Session, preference_in: PreferenceCreate, user_id: int) -> Preference:
    db_preference = Preference(**preference_in.model_dump(), user_id=user_id)
    db.add(db_preference)
    db.commit()
    db.refresh(db_preference)
    return db_preference


def get_preferences_for_user(db: Session, user_id: int) -> list[Preference]:
    return db.query(Preference).filter(Preference.user_id == user_id).all()
