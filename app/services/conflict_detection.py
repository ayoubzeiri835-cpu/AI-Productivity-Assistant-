"""Deterministic conflict detection.

Given proposed task placements (typically the `scheduled` output of the
Scheduling Engine, TICKET-13) and a set of already-occupied periods (busy
slots derived from CalendarEvent rows or other fixed tasks), determines
which proposed placements overlap with something:

    ScheduleCandidate[] + BusySlot[] -> ConflictDetector -> ConflictResult

This module never touches the database, never calls Google Calendar, and
never calls an LLM. It only detects and reports overlaps - it does not
decide where a conflicting task should move instead; that belongs to a
future rescheduling layer.
"""

from datetime import datetime
from itertools import combinations

from app.schemas.conflict import Conflict, ConflictResult, ConflictType
from app.schemas.scheduling import BusySlot, ScheduleCandidate


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    """Standard half-open interval overlap: touching boundaries do not conflict."""
    return a_start < b_end and b_start < a_end


def _overlap_window(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> tuple[datetime, datetime]:
    return max(a_start, b_start), min(a_end, b_end)


class ConflictDetector:
    def detect(
        self,
        proposed_slots: list[ScheduleCandidate],
        busy_slots: list[BusySlot] | None = None,
    ) -> ConflictResult:
        busy_slots = busy_slots or []
        conflicts: list[Conflict] = []

        for slot in proposed_slots:
            for busy in busy_slots:
                if not _overlaps(slot.start_datetime, slot.end_datetime, busy.start_datetime, busy.end_datetime):
                    continue
                window_start, window_end = _overlap_window(
                    slot.start_datetime, slot.end_datetime, busy.start_datetime, busy.end_datetime
                )
                conflict_type = (
                    ConflictType.SCHEDULED_TASK if busy.source == "scheduled_task" else ConflictType.CALENDAR_EVENT
                )
                conflicts.append(
                    Conflict(
                        task_id=slot.task_id,
                        conflicting_event_id=busy.event_id,
                        conflicting_task_id=busy.task_id,
                        start_datetime=window_start,
                        end_datetime=window_end,
                        conflict_type=conflict_type,
                    )
                )

        # Proposed task vs proposed task: one record per overlapping pair,
        # never both "A vs B" and "B vs A".
        for first, second in combinations(proposed_slots, 2):
            if not _overlaps(first.start_datetime, first.end_datetime, second.start_datetime, second.end_datetime):
                continue
            window_start, window_end = _overlap_window(
                first.start_datetime, first.end_datetime, second.start_datetime, second.end_datetime
            )
            lower, higher = (first, second) if first.task_id <= second.task_id else (second, first)
            conflicts.append(
                Conflict(
                    task_id=lower.task_id,
                    conflicting_task_id=higher.task_id,
                    start_datetime=window_start,
                    end_datetime=window_end,
                    conflict_type=ConflictType.SCHEDULED_TASK,
                )
            )

        conflicts.sort(
            key=lambda c: (c.task_id, c.start_datetime, c.conflicting_event_id or 0, c.conflicting_task_id or 0)
        )

        return ConflictResult(has_conflicts=bool(conflicts), conflicts=conflicts)
