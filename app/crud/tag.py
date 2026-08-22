from sqlalchemy.orm import Session

from app.models.tag import Tag


def get_tags_for_user(db: Session, owner_id: int) -> list[Tag]:
    return db.query(Tag).filter(Tag.owner_id == owner_id).order_by(Tag.name).all()
