"""Application-level orchestration connecting the Task/Calendar Service and
the existing deterministic engines (Priority Engine, Scheduling Engine) to
the Recommendation Agent (TICKET-20):

    Task/Calendar Service -> Priority Engine / Scheduling Engine
                            -> deterministic Recommendation candidates
                            -> Recommendation Agent (explains only)

This module coordinates; it does not reimplement priority scoring (stays
in app/services/priority_engine.py) or scheduling (stays in
app/services/scheduling_engine.py), and it does not duplicate TICKET-19's
prioritization flow - it reuses the Priority Engine directly for the one
FOCUS_NEXT candidate it needs. It is the one place in the recommendation
path allowed to touch SQLAlchemy directly - the agent never does.
Read-only: nothing here mutates a task, preference, or calendar event, and
it never creates a calendar event or reserves a time slot - a deep-work
candidate is only ever proposed, never booked.
"""

from datetime import datetime, time, timezone

from sqlalchemy.orm import Session

from app.agents.base import AgentContext
from app.agents.recommendation import RecommendationAgent
from app.crud.preference import get_preferences_for_user
from app.crud.task import get_tasks_for_user
from app.infrastructure.ai.provider import AIProvider
from app.models.calendar_event import CalendarEvent
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.schemas.priority import PriorityResult
from app.schemas.recommendation import Recommendation, RecommendationResult, RecommendationType
from app.schemas.scheduling import BusySlot, SchedulableTask, SchedulingContext
from app.services.priority_engine import PriorityEngine, build_context_from_preferences
from app.services.scheduling_engine import SchedulingEngine

_ACTIVE_STATUSES = {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.PAUSED}
_DEEP_WORK_MINUTES = 90
_POSTPONED_LIMIT = 3
_UPCOMING_LIMIT = 3
_UPCOMING_WINDOW_HOURS = 48
_DEFAULT_WORKING_HOURS_START = time(9, 0)
_DEFAULT_WORKING_HOURS_END = time(17, 0)


