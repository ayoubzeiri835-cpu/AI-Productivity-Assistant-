from sqlalchemy.orm import Session

from app.models.preference import Preference
from app.schemas.preference import PreferenceCreate, PreferenceUpdate


def create_preference(db: Session, preference_in: PreferenceCreate, user_id: int) -> Preference:
    db_preference = Preference(**preference_in.model_dump(), user_id=user_id)
    db.add(db_preference)
    db.commit()
    db.refresh(db_preference)
    return db_preference


def get_preferences_for_user(db: Session, user_id: int) -> list[Preference]:
    return db.query(Preference).filter(Preference.user_id == user_id).all()


def get_preference_by_user_and_key(db: Session, user_id: int, key: str) -> Preference | None:
    return db.query(Preference).filter(Preference.user_id == user_id, Preference.key == key).first()


def update_preference_value(db: Session, preference: Preference, preference_in: PreferenceUpdate) -> Preference:
    preference.value = preference_in.value
    db.commit()
    db.refresh(preference)
    return preference


def delete_preference(db: Session, preference: Preference) -> None:
    db.delete(preference)
    db.commit()
