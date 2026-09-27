import enum
from datetime import datetime

from pydantic import BaseModel, field_validator


class ConflictType(str, enum.Enum):
    """What kind of occupied period a proposed task collided with. String-
    backed to match the project's existing enum convention (TaskStatus,
    TaskImportance in app/models/task.py)."""

    CALENDAR_EVENT = "calendar_event"
    SCHEDULED_TASK = "scheduled_task"


class Conflict(BaseModel):
    """A single detected overlap between a proposed task placement and
    either a busy period (CalendarEvent-derived or another already-fixed
    task) or another proposed task.

    start_datetime/end_datetime describe the overlap window itself (the
    intersection of the two colliding intervals), not either interval in
    full - that is the "conflicting time range" a caller needs to react to.
    """

    task_id: int
    conflicting_event_id: int | None = None
    conflicting_task_id: int | None = None
    start_datetime: datetime
    end_datetime: datetime
    conflict_type: ConflictType

    @field_validator("end_datetime")
    @classmethod
    def _end_after_start(cls, end_datetime: datetime, info) -> datetime:
        start_datetime = info.data.get("start_datetime")
        if start_datetime is not None and end_datetime <= start_datetime:
            raise ValueError("end_datetime must be after start_datetime")
        return end_datetime


class ConflictResult(BaseModel):
    """Output contract for a conflict-detection run. Purely a computed,
    structured report - no rescheduling decision lives here."""

    has_conflicts: bool
    conflicts: list[Conflict] = []
