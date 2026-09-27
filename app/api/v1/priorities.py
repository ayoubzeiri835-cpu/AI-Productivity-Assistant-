import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.crud.preference import get_preferences_for_user
from app.crud.task import get_tasks_for_user
from app.database import get_db
from app.infrastructure.ai.errors import AIError
from app.infrastructure.ai.factory import get_ai_provider
from app.models.task import TaskStatus
from app.models.user import User
from app.schemas.priority import PrioritizationRequest, PrioritizationResult, PriorityResult
from app.services.priority_engine import PriorityEngine, build_context_from_preferences
from app.services.task_prioritization import TaskPrioritizationService

router = APIRouter()
logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.PAUSED}


@router.get("/", response_model=list[PriorityResult])
def list_task_priorities(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PriorityResult]:
    """Ranks the current user's active (not completed/cancelled) tasks by
    priority score. Read-only: never mutates a task or its ordering in
    the database."""
    try:
        tasks = get_tasks_for_user(db, current_user.id)
        active_tasks = [task for task in tasks if task.status in _ACTIVE_STATUSES]
        preferences = get_preferences_for_user(db, current_user.id)
    except Exception:
        logger.exception("Failed to load data for priority ranking for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Failed to compute task priorities") from None

    context = build_context_from_preferences(preferences)
    engine = PriorityEngine()
    return engine.rank_tasks(active_tasks, context)


@router.post("/explain", response_model=PrioritizationResult)
def explain_priorities(
    request: PrioritizationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    provider=Depends(get_ai_provider),
) -> PrioritizationResult:
    """Runs the Smart Prioritization Agent: the same deterministic Priority
    Engine ranking as GET /, plus a natural-language explanation of it.
    Read-only - never mutates a task, deadline, or schedule."""
    logger.info("Prioritization explanation requested for user=%s", current_user.email)
    try:
        return TaskPrioritizationService().prioritize_for_user(db, current_user, provider, request)
    except RuntimeError as exc:
        logger.exception("Priority Engine failed for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except AIError as exc:
        # The agent falls back to a deterministic explanation on its own
        # AIError, so this should not normally trigger - kept as a
        # defense-in-depth boundary guard, matching the Planner/Conversation
        # endpoints' pattern.
        logger.warning("Smart Prioritization Agent failed for user=%s: %s", current_user.email, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
