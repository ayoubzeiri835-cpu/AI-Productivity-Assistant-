from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.tasks import router as tasks_router
from app.api.v1.categories import router as categories_router
from app.api.v1.preferences import router as preferences_router
from app.api.v1.tags import router as tags_router
from app.api.v1.priorities import router as priorities_router
from app.api.v1.conversation import router as conversation_router

api_router = APIRouter()
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
api_router.include_router(tasks_router, prefix="/tasks", tags=["tasks"])
api_router.include_router(categories_router, prefix="/categories", tags=["categories"])
api_router.include_router(preferences_router, prefix="/preferences", tags=["preferences"])
api_router.include_router(tags_router, prefix="/tags", tags=["tags"])
api_router.include_router(priorities_router, prefix="/priorities", tags=["priorities"])
api_router.include_router(conversation_router, prefix="/conversation", tags=["conversation"])
