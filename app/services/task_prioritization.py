"""Application-level orchestration connecting the Task Service and
preferences to the deterministic Priority Engine (TICKET-12), then to the
Smart Prioritization Agent (TICKET-19) for a natural-language explanation:

    Task Service -> Priority Engine -> PrioritizedTask (deterministic)
                                      -> Smart Prioritization Agent (explains only)

This module coordinates; it does not reimplement scoring (that stays in
app/services/priority_engine.py) or reasoning (that stays in
app/agents/prioritization.py). It is the one place in the prioritization
path allowed to touch SQLAlchemy directly - the engine and the agent never
do. Read-only: nothing here mutates a task, preference, or schedule.
"""

from datetime import datetime

from sqlalchemy.orm import Session

from app.agents.base import AgentContext
from app.agents.prioritization import SmartPrioritizationAgent
from app.crud.preference import get_preferences_for_user
from app.crud.task import get_tasks_for_user
from app.infrastructure.ai.provider import AIProvider
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.schemas.priority import PrioritizationRequest, PrioritizationResult, PrioritizedTask
from app.services.priority_engine import PriorityEngine, build_context_from_preferences

_ACTIVE_STATUSES = {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.PAUSED}


def _resolve_focus_task_id(tasks: list[Task], title: str | None) -> int | None:
    """Resolves an LLM-supplied task title to an id the current user
    actually owns. Only ever searches `tasks` (already ownership-scoped by
    the caller) - a title is never trusted as, or converted into, an id
    for a task the user does not own. Returns None (never a guess) when
    nothing matches, including when `title` is empty."""
    if not title or not title.strip():
        return None

    normalized = title.strip().lower()
    for task in tasks:
        if task.title.strip().lower() == normalized:
            return task.id
    for task in tasks:
        if normalized in task.title.strip().lower():
            return task.id
    return None


class TaskPrioritizationService:
    def __init__(self, priority_engine: PriorityEngine | None = None):
        self.priority_engine = priority_engine or PriorityEngine()

    def prioritize_for_user(
        self,
        db: Session,
        user: User,
        provider: AIProvider,
        request: PrioritizationRequest | None = None,
        now: datetime | None = None,
    ) -> PrioritizationResult:
        request = request or PrioritizationRequest()

        tasks = [t for t in get_tasks_for_user(db, user.id) if t.status in _ACTIVE_STATUSES]
        preferences = get_preferences_for_user(db, user.id)
        priority_context = build_context_from_preferences(preferences, now=now)

        try:
            ranked = self.priority_engine.rank_tasks(tasks, priority_context)
        except Exception as exc:
            raise RuntimeError("Failed to compute task priorities") from exc

        task_by_id: dict[int, Task] = {t.id: t for t in tasks}
        focus_task_id = _resolve_focus_task_id(tasks, request.focus_task_title)

        top_slice = ranked[: request.top_n]
        included_ids = {r.task_id for r in top_slice}
        extra = []
        if focus_task_id is not None and focus_task_id not in included_ids:
            match = next((r for r in ranked if r.task_id == focus_task_id), None)
            if match is not None:
                extra = [match]

        rank_by_id = {r.task_id: index + 1 for index, r in enumerate(ranked)}
        ranked_tasks = [
            PrioritizedTask(
                task_id=result.task_id,
                title=task_by_id[result.task_id].title,
                rank=rank_by_id[result.task_id],
                result=result,
            )
            for result in list(top_slice) + extra
        ]

        agent = SmartPrioritizationAgent(provider=provider)
        agent_context = AgentContext(user_id=user.id, now=now or priority_context.now)
        return agent.run(
            ranked_tasks,
            agent_context,
            focus_task_id=focus_task_id,
            available_minutes=request.available_minutes,
        )
