from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.crud.category import create_category, get_categories
from app.database import get_db
from app.schemas.category import CategoryCreate, CategoryRead

router = APIRouter()


@router.post("/", response_model=CategoryRead, status_code=status.HTTP_201_CREATED)
def create_new_category(category_in: CategoryCreate, db: Session = Depends(get_db)) -> CategoryRead:
    return create_category(db, category_in)


@router.get("/", response_model=list[CategoryRead])
def list_categories(db: Session = Depends(get_db)) -> list[CategoryRead]:
    return get_categories(db)
