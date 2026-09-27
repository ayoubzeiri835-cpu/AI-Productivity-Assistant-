"""Application-level orchestration connecting the deterministic engines
(Priority, Scheduling, Conflict Detection) to the existing Task/Calendar
persistence and the Google Calendar write-through service:

    Tasks -> Priority Engine -> Scheduling Engine -> Conflict Detection
          -> Calendar Service (TICKET-10) -> Google Calendar

This module coordinates; it does not reimplement any of the algorithms
already implemented in app/services/{priority_engine,scheduling_engine,
conflict_detection}.py. It is the one place allowed to touch SQLAlchemy
directly (loading tasks/preferences/calendar events, persisting the chosen
slot) - the three engines themselves never do.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, time, timezone

from sqlalchemy.orm import Session

from app.crud.preference import get_preferences_for_user
from app.crud.task import get_tasks_for_user, update_task
from app.models.calendar_event import CalendarEvent
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.schemas.conflict import ConflictResult
from app.schemas.priority import PriorityResult
from app.schemas.productivity_scheduling import ProductivitySchedulingResult
from app.schemas.scheduling import BusySlot, SchedulableTask, ScheduleCandidate, ScheduleResult, SchedulingContext
from app.schemas.task import TaskUpdate
from app.services.conflict_detection import ConflictDetector
from app.services.google_calendar import create_calendar_event, update_event
from app.services.priority_engine import PriorityEngine, PriorityContext, build_context_from_preferences
from app.services.scheduling_engine import SchedulingEngine, SchedulingStrategy

logger = logging.getLogger(__name__)

_SCHEDULABLE_STATUSES = {TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.PAUSED}


@dataclass
class _ScheduleComputation:
    """Everything steps 1-8 (rank -> schedule -> validate) produce, before
    any persistence/calendar-sync decision is made. Shared by
    schedule_for_user (persists) and preview_for_user (TICKET-21, never
    persists) so the two can never compute a different schedule for the
    same inputs."""

    task_by_id: dict[int, Task]
    priority_results: list[PriorityResult]
    schedule_result: ScheduleResult
    conflict_result: ConflictResult
    validated_candidates: list[ScheduleCandidate]
    conflicting_task_ids: set[int]


class ProductivityScheduler:
    def __init__(
        self,
        priority_engine: PriorityEngine | None = None,
        scheduling_engine: SchedulingEngine | None = None,
        conflict_detector: ConflictDetector | None = None,
    ):
        self.priority_engine = priority_engine or PriorityEngine()
        self.scheduling_engine = scheduling_engine or SchedulingEngine()
        self.conflict_detector = conflict_detector or ConflictDetector()

    def schedule_for_user(
        self,
        db: Session,
        user: User,
        scheduling_context: SchedulingContext,
        task_ids: list[int] | None = None,
        strategy: SchedulingStrategy | None = None,
        now: datetime | None = None,
    ) -> ProductivitySchedulingResult:
        computation = self._compute(db, user, scheduling_context, task_ids, strategy, now)
        if computation is None:
            return ProductivitySchedulingResult(schedule_result=ScheduleResult())

        # 9/10. Persist + synchronize only validated, conflict-free slots.
        scheduled_task_ids: list[int] = []
        sync_failed_task_ids: list[int] = []
        for candidate in computation.validated_candidates:
            task = computation.task_by_id[candidate.task_id]
            try:
                self._sync_task_to_calendar(db, user, task, candidate)
                scheduled_task_ids.append(task.id)
            except RuntimeError as exc:
                logger.warning("Calendar sync failed for task_id=%s: %s", task.id, exc)
                sync_failed_task_ids.append(task.id)

        unscheduled_task_ids = sorted(
            set(computation.schedule_result.unscheduled_task_ids) | computation.conflicting_task_ids
        )

        return ProductivitySchedulingResult(
            priority_results=computation.priority_results,
            schedule_result=computation.schedule_result,
            conflicts=computation.conflict_result.conflicts,
            scheduled_task_ids=scheduled_task_ids,
            unscheduled_task_ids=unscheduled_task_ids,
            sync_failed_task_ids=sync_failed_task_ids,
        )

    def preview_for_user(
        self,
        db: Session,
        user: User,
        scheduling_context: SchedulingContext,
        task_ids: list[int] | None = None,
        strategy: SchedulingStrategy | None = None,
        now: datetime | None = None,
    ) -> ProductivitySchedulingResult:
        """TICKET-21: runs the exact same Priority -> Scheduling -> Conflict
        Detection pipeline as schedule_for_user, but never persists a task's
        start_datetime and never calls the Calendar Service - nothing is
        mutated. `scheduled_task_ids` describes what WOULD be scheduled if
        this proposal were committed via schedule_for_user."""
        computation = self._compute(db, user, scheduling_context, task_ids, strategy, now)
        if computation is None:
            return ProductivitySchedulingResult(schedule_result=ScheduleResult())

        unscheduled_task_ids = sorted(
            set(computation.schedule_result.unscheduled_task_ids) | computation.conflicting_task_ids
        )

        return ProductivitySchedulingResult(
            priority_results=computation.priority_results,
            schedule_result=computation.schedule_result,
            conflicts=computation.conflict_result.conflicts,
            scheduled_task_ids=[c.task_id for c in computation.validated_candidates],
            unscheduled_task_ids=unscheduled_task_ids,
            sync_failed_task_ids=[],
        )

    def _compute(
        self,
        db: Session,
        user: User,
        scheduling_context: SchedulingContext,
        task_ids: list[int] | None,
        strategy: SchedulingStrategy | None,
        now: datetime | None,
    ) -> "_ScheduleComputation | None":
        now = now or datetime.now(timezone.utc)

        # 1. Load candidate tasks for the current user (ownership-scoped by
        # get_tasks_for_user; a requested id belonging to another user
        # simply never appears here, so it can never be scheduled).
        candidate_tasks = [t for t in get_tasks_for_user(db, user.id) if t.status in _SCHEDULABLE_STATUSES]
        if task_ids is not None:
            requested = set(task_ids)
            candidate_tasks = [t for t in candidate_tasks if t.id in requested]

        if not candidate_tasks:
            return None

        task_by_id: dict[int, Task] = {t.id: t for t in candidate_tasks}

        # 2. Build priority context from this user's preferences.
        preferences = get_preferences_for_user(db, user.id)
        priority_context: PriorityContext = build_context_from_preferences(preferences, now=now)

        # 3. Rank tasks using the Priority Engine (never recomputed here).
        priority_results: list[PriorityResult] = self.priority_engine.rank_tasks(candidate_tasks, priority_context)

        # 4/5. Compose SchedulableTask from each RankedTask's score plus the
        # task's own metadata - the Scheduling Engine never sees a Task row.
        schedulable_tasks = [
            SchedulableTask(
                task_id=result.task_id,
                score=result.score,
                duration_minutes=task_by_id[result.task_id].duration_minutes,
                deadline=task_by_id[result.task_id].deadline,
                dependencies=[dep.id for dep in (task_by_id[result.task_id].dependencies or [])],
            )
            for result in priority_results
        ]

        # 6. Existing busy periods for this user, from the CalendarEvent
        # mirror (TICKET-10) - never queried from Google Calendar directly.
        busy_slots = self._load_busy_slots(db, user, scheduling_context, exclude_task_ids=set(task_by_id.keys()))

        # 7. Ask the Scheduling Engine to place the ranked tasks.
        engine = SchedulingEngine(strategy=strategy) if strategy is not None else self.scheduling_engine
        schedule_result = engine.schedule(schedulable_tasks, scheduling_context, busy_slots=busy_slots)

        # 8. Validate proposals against busy periods and each other.
        conflict_result: ConflictResult = self.conflict_detector.detect(schedule_result.scheduled, busy_slots=busy_slots)
        # A task-vs-task Conflict names the canonical lower task_id as
        # `task_id` and the other one as `conflicting_task_id` (TICKET-14) -
        # both sides of the pair must be excluded, not just the first.
        conflicting_task_ids: set[int] = set()
        for conflict in conflict_result.conflicts:
            conflicting_task_ids.add(conflict.task_id)
            if conflict.conflicting_task_id is not None:
                conflicting_task_ids.add(conflict.conflicting_task_id)

        validated_candidates = [c for c in schedule_result.scheduled if c.task_id not in conflicting_task_ids]

        return _ScheduleComputation(
            task_by_id=task_by_id,
            priority_results=priority_results,
            schedule_result=schedule_result,
            conflict_result=conflict_result,
            validated_candidates=validated_candidates,
            conflicting_task_ids=conflicting_task_ids,
        )

    def _load_busy_slots(
        self,
        db: Session,
        user: User,
        context: SchedulingContext,
        exclude_task_ids: set[int],
    ) -> list[BusySlot]:
        """Busy periods come only from the existing CalendarEvent mirror
        (TICKET-10) - never from a direct Google Calendar call. A task
        that is itself part of this scheduling batch is excluded from its
        own prior busy period, since that event is about to be moved
        rather than double-booked against."""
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
            if event.task_id is not None and event.task_id in exclude_task_ids:
                continue

            start = event.start_datetime
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            end = event.end_datetime
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)

            if end <= window_start or start >= window_end:
                continue

            busy_slots.append(
                BusySlot(
                    start_datetime=start,
                    end_datetime=end,
                    source="calendar_event",
                    event_id=event.id,
                    task_id=event.task_id,
                )
            )
        return busy_slots

    def _sync_task_to_calendar(self, db: Session, user: User, task: Task, candidate: ScheduleCandidate) -> None:
        """Persists the Scheduling Engine's chosen slot onto the task, then
        reuses the existing Calendar Service (TICKET-10) as-is: it derives
        the Google event's start/end from the task's own fields and owns
        the Google-succeeds-then-mirror-write consistency rule. This never
        writes a CalendarEvent row directly."""
        if task.start_datetime != candidate.start_datetime:
            update_task(db, task, TaskUpdate(start_datetime=candidate.start_datetime))

        if task.google_calendar_event_id:
            start_time = candidate.start_datetime
            if start_time.tzinfo is None:
                start_time = start_time.replace(tzinfo=timezone.utc)
            end_time = candidate.end_datetime
            if end_time.tzinfo is None:
                end_time = end_time.replace(tzinfo=timezone.utc)
            updates = {
                "summary": task.title,
                "description": task.description or "",
                "start": {"dateTime": start_time.isoformat()},
                "end": {"dateTime": end_time.isoformat()},
            }
            update_event(user, task.google_calendar_event_id, updates, db)
        else:
            event = create_calendar_event(user, task, db)
            event_id = event.get("id")
            if event_id and not str(event_id).startswith("dry-run"):
                task.google_calendar_event_id = event_id
                db.commit()
