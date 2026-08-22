from sqlalchemy.orm import Session

from app.models.category import Category
from app.models.task import Task
from app.schemas.category import CategoryCreate, CategoryUpdate


def create_category(db: Session, category_in: CategoryCreate, owner_id: int) -> Category:
    db_category = Category(name=category_in.name, owner_id=owner_id)
    db.add(db_category)
    db.commit()
    db.refresh(db_category)
    return db_category


def get_categories(db: Session, owner_id: int) -> list[Category]:
    return db.query(Category).filter(Category.owner_id == owner_id).all()


def get_category_by_owner_and_name(db: Session, owner_id: int, name: str) -> Category | None:
    return db.query(Category).filter(Category.owner_id == owner_id, Category.name == name).first()


def get_category_by_owner_and_id(db: Session, owner_id: int, category_id: int) -> Category | None:
    return db.query(Category).filter(Category.owner_id == owner_id, Category.id == category_id).first()


def update_category(db: Session, category: Category, category_in: CategoryUpdate) -> Category:
    category.name = category_in.name
    db.commit()
    db.refresh(category)
    return category


def delete_category(db: Session, category: Category) -> None:
    # The FK's ON DELETE SET NULL is declared for correctness, but this
    # project runs SQLite without PRAGMA foreign_keys enabled, so it is not
    # actually enforced at the database level. Un-categorize referencing
    # tasks explicitly so deletion never leaves a dangling category_id.
    db.query(Task).filter(Task.category_id == category.id).update({"category_id": None})
    db.delete(category)
    db.commit()
