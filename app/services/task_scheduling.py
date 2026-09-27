"""Wires the Scheduler Agent (TICKET-21) to the existing TICKET-15
Productivity Scheduler orchestration for one user's scheduling request:

    ProductivityScheduler (Priority Engine -> Scheduling Engine ->
    Conflict Detection -> [Calendar Service, only when committing])
        -> ProductivitySchedulingResult (deterministic)
        -> Scheduler Agent (explains only)

This module coordinates; it does not reimplement scheduling (stays in
app/services/scheduling_engine.py / app/services/productivity_scheduler.py)
and does not duplicate the Priority Engine. It is the one place in this
path allowed to touch SQLAlchemy - the agent never does.

`commit=False` (proposal) calls ProductivityScheduler.preview_for_user,
which never mutates a task's start_datetime and never calls the Calendar
Service. `commit=True` reuses schedule_for_user exactly as TICKET-15
built it - the same Google-succeeds-then-mirror-write path, unchanged.
"""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.agents.base import AgentContext
from app.agents.scheduler import SchedulerAgent
from app.infrastructure.ai.provider import AIProvider
from app.models.user import User
from app.schemas.productivity_scheduling import ProductivitySchedulingResult
from app.schemas.scheduling import SchedulingContext
from app.services.productivity_scheduler import ProductivityScheduler
from app.services.scheduling_engine import SchedulingStrategy


class TaskSchedulingService:
    def __init__(self, scheduler: ProductivityScheduler | None = None):
        self.scheduler = scheduler or ProductivityScheduler()

    def schedule_for_user(
        self,
        db: Session,
        user: User,
        provider: AIProvider,
        scheduling_context: SchedulingContext,
        task_ids: list[int] | None = None,
        strategy: SchedulingStrategy | None = None,
        commit: bool = False,
        now: datetime | None = None,
    ) -> ProductivitySchedulingResult:
        now = now or datetime.now(timezone.utc)

        try:
            if commit:
                result = self.scheduler.schedule_for_user(
                    db, user, scheduling_context, task_ids=task_ids, strategy=strategy, now=now
                )
            else:
                result = self.scheduler.preview_for_user(
                    db, user, scheduling_context, task_ids=task_ids, strategy=strategy, now=now
                )
        except Exception as exc:
            raise RuntimeError("Failed to compute a schedule") from exc

        agent = SchedulerAgent(provider=provider)
        agent_context = AgentContext(user_id=user.id, now=now)
        return agent.run(result, agent_context)