def _as_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class TaskRecommendationService:
    def __init__(self, priority_engine: PriorityEngine | None = None, scheduling_engine: SchedulingEngine | None = None):
        self.priority_engine = priority_engine or PriorityEngine()
        self.scheduling_engine = scheduling_engine or SchedulingEngine()

    def recommend_for_user(
        self,
        db: Session,
        user: User,
        provider: AIProvider,
        now: datetime | None = None,
    ) -> RecommendationResult:
        now = now or datetime.now(timezone.utc)

        try:
            tasks = [t for t in get_tasks_for_user(db, user.id) if t.status in _ACTIVE_STATUSES]
            preferences = get_preferences_for_user(db, user.id)
        except Exception as exc:
            raise RuntimeError("Failed to load context for recommendations") from exc

        priority_context = build_context_from_preferences(preferences, now=now)

        try:
            ranked = self.priority_engine.rank_tasks(tasks, priority_context) if tasks else []
        except Exception as exc:
            raise RuntimeError("Failed to compute task priorities") from exc

        ranked_by_id: dict[int, PriorityResult] = {r.task_id: r for r in ranked}

        candidates: list[Recommendation] = []
        candidates.extend(self._focus_next_candidates(ranked, tasks))
        candidates.extend(self._deep_work_candidates(db, user, tasks, ranked_by_id, now))
        candidates.extend(self._postponed_candidates(tasks, ranked_by_id, now))
        candidates.extend(self._scheduling_opportunity_candidates(tasks, ranked_by_id, now))

        if not candidates:
            candidates.append(self._general_candidate(tasks))

        candidates.append(self._productivity_trend_candidate())

        agent = RecommendationAgent(provider=provider)
        agent_context = AgentContext(user_id=user.id, now=now)
        return agent.run(candidates, agent_context)

    # --- Candidate builders (all deterministic - no AI involved here) -----

    def _focus_next_candidates(self, ranked: list[PriorityResult], tasks: list[Task]) -> list[Recommendation]:
        if not ranked:
            return []
        task_by_id = {t.id: t for t in tasks}
        top = ranked[0]
        task = task_by_id[top.task_id]
        reasons = ", ".join(top.reasons) if top.reasons else "its overall priority score"
        return [
            Recommendation(
                type=RecommendationType.FOCUS_NEXT.value,
                title=f'Focus on "{task.title}" next',
                description=f"The Priority Engine ranked this task highest ({top.score:.0f}/100), based on {reasons}.",
                task_id=task.id,
                score=top.score,
            )
        ]

    def _deep_work_candidates(
        self,
        db: Session,
        user: User,
        tasks: list[Task],
        ranked_by_id: dict[int, PriorityResult],
        now: datetime,
    ) -> list[Recommendation]:
        eligible = [t for t in tasks if t.duration_minutes and t.duration_minutes >= _DEEP_WORK_MINUTES]
        if not eligible:
            return []

        eligible.sort(key=lambda t: -(ranked_by_id[t.id].score if t.id in ranked_by_id else 0))
        task = eligible[0]

        today = now.date()
        scheduling_context = SchedulingContext(
            start_date=today,
            end_date=today,
            working_hours_start=_DEFAULT_WORKING_HOURS_START,
            working_hours_end=_DEFAULT_WORKING_HOURS_END,
        )
        busy_slots = self._load_busy_slots(db, user, scheduling_context)
        schedulable = SchedulableTask(
            task_id=task.id,
            score=ranked_by_id[task.id].score if task.id in ranked_by_id else 0.0,
            duration_minutes=task.duration_minutes,
            deadline=task.deadline,
        )
        schedule_result = self.scheduling_engine.schedule([schedulable], scheduling_context, busy_slots=busy_slots)
        if not schedule_result.scheduled:
            # No actual open slot was found - never claim a deep-work
            # opportunity exists without the engine having established one.
            return []

        slot = schedule_result.scheduled[0]
        return [
            Recommendation(
                type=RecommendationType.DEEP_WORK.value,
                title=f'Deep-work opportunity for "{task.title}"',
                description=(
                    f"A {task.duration_minutes}-minute open slot is available today starting at "
                    f"{slot.start_datetime.strftime('%H:%M')} UTC, based on your current calendar."
                ),
                task_id=task.id,
                score=ranked_by_id.get(task.id).score if task.id in ranked_by_id else None,
            )
        ]

    def _load_busy_slots(self, db: Session, user: User, context: SchedulingContext) -> list[BusySlot]:
        window_start = datetime.combine(context.start_date, time.min, tzinfo=timezone.utc)
        window_end = datetime.combine(context.end_date, time.max, tzinfo=timezone.utc)

        events = (
            db.query(CalendarEvent)
            .filter(CalendarEvent.owner_id == user.id)
            .filter(CalendarEvent.start_datetime.isnot(None))
            .filter(CalendarEvent.end_datetime.isnot(None))
            .all()
        )

        busy_slots: list[BusySlot] = []
        for event in events:
            start = _as_aware(event.start_datetime)
            end = _as_aware(event.end_datetime)
            if end <= window_start or start >= window_end:
                continue
            busy_slots.append(
                BusySlot(start_datetime=start, end_datetime=end, source="calendar_event", event_id=event.id, task_id=event.task_id)
            )
        return busy_slots

    def _postponed_candidates(
        self, tasks: list[Task], ranked_by_id: dict[int, PriorityResult], now: datetime
    ) -> list[Recommendation]:
        overdue = [t for t in tasks if t.deadline is not None and _as_aware(t.deadline) < now]
        overdue.sort(key=lambda t: _as_aware(t.deadline))

        results = []
        for task in overdue[:_POSTPONED_LIMIT]:
            days_overdue = max((now - _as_aware(task.deadline)).days, 0)
            status_value = task.status.value if hasattr(task.status, "value") else task.status
            results.append(
                Recommendation(
                    type=RecommendationType.POSTPONED_TASK.value,
                    title=f'"{task.title}" is overdue',
                    description=f"Its deadline passed {days_overdue} day(s) ago and it is still {status_value}.",
                    task_id=task.id,
                    score=ranked_by_id[task.id].score if task.id in ranked_by_id else None,
                )
            )
        return results

    def _scheduling_opportunity_candidates(
        self, tasks: list[Task], ranked_by_id: dict[int, PriorityResult], now: datetime
    ) -> list[Recommendation]:
        soon: list[Task] = []
        for task in tasks:
            if task.deadline is None or task.start_datetime is not None:
                continue
            deadline = _as_aware(task.deadline)
            if deadline < now:
                continue  # already surfaced as a postponed/overdue candidate
            if (deadline - now).total_seconds() <= _UPCOMING_WINDOW_HOURS * 3600:
                soon.append(task)
        soon.sort(key=lambda t: _as_aware(t.deadline))

        results = []
        for task in soon[:_UPCOMING_LIMIT]:
            results.append(
                Recommendation(
                    type=RecommendationType.SCHEDULING_OPPORTUNITY.value,
                    title=f'"{task.title}" needs a time slot soon',
                    description="Its deadline is within 48 hours and it has not been scheduled yet.",
                    task_id=task.id,
                    score=ranked_by_id[task.id].score if task.id in ranked_by_id else None,
                )
            )
        return results

    def _general_candidate(self, tasks: list[Task]) -> Recommendation:
        return Recommendation(
            type=RecommendationType.GENERAL.value,
            title="You're all caught up",
            description=(
                "No urgent or overdue tasks need attention right now."
                if not tasks
                else "Nothing stands out as urgent among your active tasks right now."
            ),
        )

    def _productivity_trend_candidate(self) -> Recommendation:
        # The schema has no completion/history timestamps to compute a real
        # trend from - always be honest about that rather than fabricating
        # a statistic. This candidate's text is never handed to the AI (see
        # app/agents/recommendation.py's _AI_EXPLAINABLE_TYPES).
        return Recommendation(
            type=RecommendationType.PRODUCTIVITY_TREND.value,
            title="Not enough history yet",
            description="There isn't enough history yet to identify a reliable productivity trend.",
        )
