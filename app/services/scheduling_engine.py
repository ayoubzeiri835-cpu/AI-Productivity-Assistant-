"""Deterministic scheduling engine.

Given prioritized tasks, a scheduling window, and already-busy periods,
finds a valid time slot for each task:

    SchedulableTask[] + SchedulingContext + BusySlot[] -> SchedulingEngine -> ScheduleResult

This module never touches the database, never calls Google Calendar, and
never calls an LLM. It is a pure, deterministic domain component - given
identical inputs it always produces identical output. Composing its
inputs from CalendarEvent/Task rows, and acting on its output (writing
CalendarEvent rows, calling Google Calendar), are the caller's
responsibility.
"""

from datetime import datetime, timedelta, timezone
from typing import Protocol

from app.schemas.scheduling import BusySlot, ScheduleCandidate, ScheduleResult, SchedulableTask, SchedulingContext


def _as_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


_FAR_FUTURE = datetime.max.replace(tzinfo=timezone.utc, microsecond=0) - timedelta(days=1)


class SchedulingStrategy(Protocol):
    """Determines the preferred order in which tasks compete for slots.
    Dependency ordering is enforced separately by the engine regardless of
    strategy - a strategy only decides priority among tasks that are
    otherwise ready to be scheduled."""

    def order_tasks(self, tasks: list[SchedulableTask]) -> list[SchedulableTask]: ...


class WeightedPriorityStrategy:
    """Higher Priority Engine score first. Ties broken deterministically
    by task_id so repeated runs are stable."""

    def order_tasks(self, tasks: list[SchedulableTask]) -> list[SchedulableTask]:
        return sorted(tasks, key=lambda t: (-t.score, t.task_id))


class EarliestDeadlineFirstStrategy:
    """Earlier deadlines first. Tasks without a deadline are considered
    only after every task that has one, ordered deterministically by
    score then task_id within each group."""

    def order_tasks(self, tasks: list[SchedulableTask]) -> list[SchedulableTask]:
        def sort_key(task: SchedulableTask):
            deadline = _as_aware(task.deadline)
            return (deadline is None, deadline or _FAR_FUTURE, -task.score, task.task_id)

        return sorted(tasks, key=sort_key)


class SchedulingEngine:
    def __init__(self, strategy: SchedulingStrategy | None = None):
        self.strategy = strategy or WeightedPriorityStrategy()

    def schedule(
        self,
        tasks: list[SchedulableTask],
        context: SchedulingContext,
        busy_slots: list[BusySlot] | None = None,
    ) -> ScheduleResult:
        busy_slots = busy_slots or []
        task_by_id = {task.task_id: task for task in tasks}
        ordered = self.strategy.order_tasks(tasks)

        occupied = sorted(
            (_as_aware(slot.start_datetime), _as_aware(slot.end_datetime)) for slot in busy_slots
        )
        decided: dict[int, ScheduleCandidate | None] = {}

        pending = list(ordered)
        while pending:
            made_progress = False
            still_pending: list[SchedulableTask] = []

            for task in pending:
                dependency_ids = [d for d in task.dependencies if d in task_by_id]
                unresolved = [d for d in dependency_ids if d not in decided]
                if unresolved:
                    still_pending.append(task)
                    continue

                failed_dependencies = [d for d in dependency_ids if decided[d] is None]
                if failed_dependencies:
                    decided[task.task_id] = None
                    made_progress = True
                    continue

                earliest_start = None
                for dependency_id in dependency_ids:
                    dependency_end = decided[dependency_id].end_datetime
                    earliest_start = dependency_end if earliest_start is None else max(earliest_start, dependency_end)

                candidate = self._find_slot(task, context, occupied, earliest_start)
                decided[task.task_id] = candidate
                if candidate is not None:
                    occupied.append((candidate.start_datetime, candidate.end_datetime))
                    occupied.sort()
                made_progress = True

            if not made_progress:
                # Every remaining task is waiting on a dependency that is
                # itself still pending - only possible if they form a cycle
                # within this batch. Give up on them deterministically
                # rather than looping forever (cycle detection itself is
                # explicitly out of scope for this ticket).
                for task in still_pending:
                    decided[task.task_id] = None
                still_pending = []

            pending = still_pending

        scheduled = sorted(
            (candidate for candidate in decided.values() if candidate is not None),
            key=lambda candidate: (candidate.start_datetime, candidate.task_id),
        )
        unscheduled_task_ids = [task.task_id for task in tasks if decided.get(task.task_id) is None]

        return ScheduleResult(scheduled=scheduled, unscheduled_task_ids=unscheduled_task_ids)

    def _find_slot(
        self,
        task: SchedulableTask,
        context: SchedulingContext,
        occupied: list[tuple[datetime, datetime]],
        earliest_start: datetime | None,
    ) -> ScheduleCandidate | None:
        if not task.duration_minutes:
            return None
        duration = timedelta(minutes=task.duration_minutes)

        daily_capacity = datetime.combine(context.start_date, context.working_hours_end) - datetime.combine(
            context.start_date, context.working_hours_start
        )
        if duration > daily_capacity:
            return None

        deadline = _as_aware(task.deadline)
        horizon_start = datetime.combine(context.start_date, context.working_hours_start, tzinfo=timezone.utc)
        cursor = max(horizon_start, _as_aware(earliest_start) or horizon_start)

        day = cursor.date()
        while day <= context.end_date:
            day_start = datetime.combine(day, context.working_hours_start, tzinfo=timezone.utc)
            day_end = datetime.combine(day, context.working_hours_end, tzinfo=timezone.utc)
            slot_start = max(day_start, cursor) if day == cursor.date() else day_start

            if slot_start < day_end:
                todays_busy = [b for b in occupied if b[0] < day_end and b[1] > day_start]
                for busy_start, busy_end in todays_busy:
                    if slot_start + duration <= busy_start:
                        break
                    slot_start = max(slot_start, busy_end)

                if slot_start + duration <= day_end:
                    candidate_end = slot_start + duration
                    if deadline is None or candidate_end <= deadline:
                        return ScheduleCandidate(
                            task_id=task.task_id,
                            start_datetime=slot_start,
                            end_datetime=candidate_end,
                            score=task.score,
                        )

            if deadline is not None and day_end >= deadline:
                # Any later day would only push the candidate further past
                # the deadline; no point continuing the search.
                return None

            day = day + timedelta(days=1)

        return None
