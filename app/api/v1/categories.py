import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.crud.category import (
    create_category,
    delete_category,
    get_categories,
    get_category_by_owner_and_id,
    get_category_by_owner_and_name,
    update_category,
)
from app.database import get_db
from app.models.user import User
from app.schemas.category import CategoryCreate, CategoryRead, CategoryUpdate

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/", response_model=CategoryRead, status_code=status.HTTP_201_CREATED)
def create_new_category(
    category_in: CategoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CategoryRead:
    if not category_in.name or not category_in.name.strip():
        raise HTTPException(status_code=400, detail="Category name is required")

    try:
        existing = get_category_by_owner_and_name(db, current_user.id, category_in.name)
    except Exception:
        logger.exception("Failed to query category during creation for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Database connection failed") from None

    if existing:
        logger.warning("Category creation rejected, already exists for user=%s: %s", current_user.email, category_in.name)
        raise HTTPException(status_code=400, detail="Category already exists")

    try:
        return create_category(db, category_in, current_user.id)
    except Exception:
        logger.exception("Failed to create category for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Failed to create category") from None


@router.get("/", response_model=list[CategoryRead])
def list_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[CategoryRead]:
    try:
        return get_categories(db, current_user.id)
    except Exception:
        logger.exception("Failed to list categories for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Failed to list categories") from None


@router.put("/{category_id}", response_model=CategoryRead)
def update_existing_category(
    category_id: int,
    category_in: CategoryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CategoryRead:
    if not category_in.name or not category_in.name.strip():
        raise HTTPException(status_code=400, detail="Category name is required")

    try:
        category = get_category_by_owner_and_id(db, current_user.id, category_id)
    except Exception:
        logger.exception("Failed to query category during update for user=%s id=%s", current_user.email, category_id)
        raise HTTPException(status_code=500, detail="Database query failed") from None

    if not category:
        logger.warning("Category not found for update user=%s id=%s", current_user.email, category_id)
        raise HTTPException(status_code=404, detail="Category not found")

    if category_in.name != category.name:
        try:
            existing = get_category_by_owner_and_name(db, current_user.id, category_in.name)
        except Exception:
            logger.exception("Failed to query category during update for user=%s id=%s", current_user.email, category_id)
            raise HTTPException(status_code=500, detail="Database query failed") from None

        if existing:
            logger.warning(
                "Category update rejected, name already exists for user=%s: %s", current_user.email, category_in.name
            )
            raise HTTPException(status_code=400, detail="Category already exists")

    try:
        return update_category(db, category, category_in)
    except Exception:
        logger.exception("Failed to update category id=%s", category_id)
        raise HTTPException(status_code=500, detail="Failed to update category") from None


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_existing_category(
    category_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        category = get_category_by_owner_and_id(db, current_user.id, category_id)
    except Exception:
        logger.exception("Failed to query category during delete for user=%s id=%s", current_user.email, category_id)
        raise HTTPException(status_code=500, detail="Database query failed") from None

    if not category:
        logger.warning("Category not found for delete user=%s id=%s", current_user.email, category_id)
        raise HTTPException(status_code=404, detail="Category not found")

    try:
        delete_category(db, category)
    except Exception:
        logger.exception("Failed to delete category id=%s", category_id)
        raise HTTPException(status_code=500, detail="Failed to delete category") from None

    return None
